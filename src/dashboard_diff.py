"""Fetch a limited, owner-only unified diff on demand, without persisting source code."""

import re

import httpx
from fastapi import HTTPException

from src.github_client.client import app_credential


def load_diff(settings, revision):
    repo = revision["repo"]
    head, base = revision["head"], revision["base"]
    try:
        token = settings.github_token
        if revision["installation"]:
            token = app_credential(settings, revision["installation"], repo, read_only=True)
        if not token:
            raise HTTPException(503, "GitHub access is unavailable")
        with httpx.Client(
            base_url=f"https://api.github.com/repos/{repo}/",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            timeout=15,
        ) as client:
            if not base:
                # Legacy jobs have no recorded base. Never pair a different head with old findings.
                pr = client.get(f"pulls/{int(revision['pr'])}").raise_for_status().json()
                if pr["head"]["sha"] != head:
                    raise HTTPException(409, "This older review has no saved base commit")
                base = pr["base"]["sha"]
            if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head)):
                raise HTTPException(409, "Revision unavailable")
            response = client.get(f"compare/{base}...{head}", params={"per_page": 1})
            changes = response.raise_for_status().json()["files"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(502, "GitHub could not return this diff") from exc

    files = []
    budget = 200_000
    truncated = len(changes) > 60
    for item in changes[:60]:
        patch = item.get("patch") or ""
        if len(patch) > min(60_000, budget):
            truncated = True
            patch = ""
        budget -= len(patch)
        files.append(
            {
                "path": item["filename"],
                "additions": item["additions"],
                "deletions": item["deletions"],
                "patch": patch,
            }
        )
    return {"files": files, "truncated": truncated, "inferred_base": not revision["base"]}
