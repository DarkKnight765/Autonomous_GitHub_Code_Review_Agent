"""Integration check for the disposable worker Compose stack. Never targets live services."""

import asyncio
import os
import time
import uuid
from urllib.parse import urlparse

from src.rag.repository import index_snapshot
from src.storage import store
from src.webhook.app import _run_review, app


async def check():
    if (
        urlparse(os.environ["DATABASE_URL"]).hostname != "postgres"
        or urlparse(os.environ["REDIS_URL"]).hostname != "redis"
    ):
        raise RuntimeError("Only for the disposable Compose stack")
    db = store()
    repo = "local/" + uuid.uuid4().hex
    assert repo not in app.state.settings.repositories
    entries = [("calls.py", "a", 35)]
    chunks = [{"formatted": "+L1 | def convert_price(n, unit):", "file_path": "prices.py"}]
    for expected in (0, 1):
        hits, stats = index_snapshot(repo, entries, lambda *_: "convert_price(42)", db, chunks)
        assert stats["reused"] == expected and hits["prices.py"][0]["path"] == "calls.py"
    assert db.enqueue(repo, 1, "head")
    assert not db.enqueue(repo, 1, "head")
    await _run_review(app)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        row = db.history([repo])[0]
        if row["status"] == "superseded" and row["attempts"] == 1:
            print(
                "pgvector retrieval, blob reuse, deduplication, Redis dispatch and worker allowlist passed"
            )
            return
        await asyncio.sleep(0.2)
    raise RuntimeError("Worker did not consume test job")


if __name__ == "__main__":
    asyncio.run(check())
