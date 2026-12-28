"""Authenticated handoff of a small public-repository execution report to Render."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from functools import lru_cache
from typing import Literal

import jwt
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.storage import store

REPO = "DarkKnight765/Autonomous_GitHub_Code_Review_Agent"
REPOSITORY_ID = "1259522939"
SERVICE = "https://autonomous-github-code-review-agent.onrender.com"
ISSUER = "https://token.actions.githubusercontent.com"
ENDPOINT = "/api/execution"
KIND = "isolated-v1"
logger = logging.getLogger(__name__)


class Anchor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    file: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_/]*\.py$", max_length=220)
    line: int = Field(ge=1, le=1000000)
    kind: Literal[
        "original",
        "linked",
        "field",
        "iterator",
        "empty",
        "zero",
        "singleton",
        "width",
        "cursor",
        "queue",
        "stack",
        "mapping",
        "strict_zip",
        "ordering",
        "search",
        "chunks",
        "distinct",
        "iteration",
        "examples",
    ]
    basis: Literal["paired", "new", "extended"] = "paired"


CONTRACTS = {
    "width": "Splitting mixed-width text must preserve both display widths at every valid cut.",
    "cursor": "Relative seek must use the current cursor after an absolute seek and read.",
    "queue": "Dequeuing after mixed writes and reads must preserve FIFO order and queue size.",
    "stack": "Popping after mixed pushes and pops must preserve LIFO order and stack size.",
    "mapping": "Key updates and deletions must preserve other entries and the expected size.",
    "strict_zip": "Strict zip must reject unequal lengths even when the longer input comes first.",
    "ordering": "Sorting a small integer list must preserve all items in ascending order.",
    "search": "Search must return the index of each item in a sorted list of distinct integers.",
    "chunks": "Chunks must preserve input order and retain the final partial chunk.",
    "distinct": "Deduplication must preserve the first occurrence of each value.",
    "iteration": "The documented iterable example must also work with a one-shot iterator.",
    "examples": "The output differs from an example. Check both the docstring and implementation.",
}


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pr: int = Field(ge=0, le=100000000)
    head: str = Field(pattern=r"^[a-f0-9]{40}$")
    base: str = Field(pattern=r"^[a-f0-9]{40}$")
    run: int = Field(gt=0)
    tested: int = Field(ge=0, le=5)
    paired: int = Field(ge=0, le=100000)
    generated: int = Field(ge=0, le=120)
    findings: list[Anchor] = Field(max_length=10)
    property_plans: int = Field(default=0, ge=0, le=60)
    checked_properties: int = Field(default=0, ge=0, le=1200)

    def key(self):
        return f"{self.pr}/{self.base}/{self.head}" if self.pr else "smoke"


def audience(body):
    return SERVICE + ENDPOINT + "/" + hashlib.sha256(body).hexdigest()


@lru_cache(maxsize=1)
def keys():
    return jwt.PyJWKClient(ISSUER + "/.well-known/jwks", timeout=6)


def authenticate(token, body, receipt):
    """Require the trusted main-branch workflow and bind its signed audience to exact bytes."""
    if len(token) > 12000 or token.count(".") != 2:
        raise ValueError("Malformed identity")
    key = keys().get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        issuer=ISSUER,
        audience=audience(body),
        options={"require": ["iat", "exp", "aud", "iss", "sub"], "strict_aud": True},
    )
    expected = {
        "repository": REPO,
        "repository_id": REPOSITORY_ID,
        "repository_visibility": "public",
        "ref": "refs/heads/main",
        "runner_environment": "github-hosted",
        "workflow_ref": REPO + "/.github/workflows/execution.yml@refs/heads/main",
        "run_id": str(receipt.run),
    }
    event = claims.get("event_name")
    if any(claims.get(k) != v for k, v in expected.items()):
        raise ValueError("Wrong workflow")
    if receipt.pr:
        if event != "workflow_run":
            raise ValueError("Unexpected review trigger")
    elif event not in ("push", "workflow_dispatch") or receipt.head != claims.get("sha"):
        raise ValueError("Unexpected smoke test")


def attach(app):
    @app.post(ENDPOINT)
    async def receive(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "Missing workflow identity")
        body = bytearray()
        async for block in request.stream():
            if len(body) + len(block) > 8192:
                raise HTTPException(413, "Report too large")
            body.extend(block)
        try:
            receipt = Receipt.model_validate_json(bytes(body))
        except ValidationError:
            raise HTTPException(422, "Invalid report") from None
        try:
            await asyncio.to_thread(authenticate, auth[7:], bytes(body), receipt)
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            raise HTTPException(403, "Invalid workflow identity") from None
        await asyncio.to_thread(
            app.state.db.save_cache, REPO, KIND, {receipt.key(): receipt.model_dump()}
        )
        return {"accepted": True, "run": receipt.run}

    @app.get(ENDPOINT + "/health")
    async def health():
        data = await asyncio.to_thread(app.state.db.cached, REPO, KIND, ["smoke"])
        row = data.get("smoke", {})
        return {
            "worker": "github-actions",
            "last_self_test": {
                k: row[k]
                for k in (
                    "run",
                    "head",
                    "paired",
                    "generated",
                    "tested",
                    "property_plans",
                    "checked_properties",
                )
                if k in row
            },
        }


def incorporate(state, receipt):
    """Keep all earlier findings and require exact PR, base, head and added-line matches."""
    from src.review.specialists import _append_checks

    meta = state.get("pr_metadata", {})
    if (
        not receipt.pr
        or receipt.pr != state.get("pr_number")
        or receipt.base != meta.get("base_sha")
        or receipt.head != meta.get("head_sha")
        or receipt.head != state.get("expected_head")
        or state.get("repo", "").lower() != REPO.lower()
    ):
        return {}
    lines = {
        (c["file_path"], change["new_line_number"]): change
        for c in state.get("diff_chunks", [])
        for h in c["hunks"]
        for change in h["lines"]
        if change["line_type"] == "add"
    }
    results = []
    for anchor in receipt.findings:
        line = lines.get((anchor.file, anchor.line))
        if not line:
            continue
        link = f"https://github.com/{REPO}/actions/runs/{receipt.run}"
        if anchor.kind in CONTRACTS:
            if not receipt.checked_properties or not receipt.property_plans:
                continue
            scope = {
                "new": "The API is new. A control example passed on the PR head.",
                "extended": "The newly documented option passed its example on the PR head.",
                "paired": "The same property passed on the merge base.",
            }[anchor.basis]
            body = (
                f"{CONTRACTS[anchor.kind]} {scope} The property failed twice after "
                f"reaching this edited line. Inspect the [worker run]({link})."
            )
        else:
            if not receipt.paired or anchor.basis != "paired":
                continue
            rule = {
                "field": "renamed record fields",
                "iterator": "a one-shot iterator",
                "zero": "zero",
                "empty": "empty input",
                "singleton": "a single element",
                "original": "a repository test",
                "linked": "a test in a dependent module",
            }[anchor.kind]
            body = (
                f"The check with {rule} passed on the merge base and failed on the PR head twice. "
                f"It executed this changed line. Inspect the [worker run]({link}) to reproduce."
            )
        results.append(
            dict(
                file=anchor.file,
                line=anchor.line,
                position=line["diff_position"],
                source_line=line["content"].strip(),
                category="bug",
                severity="low" if anchor.kind == "examples" else "medium",
                reviewer="execution",
                confidence=0.93,
                title="Documented example mismatch"
                if anchor.kind == "examples"
                else "Reproducible contract violation"
                if anchor.kind in CONTRACTS
                else "Reproducible test regression",
                body=body,
                evidence=body,
            )
        )
    return dict(
        findings=_append_checks(state.get("findings", []), results),
        execution={
            k: getattr(receipt, k)
            for k in (
                "run",
                "tested",
                "paired",
                "generated",
                "property_plans",
                "checked_properties",
            )
        },
    )


async def collect(state):
    """A bounded wait only for configured live reviews of this public project."""
    if (
        not state.get("expected_head")
        or state.get("errors")
        or state.get("dry_run")
        or state.get("public")
        or state.get("repo", "").lower() != REPO.lower()
        or not os.getenv("RENDER_GIT_COMMIT")
        or not any(c["file_path"].endswith(".py") for c in state.get("diff_chunks", []))
    ):
        return {}
    meta = state.get("pr_metadata", {})
    key = f"{state['pr_number']}/{meta.get('base_sha')}/{state['expected_head']}"
    try:
        deadline = time.monotonic() + 105
        while True:
            row = (await asyncio.to_thread(store().cached, REPO, KIND, [key])).get(key)
            if row:
                return incorporate(state, Receipt.model_validate(row))
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(3)
    except Exception as exc:
        logger.warning("Optional execution report unavailable (%s)", type(exc).__name__)
    return {"execution": {"unavailable": True}}
