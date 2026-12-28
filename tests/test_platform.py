"""Offline integration tests. No GitHub or inference credentials required."""

import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi.testclient import TestClient

from src.config import Settings
from src.github_client.client import FileChange, GitHubReviewClient, installation_token
from src.rag.repository import index_snapshot, symbols
from src.review import nodes
from src.review.graph import review_graph
from src.storage import Store
from src.webhook.app import create_app
from src.worker import Superseded, execute


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AGCRA_DB", str(tmp_path / "db"))
    monkeypatch.setenv("FEEDBACK_DB_PATH", ":memory:")
    monkeypatch.setenv("GROQ_API_KEY", "fake")
    monkeypatch.setenv("GITHUB_TOKEN", "fake")
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    return Store(str(tmp_path / "db"))


def test_lease_recovery_and_delivery_replay(db, monkeypatch):
    now = time.time()
    assert db.wake_delay() is None
    jid = db.enqueue("Org/Repo", 7, "first", "delivery")
    assert not db.enqueue("org/repo", 7, "second", "delivery")
    assert not db.enqueue("org/repo", 7, "first", "other")
    old = db.claim()
    assert old["id"] == jid and not db.claim()
    assert db.renew(old)
    monkeypatch.setattr(time, "time", lambda: now + 200)
    current = db.claim()
    assert not db.finish(old, "done")
    assert db.finish(current, "queued")
    assert db.wake_delay() == 60
    monkeypatch.setattr(time, "time", lambda: now + 261)
    assert db.claim()["attempts"] == 3
    monkeypatch.setattr(time, "time", lambda: now + 500)
    assert not db.claim()
    assert db.history(["org/repo"])[0]["error"] == "LeaseExpired"


async def test_retry_and_superseded(db, monkeypatch):
    settings = Settings(target_repo="org/repo", github_token="test")
    db.enqueue("org/repo", 1, "old")

    async def fail(state):
        raise TimeoutError()

    monkeypatch.setattr(review_graph, "ainvoke", fail)
    assert await execute(db, db.claim(), settings) == "queued"
    assert db.history(settings.repositories)[0]["error"] == "TimeoutError"
    db.enqueue("org/repo", 1, "new")

    async def outdated(state):
        raise Superseded()

    monkeypatch.setattr(review_graph, "ainvoke", outdated)
    assert await execute(db, db.claim(), settings) == "superseded"


def test_dashboard_owner_rules_and_feedback(db, monkeypatch):
    origin = "https://example.org"
    secret = "test" * 12
    for k, v in {
        "DASHBOARD_OWNER_ID": "12",
        "DASHBOARD_URL": origin,
        "DASHBOARD_SECRET": secret,
        "GITHUB_CLIENT_ID": "local",
        "GITHUB_CLIENT_SECRET": "local",
    }.items():
        monkeypatch.setenv(k, v)
    app = create_app(
        Settings(
            github_token="local",
            groq_api_key="local",
            github_webhook_secret="local",
            target_repo="org/repo",
        )
    )
    client = TestClient(app, base_url=origin)
    job = db.enqueue("org/repo", 1, "abc")
    db.finish(db.claim(), "done", {"findings": [{"title": "example"}]})
    db.enqueue("different/repo", 1, "abc")
    assert client.get("/api/session").json() == {"configured": True, "signed_in": False}
    assert client.get(f"/api/reviews/{job}/diff").status_code == 401
    assert client.get("/api/reviews").status_code == 401
    assert client.get("/auth/callback?state=fake&code=fake").status_code == 403
    denied = client.get("/auth/callback", headers={"accept": "text/html"}, follow_redirects=False)
    assert denied.status_code == 303 and denied.headers["location"] == "/#access"

    def sign(owner):
        client.cookies.set(
            "agcra",
            jwt.encode(
                {"sub": owner, "exp": int(time.time()) + 60, "aud": "dashboard"},
                secret,
                algorithm="HS256",
            ),
        )

    sign("99")
    assert client.get("/api/reviews").status_code == 403
    assert client.get(f"/api/reviews/{job}/diff").status_code == 403
    sign("12")
    assert client.get("/api/session").json()["signed_in"]
    other = db.enqueue("off/list", 42, "def")
    assert client.get(f"/api/reviews/{other}/diff").status_code == 404
    assert client.get("/api/reviews/missing/diff").status_code == 404
    fetch = MagicMock(return_value={"files": []})
    monkeypatch.setattr("src.dashboard.load_diff", fetch)
    diff = client.get(f"/api/reviews/{job}/diff")
    assert diff.json() == {"files": []} and diff.headers["cache-control"] == "no-store"
    assert fetch.call_args.args[1]["head"] == "abc"
    url = "/api/rules/org/repo"
    value = {"min_severity": "high"}
    assert client.put(url, json=value).status_code == 403
    client.headers.update({"Origin": origin})
    assert client.put(url, json=value).status_code == 200
    assert client.put("/api/rules/different/repo", json=value).status_code == 404
    assert client.put(f"/api/reviews/{job}/1", json={"vote": "dismissed"}).status_code == 404
    assert client.put(f"/api/reviews/{job}/0", json={"vote": "accepted"}).status_code == 200
    data = client.get("/api/reviews").json()
    assert data["rules"]["org/repo"]["min_severity"] == "high"
    assert len(data["rows"]) == 1 and data["rows"][0]["findings"][0]["vote"] == "accepted"
    for vote in ("false_positive", "confirmed", "dismissed", "unrated"):
        assert client.put(f"/api/reviews/{job}/0", json={"vote": vote}).status_code == 200
        assert client.get("/api/reviews").json()["rows"][0]["findings"][0]["vote"] == vote
    assert client.put(f"/api/reviews/{job}/0", json={"vote": "invalid"}).status_code == 422


def test_index_drops_stale_files_and_isolates_repos(db):
    read = MagicMock(return_value="from billing import charge_card\ncharge_card(1)")

    def index(repo, files):
        return index_snapshot(
            repo,
            files,
            read,
            db,
            [{"file_path": "billing.py", "formatted": "+L1 | def charge_card(n, currency):"}],
        )

    tree = [("client.py", "1", 45)]
    assert index("a/b", tree)[0]["billing.py"]
    assert index("a/b", tree)[1]["reused"] == 1
    assert not index("a/b", [])[0]["billing.py"]
    assert index("a/c", tree)[1]["reused"] == 0
    read.return_value = "print('irrelevant')"
    assert not index("a/b", [("client.py", "2", 20)])[0]["billing.py"]
    assert read.call_count == 3
    db.save_cache("a/b", "responses", {"k": "value"})
    assert not db.cached("a/c", "responses")


@pytest.mark.parametrize("path", ["main.ts", "main.tsx", "main.js", "main.jsx"])
def test_tree_sitter_anchors(path):
    assert symbols(path, "function compute(x) {\n  return other(x);\n}") == {1, 2}


def test_marker_checks_bot_identity_and_commit(monkeypatch):
    monkeypatch.setenv("GITHUB_APP_SLUG", "our-app")
    marker = "<!-- agcra:abc -->"
    review = SimpleNamespace(body=marker, user=SimpleNamespace(login="someone"), commit_id="abc")
    client = MagicMock()
    client._get_pr.return_value.get_reviews.return_value = [review]
    ctx = installation_token.set("fake")
    try:

        def match():
            return GitHubReviewClient.already_reviewed(client, "org/repo", 1, marker)

        assert not match()
        review.user.login = "our-app[bot]"
        assert match()
        review.commit_id = "def"
        assert not match()
    finally:
        installation_token.reset(ctx)


@pytest.mark.parametrize("confidence,expected", [(0.96, 1), (0.2, 0)])
async def test_specialist_graph_reviews_once(db, monkeypatch, confidence, expected):
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("MIN_CONFIDENCE", "0.80")
    mock = MagicMock()
    client = mock.return_value.__enter__.return_value
    client.get_pr_metadata.return_value = {"head_sha": "abc", "state": "open", "draft": False}
    client.get_pr_diff.return_value = [
        FileChange("demo.py", "added", 1, 0, 1, "@@ -0,0 +1 @@\n+total = w + h")
    ]
    client.get_file_content.return_value = "total = w + h"
    client.already_reviewed.return_value = False
    monkeypatch.setattr(nodes, "GitHubReviewClient", mock)

    def model(system, user):
        if "Specialty:" in system:
            return json.dumps(
                {
                    "findings": [
                        dict(
                            line=1,
                            source_line="total = w + h",
                            title="Wrong operation",
                            body="Use multiplication here.",
                            category="bug",
                            severity="high",
                        )
                    ]
                }
            )
        if "independently" in system:
            return json.dumps(
                dict(keep=True, confidence=confidence, reason="Area requires multiplication")
            )
        return "Summary"

    llm = MagicMock(side_effect=model)
    monkeypatch.setattr(nodes, "call_llm", llm)
    state = {"repo": "org/repo", "pr_number": 1, "expected_head": "abc", "profile": "specialists"}
    result = await review_graph.ainvoke(state)
    assert result["review_posted"] and len(result["candidates"]) == 4
    assert len(result["findings"]) == expected
    client.post_review.assert_called_once()
    submission = client.post_review.call_args.args[2]
    assert len(submission.comments) == expected and submission.commit_sha == "abc"
    client.already_reviewed.return_value = True
    nodes.post_results(result)
    client.post_review.assert_called_once()
    client.post_issue_comment.assert_not_called()
    with pytest.raises(Superseded):
        nodes.fetch_diff({**state, "expected_head": "old"})


async def test_python_check_reaches_one_inline_comment_when_all_models_are_silent(db, monkeypatch):
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("MIN_CONFIDENCE", "0.80")
    mock = MagicMock()
    client = mock.return_value.__enter__.return_value
    client.get_pr_metadata.return_value = {"head_sha": "abc", "state": "open", "draft": False}
    code = "def runs(xs, fn=None):\n    return map(fn, xs) if fn else xs"
    patch = "@@ -0,0 +1,2 @@\n+" + code.replace("\n", "\n+")
    client.get_pr_diff.return_value = [FileChange("api.py", "added", 2, 0, 2, patch)]
    client.get_file_content.return_value = code
    client.already_reviewed.return_value = False
    monkeypatch.setattr(nodes, "GitHubReviewClient", mock)
    llm = MagicMock(
        side_effect=lambda system, user: '{"findings":[]}' if "Specialty:" in system else "Summary"
    )
    monkeypatch.setattr(nodes, "call_llm", llm)
    result = await review_graph.ainvoke(
        {"repo": "org/repo", "pr_number": 1, "expected_head": "abc", "profile": "specialists"}
    )
    assert result["review_posted"] and llm.call_count == 5
    client.post_review.assert_called_once()
    (comment,) = client.post_review.call_args.args[2].comments
    assert comment.line == 2 and comment.path == "api.py" and "callback" in comment.body


async def test_retry_keeps_only_validated_responses(db, monkeypatch):
    from src.review.specialists import allow_reuse, memoized

    settings = Settings(target_repo="org/repo", github_token="test")
    db.enqueue("org/repo", 1, "head")

    async def partial(state):
        allow_reuse(memoized("logic", "diff", "model", lambda: '{"findings":[]}'))
        memoized("tests", "diff", "model", lambda: "incomplete json")
        return {"errors": ["tests review failed for private/path.py (RateLimitError)"]}

    monkeypatch.setattr(review_graph, "ainvoke", partial)
    assert await execute(db, db.claim(), settings) == "queued"
    assert db.history(settings.repositories)[0]["error"] == "Analysis / RateLimitError"
    assert list(db.cached("org/repo", "responses").values()) == ['{"findings":[]}']


def test_signature_and_model_overlap(monkeypatch):
    from src.review import specialists

    signature = {"file": "api.py", "line": 3, "evidence": "calls.py:8"}
    monkeypatch.setattr(specialists, "signatures", lambda state: [signature])
    duplicate = {
        "file": "calls.py",
        "line": 8,
        "title": "Missing required argument",
        "body": "Provide the quantity",
    }
    assert specialists.verify({"candidates": [duplicate]})["findings"] == [signature]
    other = {**duplicate, "title": "Invalid calculation", "body": "Check the subtotal"}
    assert not specialists.repeats_contract(other, {"calls.py:8"})
    assert not specialists.repeats_contract(duplicate, {"other.py:8"})


def test_submission_uses_absolute_head_line():
    from src.github_client.client import ReviewComment, ReviewSubmission

    client = MagicMock()
    submission = ReviewSubmission(
        body="review", comments=[ReviewComment("example.py", 4, "finding", line=125)]
    )
    GitHubReviewClient.post_review(client, "org/repo", 1, submission)
    args = client._get_pr.return_value.create_review.call_args.kwargs
    assert args["comments"] == [
        {"path": "example.py", "body": "finding", "line": 125, "side": "RIGHT"}
    ]


def test_no_text_has_no_score():
    result = nodes.generate_summary(
        {"repo": "org/repo", "pr_number": 1, "diff_chunks": [], "coverage": ["file.bin"]}
    )
    assert "quality_score" not in result
