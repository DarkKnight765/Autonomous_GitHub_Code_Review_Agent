"""Diff previews never use a different commit or send credentials to the UI."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import HTTPException

from src import dashboard_diff
from src.worker import report

BASE = "1" * 40
HEAD = "2" * 40
REVISION = {"repo": "org/demo", "installation": 7, "pr": 4, "base": BASE, "head": HEAD}


def test_diff_uses_pinned_commits_and_limited_token(monkeypatch):
    token = MagicMock(return_value="limited")
    monkeypatch.setattr(dashboard_diff, "app_credential", token)
    client = MagicMock()
    monkeypatch.setattr(httpx, "Client", client)
    request = client.return_value.__enter__.return_value.get
    file = {"filename": "a.py", "patch": "+code", "additions": 1, "deletions": 0}
    request.return_value.raise_for_status.return_value.json.return_value = {
        "files": [file, {**file, "patch": "a" * 61000}]
    }
    settings = SimpleNamespace(github_token="")
    result = dashboard_diff.load_diff(settings, REVISION)
    token.assert_called_once_with(settings, 7, "org/demo", read_only=True)
    request.assert_called_once_with(f"compare/{BASE}...{HEAD}", params={"per_page": 1})
    assert result["files"][0]["patch"] == "+code"
    assert not result["files"][1]["patch"] and result["truncated"]
    assert "limited" not in str(result)


def test_legacy_preview_rejects_newer_head(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(httpx, "Client", client)
    request = client.return_value.__enter__.return_value.get
    request.return_value.raise_for_status.return_value.json.return_value = {
        "head": {"sha": "3" * 40},
        "base": {"sha": BASE},
    }
    with pytest.raises(HTTPException) as error:
        dashboard_diff.load_diff(
            SimpleNamespace(github_token="test"), {**REVISION, "base": None, "installation": None}
        )
    assert error.value.status_code == 409
    request.assert_called_once_with("pulls/4")


def test_review_report_records_title_and_base_without_patch():
    result = report(
        {"pr_metadata": {"base_sha": BASE, "title": "Fix checkout", "body": "private content"}},
        {"requests": [], "hits": 0},
        1.25,
    )
    assert (result["base"], result["title"]) == (BASE, "Fix checkout")
    assert "private content" not in str(result)
