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
        "REVIEW_MODEL": "openai/gpt-oss-120b",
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


async def test_inline_review_anchors_to_code_and_renders_markdown(pipeline):
    _, client, llm = pipeline
    code = 'def area(w, h):\n    """Calculate area."""\n    return w + h'
    patch = "@@ -0,0 +1,3 @@\n+" + code.replace("\n", "\n+")
    client.get_pr_diff.return_value = [FileChange("demo.py", "added", 3, 0, 3, patch)]
    client.get_file_content.return_value = code
    llm.side_effect = [
        json.dumps({"findings": [{
            "line": 2, "source_line": "return w + h", "severity": "high",
            "title": "Wrong formula", "body": "Use multiplication.",
        }]}),
        "```markdown\nMultiply the dimensions.\n\n```python\nreturn w * h\n```\n```",
    ]
    result = await _run_review(review_graph, {"repo": "owner/demo", "pr_number": 1}, False)
    assert "+L3 |     return w + h" in llm.call_args_list[0].kwargs["user"]
    assert result["findings"][0]["line"] == 3
    assert client.post_review.call_args.args[2].comments[0].position == 3
    summary = client.post_issue_comment.call_args.args[2]
    assert summary.startswith("## 🤖 AGCRA")
    assert f"**Quality score** {result['quality_score']}/10" in summary
    assert "```markdown" not in summary
    assert summary.endswith("```python\nreturn w * h\n```")


def test_ambiguous_and_unmatched_quotes_stay_in_summary():
    lines = [
        {"line_type": "add", "new_line_number": n, "content": "return x"}
        for n in (3, 8)
    ]
    lines.append({"line_type": "context", "new_line_number": 4, "content": "pass"})
    chunk = {"hunks": [{"lines": lines}]}
    assert nodes._find_added_line(chunk, 4, "return x") is None
    assert nodes._find_added_line(chunk, 3, "return y") is None
    assert nodes._find_added_line(chunk, 4, "pass") is None
    assert nodes._find_added_line(chunk, 8, "return x") == lines[1]


async def test_failed_analysis_never_posts_a_clean_review(pipeline):
    _, client, llm = pipeline
    llm.side_effect = RuntimeError("provider unavailable")
    result = await _run_review(review_graph, {"repo": "owner/demo", "pr_number": 1}, False)
    assert result["errors"] and not result.get("review_posted")
    client.post_review.assert_not_called()
    client.post_issue_comment.assert_not_called()


def test_groq_requires_key():
    Settings(github_token="test", groq_api_key="test").validate()
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        Settings(github_token="test").validate()


def test_groq_defaults_and_legacy_provider_guard(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("REVIEW_MODEL", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test")
    assert nodes.load_settings(public=True).review_model == Settings.review_model
    monkeypatch.setenv("LLM_PROVIDER", "other")
    with pytest.raises(ConfigError, match="LLM_PROVIDER"):
        nodes.load_settings(public=True)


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


async def test_specialist_graph_catches_boundary_when_model_is_silent(pipeline, monkeypatch):
    _, client, llm = pipeline
    monkeypatch.setenv("REVIEW_PROFILE", "specialists")
    monkeypatch.setenv("MIN_CONFIDENCE", "0.8")
    patch = "@@ -1,2 +1,2 @@\n def rate(x:int):\n-    return 0 if x<=8 else 1/(x-8)\n+    return 0 if x<8 else 1/(x-8)"
    client.get_pr_diff.return_value = [FileChange("demo.py", "modified", 1, 1, 2, patch)]
    client.get_file_content.return_value = "def rate(x:int):\n    return 0 if x<8 else 1/(x-8)"
    llm.side_effect = None
    llm.return_value = json.dumps({"findings": []})
    result = await _run_review(review_graph, {"repo": "owner/demo", "pr_number": 1}, True, True)
    assert not result.get("errors")
    (finding,) = result["findings"]
    assert finding["reviewer"] == "flow"
    assert finding["line"] == 2 and "ZeroDivisionError" in finding["body"]
    client.post_review.assert_not_called()
    client.post_issue_comment.assert_not_called()


async def test_object_regression_in_specialist_dry_run(pipeline, monkeypatch):
    _, client, llm = pipeline
    monkeypatch.setenv("REVIEW_PROFILE","specialists")
    monkeypatch.setenv("MIN_CONFIDENCE","0.8")
    before = "class Box:\n    def value(self, n): return n + 1"
    after = before.replace("+ 1", "+ 2")
    tests = "from demo import Box\ndef test_box():\n    assert Box().value(2) == 3"
    patch = "@@ -1,2 +1,2 @@\n class Box:\n-    def value(self, n): return n + 1\n+    def value(self, n): return n + 2"
    client.get_pr_diff.return_value=[
        FileChange("demo.py","modified",1,1,2,patch),
        FileChange("test_demo.py","added",3,0,3,"@@ -0,0 +1,3 @@\n+"+tests.replace("\n","\n+")),
    ]
    client.get_file_content.side_effect=lambda repo,path,ref: after if path=="demo.py" else tests
    llm.side_effect=None
    llm.return_value=json.dumps({"findings":[]})
    result=await _run_review(review_graph,{"repo":"owner/demo","pr_number":1},True,True)
    assert not result.get("errors")
    (finding,)=result["findings"]
    assert finding["reviewer"]=="regression" and finding["line"]==2
    assert "Box.value" in finding["body"]
    client.post_review.assert_not_called()
    client.post_issue_comment.assert_not_called()
