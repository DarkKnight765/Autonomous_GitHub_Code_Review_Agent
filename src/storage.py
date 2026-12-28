"""Database-backed inbox, review history, feedback and content cache."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, pr INTEGER NOT NULL, head TEXT NOT NULL,
    installation BIGINT, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
    ready DOUBLE PRECISION NOT NULL, created DOUBLE PRECISION NOT NULL,
    lease TEXT, finished DOUBLE PRECISION, result TEXT, error TEXT,
    UNIQUE (repo, pr, head)
);
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(status, ready);
CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY, created DOUBLE PRECISION);
CREATE TABLE IF NOT EXISTS preferences(repo TEXT PRIMARY KEY, rules TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ratings(
    job TEXT NOT NULL, idx INTEGER NOT NULL, vote TEXT NOT NULL,
    PRIMARY KEY(job,idx)
);
CREATE TABLE IF NOT EXISTS cache(
    repo TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
    value TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL,
    PRIMARY KEY(repo,kind,key)
);
CREATE INDEX IF NOT EXISTS cache_exp ON cache(expires)
"""


class Store:
    def __init__(self, url: str):
        self.postgres = url.startswith(("postgresql://", "postgres://"))
        self.url = url
        self.lock = threading.RLock()
        if not self.postgres:
            Path(url).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(url, timeout=15, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
        with self.tx() as run:
            if self.postgres:
                run("SELECT pg_advisory_xact_lock(8371231)")
                run("CREATE EXTENSION IF NOT EXISTS vector")
                run("""CREATE TABLE IF NOT EXISTS snippets(repo TEXT,kind TEXT,key TEXT,
                        embedding vector(384), expires DOUBLE PRECISION,PRIMARY KEY(repo,kind,key))""")
            for statement in SCHEMA.split(";"):
                run(statement)

    @contextmanager
    def tx(self):
        if self.postgres:
            import psycopg
            from psycopg.rows import dict_row

            with psycopg.connect(self.url, row_factory=dict_row, connect_timeout=15) as conn:
                yield lambda sql, args=(): conn.execute(sql.replace("?", "%s"), args)
        else:
            with self.lock, self.conn:
                self.conn.execute("BEGIN IMMEDIATE")
                yield self.conn.execute

    def enqueue(self, repo, pr, head, delivery="", installation=None):
        now = time.time()
        job = uuid.uuid4().hex
        with self.tx() as run:
            if (
                delivery
                and not run(
                    "INSERT INTO deliveries VALUES (?,?) ON CONFLICT DO NOTHING", (delivery, now)
                ).rowcount
            ):
                return None
            added = run(
                """INSERT INTO jobs(id,repo,pr,head,installation,status,ready,created)
                   VALUES(?,?,?,?,?,'queued',?,?) ON CONFLICT DO NOTHING""",
                (job, repo.lower(), pr, head, installation, now, now),
            ).rowcount
            run("DELETE FROM deliveries WHERE created<?", (now - 30 * 86400,))
            run("DELETE FROM cache WHERE expires<?", (now,))
            return job if added else None

    def wake_delay(self):
        """Sleep until a retry or abandoned lease is due. New work signals the event."""
        with self.tx() as run:
            due = run(
                "SELECT MIN(ready) AS due FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()["due"]
        return None if due is None else max(0.05, due - time.time())

    def claim(self):
        now = time.time()
        with self.tx() as run:
            run(
                """UPDATE jobs SET status='failed',error='LeaseExpired',lease=NULL,finished=?
                   WHERE status='running' AND attempts>=3 AND ready<=?""",
                (now, now),
            )
            row = run(
                """SELECT * FROM jobs WHERE status IN ('queued','running') AND ready<=?
                   ORDER BY ready,created LIMIT 1"""
                + (" FOR UPDATE SKIP LOCKED" if self.postgres else ""),
                (now,),
            ).fetchone()
            if not row:
                return None
            job = dict(row)
            job["attempts"] += 1
            job["lease"] = uuid.uuid4().hex
            run(
                """UPDATE jobs SET status='running',attempts=?,ready=?,lease=? WHERE id=?""",
                (job["attempts"], now + 180, job["lease"], job["id"]),
            )
            return job

    def renew(self, job):
        with self.tx() as run:
            return (
                run(
                    "UPDATE jobs SET ready=? WHERE id=? AND lease=?",
                    (time.time() + 180, job["id"], job["lease"]),
                ).rowcount
                == 1
            )

    def finish(self, job, status, result=None, error=None):
        now = time.time()
        delay = min(1800, 30 * 2 ** min(job["attempts"] - 1, 6))
        with self.tx() as run:
            return (
                run(
                    """UPDATE jobs SET status=?,result=?,error=?,ready=?,finished=?,lease=NULL
                   WHERE id=? AND lease=?""",
                    (
                        status,
                        json.dumps(result or {}),
                        error,
                        now + delay,
                        None if status == "queued" else now,
                        job["id"],
                        job["lease"],
                    ),
                ).rowcount
                == 1
            )

    def history(self, repos, limit=100):
        if not repos:
            return []
        with self.tx() as run:
            jobs = run(
                "SELECT id,repo,pr,head,status,attempts,created,finished,result,error FROM jobs "
                "WHERE repo IN ("
                + ",".join("?" for _ in repos)
                + ") ORDER BY created DESC LIMIT ?",
                (*repos, limit),
            ).fetchall()
            if not jobs:
                return []
            ratings = {
                (r["job"], r["idx"]): r["vote"]
                for r in run(
                    "SELECT * FROM ratings WHERE job IN (" + ",".join("?" for _ in jobs) + ")",
                    tuple(j["id"] for j in jobs),
                )
            }
        result = []
        for row in jobs:
            item = dict(row)
            details = json.loads(item.pop("result") or "{}")
            for idx, finding in enumerate(details.get("findings", [])):
                finding["vote"] = ratings.get((item["id"], idx))
            result.append({**item, **details})
        return result

    def review_revision(self, repos, job):
        """Look up the recorded revisions without exposing installation IDs to the browser."""
        with self.tx() as run:
            row = run(
                "SELECT repo,pr,installation,head,result FROM jobs WHERE id=?", (job,)
            ).fetchone()
            if not row or row["repo"] not in repos:
                return None
            revision = dict(row)
            revision["base"] = json.loads(revision.pop("result") or "{}").get("base")
            return revision

    def rate(self, repos, job, idx, vote):
        with self.tx() as run:
            row = run("SELECT repo,result FROM jobs WHERE id=?", (job,)).fetchone()
            if (
                not row
                or row["repo"] not in repos
                or not 0 <= idx < len(json.loads(row["result"] or "{}").get("findings", []))
            ):
                return False
            run(
                """INSERT INTO ratings VALUES(?,?,?)
                   ON CONFLICT(job,idx) DO UPDATE SET vote=excluded.vote""",
                (job, idx, vote),
            )
            return True

    def rules(self, repo, update=None):
        with self.tx() as run:
            if update is not None:
                run(
                    """INSERT INTO preferences VALUES(?,?)
                       ON CONFLICT(repo) DO UPDATE SET rules=excluded.rules""",
                    (repo.lower(), json.dumps(update)),
                )
            row = run("SELECT rules FROM preferences WHERE repo=?", (repo.lower(),)).fetchone()
            return json.loads(row["rules"]) if row else {}

    def save_vectors(self, repo, kind, items):
        if not items:
            return
        with self.tx() as run:
            cursor = run("DELETE FROM snippets WHERE expires<?", (time.time(),))
            cursor.executemany(
                """INSERT INTO snippets VALUES(%s,%s,%s,%s::vector,%s)
                   ON CONFLICT(repo,kind,key) DO UPDATE SET embedding=excluded.embedding,
                   expires=excluded.expires""",
                [
                    (repo.lower(), kind, i["key"], json.dumps(i["vec"]), time.time() + 8 * 86400)
                    for i in items
                ],
            )

    def scores(self, repo, kind, keys, vector):
        with self.tx() as run:
            return {
                r["key"]: r["score"]
                for r in run(
                    """SELECT key, -(embedding <#> ?::vector) AS score FROM snippets
                   WHERE repo=? AND kind=? AND key=ANY(?)""",
                    (json.dumps(vector), repo.lower(), kind, keys),
                )
            }

    def cached(self, repo, kind, keys=None):
        if keys is not None and not keys:
            return {}
        # Do not load obsolete blobs from other versions of the tree into memory.
        where = ""
        params = [repo.lower(), kind, time.time()]
        if keys is not None:
            where = " AND key IN (" + ",".join("?" for _ in keys) + ")"
            params.extend(keys)
        else:
            where = " ORDER BY expires DESC LIMIT 500"
        with self.tx() as run:
            return {
                r["key"]: json.loads(r["value"])
                for r in run(
                    "SELECT key,value FROM cache WHERE repo=? AND kind=? AND expires>?" + where,
                    params,
                )
            }

    def save_cache(self, repo, kind, values):
        if not values:
            return
        with self.tx() as run:
            sql = """INSERT INTO cache VALUES(?,?,?,?,?) ON CONFLICT(repo,kind,key)
                DO UPDATE SET value=excluded.value,expires=excluded.expires"""
            records = [
                (repo.lower(), kind, k, json.dumps(v), time.time() + 7 * 86400)
                for k, v in values.items()
            ]
            if self.postgres:
                run("SELECT 1").connection.cursor().executemany(sql.replace("?", "%s"), records)
            else:
                self.conn.executemany(sql, records)


@lru_cache(maxsize=8)
def database(url: str) -> Store:
    return Store(url)


def store() -> Store:
    return database(os.getenv("DATABASE_URL") or os.getenv("AGCRA_DB", "./data/agcra.db"))
