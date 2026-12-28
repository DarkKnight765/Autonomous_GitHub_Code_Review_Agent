"""Tests for the webhook listener."""

from __future__ import annotations

import hashlib
import hmac
import json as jsonlib
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from src.config import Settings
from src.github_client.client import FileChange
from src.webhook.app import create_app


class SignedClient(TestClient):
    def post(self, url, *, json, headers):
        body = jsonlib.dumps(json).encode()
        signature = hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()
        return super().post(
            url,
            content=body,
            headers={**headers, "X-Hub-Signature-256": f"sha256={signature}"},
        )


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("AGCRA_DB", str(tmp_path / "inbox.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return create_app(
        settings=Settings(
            github_token="test-token",
            groq_api_key="test-key",
            github_webhook_secret="test-secret",
            target_repo="owner/repo",
        )
    )


@pytest.fixture
def client(app):
    with patch("src.webhook.app._run_review", new_callable=AsyncMock) as worker:
        out = SignedClient(app)
        out.worker = worker
        yield out


# ── Health Check ────────────────────────────────────────────────


def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "AGCRA"


# ── Webhook — Non-PR Events ────────────────────────────────────


def test_webhook_ignores_non_pr_events(client):
    response = client.post(
        "/webhook",
        json={"action": "created"},
        headers={"X-GitHub-Event": "issues"},
    )
    assert response.status_code == 200
    data = response.json()
    assert "Ignoring event type" in data["message"]


# ── Webhook — PR Events ────────────────────────────────────────

SAMPLE_PR_PAYLOAD = {
    "action": "opened",
    "number": 1,
    "pull_request": {
        "number": 1,
        "title": "Add new feature",
        "body": "This PR adds a cool feature",
        "state": "open",
        "user": {"login": "testuser", "id": 123, "avatar_url": ""},
        "head": {"ref": "feature-branch", "sha": "abc123", "label": ""},
        "base": {"ref": "main", "sha": "def456", "label": ""},
        "additions": 50,
        "deletions": 10,
        "changed_files": 3,
        "draft": False,
    },
    "repository": {
        "id": 456,
        "full_name": "owner/repo",
        "name": "repo",
        "private": False,
        "default_branch": "main",
    },
    "sender": {"login": "testuser", "id": 123, "avatar_url": ""},
}


def test_signed_delivery_to_completed_review(app, monkeypatch):
    """Exercise the embedded worker and real graph with both external APIs stubbed."""
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("REVIEW_PROFILE", "specialists")
    monkeypatch.setenv("RAG_ENABLED", "true")
    monkeypatch.setenv("EMBEDDING_MODE", "hash")
    monkeypatch.setenv("FEEDBACK_DB_PATH", ":memory:")
    headers = {"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "delivery-1"}
    with patch("src.review.nodes.GitHubReviewClient") as github, patch("groq.Groq") as groq:
        api = github.return_value.__enter__.return_value
        api.get_pr_metadata.return_value = {"head_sha": "abc123", "state": "open"}
        api.get_pr_diff.return_value = [
            FileChange("demo.py", "added", 1, 0, 1, "@@ -0,0 +1 @@\n+total = 3")
        ]
        api.get_file_content.return_value = "total = 3"
        api.snapshot.return_value = ([("demo.py", "blob", 9)], lambda *_: "total = 3")
        api.already_reviewed.return_value = False
        create = groq.return_value.__enter__.return_value.chat.completions.create
        create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"findings": []}'))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        )
        with SignedClient(app) as client:
            first = client.post("/webhook", json=SAMPLE_PR_PAYLOAD, headers=headers)
            assert first.json()["review_triggered"]
            deadline = time.monotonic() + 10
            while True:
                job, = app.state.db.history(["owner/repo"])
                if job["status"] == "done" or job["error"] or time.monotonic() > deadline:
                    break
                time.sleep(0.05)
            assert job["status"] == "done", job
            assert job["index"]["files"] == 1
            assert job["calls"] == 5 and job["tokens_in"] == 50
            duplicate = client.post("/webhook", json=SAMPLE_PR_PAYLOAD, headers=headers)
            assert not duplicate.json()["review_triggered"]
        api.post_review.assert_called_once()
        assert api.post_review.call_args.args[2].commit_sha == "abc123"


def test_webhook_accepts_pr_opened(client):
    response = client.post(
        "/webhook",
        json=SAMPLE_PR_PAYLOAD,
        headers={"X-GitHub-Event": "pull_request"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["review_triggered"] is True
    assert data["pr_number"] == 1
    client.worker.assert_awaited_once()


def test_webhook_skips_draft_pr(client):
    payload = jsonlib.loads(jsonlib.dumps(SAMPLE_PR_PAYLOAD))
    payload["pull_request"]["draft"] = True

    response = client.post(
        "/webhook",
        json=payload,
        headers={"X-GitHub-Event": "pull_request"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["review_triggered"] is False


def test_webhook_skips_closed_pr(client):
    payload = jsonlib.loads(jsonlib.dumps(SAMPLE_PR_PAYLOAD))
    payload["action"] = "closed"

    response = client.post(
        "/webhook",
        json=payload,
        headers={"X-GitHub-Event": "pull_request"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["review_triggered"] is False


def test_webhook_handles_invalid_payload(client):
    response = client.post(
        "/webhook",
        json={"invalid": "data"},
        headers={"X-GitHub-Event": "pull_request"},
    )
    assert response.status_code == 400


def test_rejects_unsigned_or_invalid_requests(app):
    with TestClient(app) as client:
        assert client.post("/webhook", json={}).status_code == 403
        assert (
            client.post(
                "/webhook", json={}, headers={"X-Hub-Signature-256": "sha256=invalid"}
            ).status_code
            == 403
        )


def test_wrong_repo_is_rejected(client):
    response = client.post(
        "/webhook",
        json={
            **SAMPLE_PR_PAYLOAD,
            "repository": {**SAMPLE_PR_PAYLOAD["repository"], "full_name": "other/project"},
        },
        headers={"X-GitHub-Event": "pull_request"},
    )
    assert response.status_code == 403
    client.worker.assert_not_awaited()


def test_missing_secret_fails_closed():
    app = create_app(Settings(github_token="test", groq_api_key="test", target_repo="owner/repo"))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 503
        assert client.post("/webhook", json={}).status_code == 503


@pytest.mark.asyncio
async def test_only_completed_reviews_are_counted(app):
    from src.worker import drain

    with patch("src.review.graph.review_graph.ainvoke", new_callable=AsyncMock) as run:
        run.side_effect = [{"review_posted": False}, {"review_posted": True}]
        app.state.db.enqueue("owner/repo", 1, "abc")
        await drain(app.state.db, app.state.settings, app)
        assert app.state.db.history(["owner/repo"])[0]["status"] == "queued"
        assert app.state.review_count == app.state.failed_count == 0
        app.state.db.enqueue("owner/repo", 2, "def")
        await drain(app.state.db, app.state.settings, app)
        assert app.state.review_count == 1


def test_idempotent_commit_and_delivery(client):
    h = {"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "a"}

    def submit(payload, headers):
        return client.post("/webhook", json=payload, headers=headers).json()["review_triggered"]

    assert submit(SAMPLE_PR_PAYLOAD, h)
    assert not submit(SAMPLE_PR_PAYLOAD, {**h, "X-GitHub-Delivery": "b"})
    newer = jsonlib.loads(jsonlib.dumps(SAMPLE_PR_PAYLOAD))
    newer["pull_request"]["head"]["sha"] = "def"
    assert not submit(newer, h)
    newer["action"] = "ready_for_review"
    assert submit(newer, {**h, "X-GitHub-Delivery": "c"})
    assert client.worker.await_count == 2
