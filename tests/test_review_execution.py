"""Exercise the compiled graph with no external requests or GitHub writes."""

import json
from unittest.mock import MagicMock

import pytest

from scripts.run_review import _run_review
from src.config import ConfigError, Settings
from src.github_client.client import FileChange
from src.review import nodes
from src.review.graph import review_graph


@pytest.fixture
def pipeline(monkeypatch):
    for key, value in {
        "LLM_PROVIDER": "groq", "GROQ_API_KEY": "test", "GITHUB_TOKEN": "test",
        "ANTHROPIC_API_KEY": "", "REVIEW_MODEL": "openai/gpt-oss-120b",
        "RAG_ENABLED": "false", "FEEDBACK_DB_PATH": ":memory:",
        "MIN_SEVERITY": "medium", "MAX_FINDINGS_PER_PR": "1",
    }.items():
        monkeypatch.setenv(key, value)
    github = MagicMock()
    client = github.return_value.__enter__.return_value
    client.get_pr_metadata.return_value = {"title": "Example", "body": "", "head_sha": "abc"}
    client.get_pr_diff.return_value = [
        FileChange("demo.py", "added", 1, 0, 1, "@@ -0,0 +1 @@\n+print(1)")
    ]
    client.get_file_content.return_value = "print(1)"
    finding = {"line": 1, "title": "Example", "severity": "medium", "body": "Details"}
    llm = MagicMock(side_effect=[
        json.dumps({"findings": [
            finding, finding, {**finding, "title": "Other", "severity": "low"},
        ]}),
        "Test summary",
    ])
    monkeypatch.setattr(nodes, "GitHubReviewClient", github)
    monkeypatch.setattr(nodes, "call_llm", llm)
    return github, client, llm


@pytest.mark.parametrize("public", [True, False])
async def test_dry_run_deduplicates_and_cannot_post(pipeline, public):
    github, client, _ = pipeline
    result = await _run_review(review_graph, {"repo": "owner/demo", "pr_number": 1}, True, public)
    assert [f["title"] for f in result["findings"]] == ["Example"]
    assert not result.get("review_posted")
    for call in github.call_args_list:
        assert call.kwargs["token"] == (None if public else "test")
    client.post_review.assert_not_called()
    client.post_issue_comment.assert_not_called()


async def test_publish_mode_posts_once_to_mock(pipeline):
    _, client, _ = pipeline
    result = await _run_review(review_graph, {"repo": "owner/demo", "pr_number": 1}, False)
    assert result["review_posted"]
    client.post_review.assert_called_once()
    assert len(client.post_review.call_args.args[2].comments) == 1
    client.post_issue_comment.assert_called_once()


async def test_failed_analysis_never_posts_a_clean_review(pipeline):
    _, client, llm = pipeline
    llm.side_effect = RuntimeError("provider unavailable")
    result = await _run_review(review_graph, {"repo": "owner/demo", "pr_number": 1}, False)
    assert result["errors"] and not result.get("review_posted")
    client.post_review.assert_not_called()
    client.post_issue_comment.assert_not_called()


def test_groq_only_requires_selected_provider():
    Settings(github_token="test", groq_api_key="test").validate()
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        Settings(github_token="test", anthropic_api_key="unused").validate()


@pytest.mark.parametrize("status, code, retry", [
    (400, "model_decommissioned", True),
    (404, "model_not_found", True),
    (401, "invalid_api_key", False),
    (429, "rate_limit_exceeded", False),
])
def test_groq_fallback(monkeypatch, status, code, retry):
    import groq
    import httpx

    monkeypatch.setattr(nodes, "load_settings", lambda **_: Settings(
        groq_api_key="test", review_model="primary", groq_fallback_model="backup",
    ))
    groq_client = MagicMock()
    monkeypatch.setattr(groq, "Groq", groq_client)
    complete = groq_client.return_value.__enter__.return_value.chat.completions.create
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.groq.com"))
    result = MagicMock()
    result.choices[0].message.content = "sample"
    complete.side_effect = [
        groq.APIStatusError("unavailable", response=response, body={"error": {"code": code}}),
        result,
    ]
    if retry:
        assert nodes.call_llm("review", "sample") == "sample"
        assert [c.kwargs["model"] for c in complete.call_args_list] == ["primary", "backup"]
    else:
        with pytest.raises(groq.APIStatusError):
            nodes.call_llm("review", "sample")
        complete.assert_called_once()
