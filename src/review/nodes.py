"""
LangGraph node functions for the review pipeline.

Each function takes the current ReviewState and returns a partial
state update. These are wired together in graph.py.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time

from src.config import load_settings
from src.github_client.client import (
    GitHubReviewClient,
    ReviewComment,
    ReviewSubmission,
    github_token,
)
from src.github_client.diff_parser import DiffParser, format_diff_for_review
from src.review.prompts import (
    CHUNK_REVIEW_SYSTEM,
    CHUNK_REVIEW_USER,
    SUMMARY_SYSTEM,
    SUMMARY_USER,
)
from src.review.specialists import account, memoized, signatures
from src.review.state import ReviewState

logger = logging.getLogger(__name__)
# Keep free-tier retries from racing each other for the same token budget.
_groq_slots = threading.BoundedSemaphore(max(1, int(os.getenv("GROQ_CONCURRENCY", "1"))))


def call_llm(system: str, user: str) -> str:
    """
    Provider-agnostic LLM call. Routes to Groq, Gemini, or Anthropic
    based on the LLM_PROVIDER environment variable.

    Returns the raw text response from the model.
    """
    settings = load_settings(public=True)  # No GitHub credentials needed for inference.
    provider = settings.llm_provider
    model = settings.review_model

    if provider == "groq":
        from groq import APIStatusError, Groq

        def complete(model_id: str) -> str:
            options = {"reasoning_effort": "low"} if model_id.startswith("openai/gpt-oss-") else {}
            # Reviews and verdicts are structured. The summary is Markdown.
            if system != SUMMARY_SYSTEM and "JSON" in system:
                options["response_format"] = {"type": "json_object"}
            with _groq_slots:
                for attempt in range(3):
                    try:
                        response = client.chat.completions.create(
                            model=model_id,
                            messages=[
                                {"role": "system", "content": system},
                                {"role": "user", "content": user},
                            ],
                            max_completion_tokens=2048,
                            **options,
                        )
                        break
                    except APIStatusError as exc:
                        wait = exc.response.headers.get("retry-after", "")
                        try:
                            seconds = float(wait)
                        except ValueError:
                            seconds = 0
                        if attempt == 2 or exc.status_code != 429 or not 0 < seconds <= 65:
                            raise
                        time.sleep(seconds + 1)
            account(response, model_id)
            return response.choices[0].message.content

        with Groq(api_key=settings.groq_api_key, timeout=45.0, max_retries=0) as client:
            try:
                return memoized(system, user, model, lambda: complete(model))
            except APIStatusError as exc:
                fallback = settings.groq_fallback_model
                body = exc.body if isinstance(exc.body, dict) else {}
                error = body.get("error", body)
                code = error.get("code") if isinstance(error, dict) else None
                unavailable = exc.status_code == 404 or code in (
                    "model_decommissioned",
                    "model_not_found",
                )
                if not unavailable or not fallback or fallback == model:
                    raise
                logger.warning("Groq model %s unavailable, using %s", model, fallback)
                return memoized(system, user, fallback, lambda: complete(fallback))

    elif provider == "gemini":
        from google import genai
        from google.genai import types

        api_key = settings.gemini_api_key
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=4096,
            ),
        )
        return response.text

    else:  # anthropic
        from anthropic import Anthropic

        api_key = settings.anthropic_api_key
        client = Anthropic(api_key=api_key)
        response = client.messages.create(
            model=model,
            max_tokens=4096,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return response.content[0].text


# ── Node 1: Fetch Diff ─────────────────────────────────────────


def fetch_diff(state: ReviewState) -> dict:
    """
    Fetch the PR diff and metadata from GitHub.

    Populates: diff_chunks, pr_metadata
    """
    repo = state["repo"]
    pr_number = state["pr_number"]
    logger.info(f"📥 Fetching diff for {repo} PR #{pr_number}")

    token = None if state.get("public") else github_token()

    with GitHubReviewClient(token=token) as client:
        # Fetch metadata
        pr_metadata = client.get_pr_metadata(repo, pr_number)

        if state.get("expected_head") and (
            pr_metadata.get("head_sha") != state["expected_head"]
            or pr_metadata.get("state") != "open"
            or pr_metadata.get("draft")
        ):
            from src.worker import Superseded

            raise Superseded()
        # Fetch file changes
        file_changes = client.get_pr_diff(repo, pr_number)

    # Parse diffs into structured chunks
    parser = DiffParser()
    file_diffs = parser.parse_pr_files(file_changes)

    # Convert to serializable dicts for state
    diff_chunks = []
    for fd in file_diffs:
        diff_chunks.append(
            {
                "file_path": fd.file_path,
                "total_additions": fd.total_additions,
                "total_deletions": fd.total_deletions,
                "formatted": format_diff_for_review(fd),
                "hunks": [
                    {
                        "old_start": h.old_start,
                        "new_start": h.new_start,
                        "section_header": h.section_header,
                        "lines": [
                            {
                                "content": ln.content,
                                "line_type": ln.line_type,
                                "new_line_number": ln.new_line_number,
                                "diff_position": ln.diff_position,
                            }
                            for ln in h.lines
                        ],
                    }
                    for h in fd.hunks
                ],
            }
        )

    logger.info(
        f"📋 Parsed {len(diff_chunks)} files, "
        f"+{pr_metadata.get('additions', 0)}/-{pr_metadata.get('deletions', 0)}"
    )

    return {
        "diff_chunks": diff_chunks,
        "coverage": [f.filename for f in file_changes if not f.patch or not f.additions],
        "pr_metadata": pr_metadata,
        "errors": [],
    }


# ── Node 2: Fetch File Context ─────────────────────────────────


def fetch_file_context(state: ReviewState) -> dict:
    """
    Fetch full file content for each changed file.

    Gives the reviewer surrounding context beyond just the diff hunk.
    Populates: file_contents
    """
    repo = state["repo"]
    pr_metadata = state.get("pr_metadata", {})
    diff_chunks = state.get("diff_chunks", [])
    head_sha = pr_metadata.get("head_sha", "main")

    logger.info(f"📄 Fetching file contents for {len(diff_chunks)} files")

    token = None if state.get("public") else github_token()

    file_contents: dict[str, str] = {}
    errors: list[str] = []

    source_budget = 4_000_000
    with GitHubReviewClient(token=token) as client:
        for chunk in diff_chunks:
            file_path = chunk["file_path"]
            try:
                content = client.get_file_content(repo, file_path, ref=head_sha)
                if content:
                    # Keep distant hunks addressable. Prompt builders bound the token count.
                    if state.get("profile") == "specialists":
                        content = content[: min(source_budget, 1_000_000)]
                        source_budget -= len(content)
                    elif len(content) > 15000:
                        content = content[:15000] + "\n\n... (truncated, file too large)"
                    file_contents[file_path] = content
            except Exception as e:
                logger.warning(f"Could not fetch {file_path}: {type(e).__name__}")
                errors.append(f"Could not fetch {file_path}: {type(e).__name__}")

    logger.info(f"📄 Fetched content for {len(file_contents)}/{len(diff_chunks)} files")

    return {
        "file_contents": file_contents,
        "errors": errors,
    }


# ── Node 3: Query RAG ──────────────────────────────────────────


def query_rag(state: ReviewState) -> dict:
    """Retrieve per-file citations from the current PR head, including unchanged callers."""
    if os.getenv("RAG_ENABLED", "true").lower() == "false" or state.get("profile") == "baseline":
        return {}
    from src.rag.repository import index_snapshot
    from src.storage import store

    try:
        with GitHubReviewClient(token=None if state.get("public") else github_token()) as client:
            entries, read = client.snapshot(state["repo"], state["pr_metadata"]["head_sha"])
            contexts, stats = index_snapshot(
                state["repo"],
                entries,
                read,
                store(),
                state["diff_chunks"],
                os.getenv("EMBEDDING_MODE", "hash"),
            )
            return {"contexts": contexts, "index_stats": stats}
    except Exception as exc:
        logger.warning("Repository context unavailable (%s)", type(exc).__name__)
        return {"index_stats": {"unavailable": True}}


def load_feedback(state: ReviewState) -> dict:
    """
    Load previously dismissed suggestions from the feedback store.

    Populates: past_dismissed
    """
    repo = state["repo"]
    logger.info("📚 Loading feedback history...")

    past_dismissed: list[str] = []

    try:
        from src.feedback.store import FeedbackStore

        with FeedbackStore() as feedback:
            past_dismissed = feedback.get_dismissed_patterns(repo, limit=50)
        from src.storage import store

        db = store()
        for job in db.history([repo.lower()], limit=20):
            past_dismissed.extend(
                f["title"] for f in job.get("findings", []) if f.get("vote") == "dismissed"
            )
        rules = db.rules(repo)
        logger.info(f"📚 Loaded {len(past_dismissed)} dismissed patterns")

    except ImportError:
        logger.info("⏭ Feedback store not available. Skipping.")
    except Exception as e:
        logger.warning(f"⚠ Feedback load failed: {type(e).__name__}")

    return {
        "past_dismissed": past_dismissed,
        "rules": locals().get("rules", {}),
        "errors": [],
    }


# ── Node 5: Review Chunks (Core AI Node) ───────────────────────


def review_chunks(state: ReviewState) -> dict:
    """
    Send each diff chunk to Claude for analysis.

    This is the core AI node. For each changed file, builds a prompt
    with the diff, file context, similar patterns, and dismissed
    patterns, then calls the configured model and parses the structured JSON response.

    Populates: findings
    """
    diff_chunks = state.get("diff_chunks", [])
    pr_metadata = state.get("pr_metadata", {})
    file_contents = state.get("file_contents", {})
    similar_patterns = state.get("similar_patterns", [])
    past_dismissed = state.get("past_dismissed", [])

    logger.info(f"🤖 Reviewing {len(diff_chunks)} file diffs with LLM...")

    # Build dismissed patterns context
    dismissed_text = (
        "None" if not past_dismissed else "\n".join(f"- {p}" for p in past_dismissed[:20])
    )

    # Build similar patterns context
    patterns_text = (
        "No codebase patterns indexed."
        if not similar_patterns
        else "\n\n".join(similar_patterns[:10])
    )

    all_findings: list[dict] = signatures(state)
    errors: list[str] = []

    for chunk in diff_chunks:
        file_path = chunk["file_path"]
        formatted_diff = chunk.get("formatted", "")

        if not formatted_diff.strip():
            continue

        if state.get("contexts"):
            from src.review.specialists import evidence

            patterns_text = evidence(state, file_path)
        # Get full file context
        file_context = file_contents.get(file_path, "(full file content not available)")

        # Build the system prompt with dismissed patterns
        system_prompt = CHUNK_REVIEW_SYSTEM.format(dismissed_patterns=dismissed_text)

        if state.get("rules", {}).get("guidance"):
            system_prompt += "\nRepository guidance: " + state["rules"]["guidance"]
        # Build the user prompt
        user_prompt = CHUNK_REVIEW_USER.format(
            pr_title=pr_metadata.get("title", ""),
            pr_description=pr_metadata.get("body", "")[:1000],
            pr_author=pr_metadata.get("author", ""),
            diff_chunk=formatted_diff,
            file_context=file_context[:8000],  # limit context size
            similar_patterns=patterns_text[:4000],
        )

        try:
            response_text = call_llm(system=system_prompt, user=user_prompt).strip()

            # Handle markdown-fenced JSON
            if response_text.startswith("```"):
                lines = response_text.split("\n")
                response_text = "\n".join(lines[1:-1])

            result = json.loads(response_text)
            findings = result.get("findings", [])

            # Add diff position mapping for each finding
            for finding in findings:
                finding["file"] = file_path  # ensure correct file path
                anchor = _find_added_line(
                    chunk, finding.get("line"), finding.pop("source_line", "")
                )
                if anchor:
                    finding["line"] = anchor["new_line_number"]
                # Leave ambiguous locations in the summary instead of guessing.
                finding["position"] = anchor["diff_position"] if anchor else None

            all_findings.extend(findings)

            logger.info(f"  📝 {file_path}: {len(findings)} findings")

        except json.JSONDecodeError as e:
            logger.error(f"  ❌ Failed to parse model response for {file_path}: {type(e).__name__}")
            errors.append(f"JSON parse error for {file_path}: {type(e).__name__}")
        except Exception as e:
            logger.error(f"  ❌ Review failed for {file_path}: {type(e).__name__}")
            errors.append(f"Review error for {file_path}: {type(e).__name__}")

    logger.info(f"🤖 Review complete: {len(all_findings)} total findings")

    return {
        "findings": all_findings,
        "errors": errors,
    }


def _find_added_line(chunk: dict, number: int | None, source: str) -> dict | None:
    """Cross-check a model's line number against the quoted code in the patch."""
    source = (source or "").strip()
    matches = []
    for hunk in chunk.get("hunks", []):
        for line in hunk.get("lines", []):
            if line["line_type"] != "add" or not line["content"].strip():
                continue
            if source and line["content"].strip() != source:
                continue
            if line["new_line_number"] == number:
                return line
            if source:
                matches.append(line)
    return matches[0] if len(matches) == 1 else None


# ── Node 6: Aggregate Findings ─────────────────────────────────


def aggregate_findings(state: ReviewState) -> dict:
    """
    Deduplicate, sort, and filter findings.

    Sorts by severity (high → medium → low), removes duplicates,
    and applies the max findings limit.

    Updates: findings
    """
    findings = state.get("findings", [])
    _past_dismissed = state.get("past_dismissed", [])  # noqa: F841

    logger.info(f"📊 Aggregating {len(findings)} findings...")

    settings = load_settings(public=bool(state.get("public")))
    max_findings = settings.max_findings_per_pr
    min_severity = state.get("rules", {}).get("min_severity", settings.min_severity)

    # Severity ordering
    severity_rank = {"high": 0, "medium": 1, "low": 2}
    min_rank = severity_rank.get(min_severity, 2)

    # Filter by minimum severity
    filtered = [f for f in findings if severity_rank.get(f.get("severity", "low"), 2) <= min_rank]

    # Deduplicate by file + line + title
    seen = set()
    deduped = []
    for f in filtered:
        key = (f.get("file", ""), f.get("line", 0), f.get("title", ""))
        if key not in seen:
            seen.add(key)
            deduped.append(f)

    # Sort by severity (high first)
    deduped.sort(key=lambda f: severity_rank.get(f.get("severity", "low"), 2))

    # Apply max limit
    final = deduped[:max_findings]

    logger.info(
        f"📊 Aggregated: {len(findings)} → {len(filtered)} (severity filter) "
        f"→ {len(deduped)} (deduped) → {len(final)} (capped)"
    )

    return {
        "findings": final,
    }


# ── Node 7: Generate Summary ───────────────────────────────────


def generate_summary(state: ReviewState) -> dict:
    """
    Generate the final summary comment with quality score.

    Calls the configured model to produce a polished markdown summary based on
    all aggregated findings.

    Populates: summary, quality_score, top_concerns
    """
    findings = state.get("findings", [])
    pr_metadata = state.get("pr_metadata", {})
    repo = state["repo"]
    pr_number = state["pr_number"]

    if state.get("errors"):
        return {"summary": "Review incomplete. No comments posted.", "review_posted": False}
    logger.info("Generating review summary...")

    count = sum(bool(chunk.get("total_additions", 1)) for chunk in state.get("diff_chunks", []))
    if not count and state.get("coverage"):
        return {
            "summary": "No added text lines to review. Binary changes and deletions require manual review.",
            "top_concerns": [],
            "errors": [],
        }

    # Build findings JSON for the prompt
    findings_json = json.dumps(findings, indent=2) if findings else "No issues found."

    user_prompt = SUMMARY_USER.format(
        repo=repo,
        pr_number=pr_number,
        pr_title=pr_metadata.get("title", ""),
        pr_author=pr_metadata.get("author", ""),
        files_changed=pr_metadata.get("changed_files", 0),
        additions=pr_metadata.get("additions", 0),
        deletions=pr_metadata.get("deletions", 0),
        findings_json=findings_json,
    )

    try:
        body = call_llm(system=SUMMARY_SYSTEM, user=user_prompt).strip()
        lines = body.splitlines()
        if (
            len(lines) >= 2
            and lines[0].strip().lower() in {"```markdown", "```md", "```"}
            and lines[-1].strip() == "```"
        ):
            body = "\n".join(lines[1:-1]).strip()
        if not body:
            raise ValueError("Empty review summary")

        # Calculate quality score based on findings
        high_count = sum(1 for f in findings if f.get("severity") == "high")
        medium_count = sum(1 for f in findings if f.get("severity") == "medium")
        low_count = sum(1 for f in findings if f.get("severity") == "low")

        if high_count >= 3:
            quality_score = 2
        elif high_count >= 1:
            quality_score = 4
        elif medium_count >= 5:
            quality_score = 5
        elif medium_count >= 2:
            quality_score = 6
        elif medium_count >= 1:
            quality_score = 7
        elif low_count >= 1:
            quality_score = 8
        else:
            quality_score = 9

        summary = (
            "## 🤖 AGCRA — Automated Code Review\n\n"
            f"**Quality score** {quality_score}/10 · "
            f"**Files reviewed** {count} · "
            f"**Issues found** {len(findings)} "
            f"({high_count} high, {medium_count} medium, {low_count} low)\n\n"
            f"{body}"
        )

        skipped = state.get("coverage", [])
        if skipped:
            summary += f"\n\n_Excluded {len(skipped)} files without reviewable additions._"
        if state.get("index_stats", {}).get("unavailable"):
            summary += "\n\n_Repository context was unavailable. Reviewed the patch only._"
        elif state.get("index_stats", {}).get("skipped"):
            summary += "\n\n_Repository context was limited by the indexing budget._"
        # Extract top concerns
        top_concerns = []
        for f in findings[:3]:
            concern = f"[{f.get('severity', 'unknown').upper()}] {f.get('title', 'Unknown issue')}"
            top_concerns.append(concern)

        logger.info(f"📝 Summary generated — Quality score: {quality_score}/10")

        return {
            "summary": summary,
            "quality_score": quality_score,
            "top_concerns": top_concerns,
            "errors": [],
        }

    except Exception as e:
        logger.error(f"❌ Summary generation failed: {type(e).__name__}")
        # Fallback summary
        return {
            "summary": (
                f"## 🤖 AGCRA — Automated Code Review\n\n"
                f"Review completed with {len(findings)} findings. "
                f"Summary generation encountered an error."
            ),
            "quality_score": 5,
            "top_concerns": [],
            "errors": [f"Summary generation failed: {type(e).__name__}"],
        }


# ── Node 8: Post Results ───────────────────────────────────────


def post_results(state: ReviewState) -> dict:
    """
    Post review comments and summary to GitHub.

    Posts inline comments for each finding (mapped to correct diff
    positions) and a summary comment with the quality score.

    Populates: review_posted
    """
    repo = state["repo"]
    pr_number = state["pr_number"]
    findings = state.get("findings", [])
    summary = state.get("summary", "")

    if state.get("dry_run") or state.get("public") or state.get("errors"):
        return {"review_posted": False}
    logger.info("Posting review to %s #%s", repo, pr_number)
    settings = load_settings()
    token = github_token()
    review_event = settings.review_event

    try:
        with GitHubReviewClient(token=token) as client:
            # Build inline comments from findings
            inline_comments = []
            for f in findings:
                position = f.get("position")
                if position and position > 0:
                    severity_emoji = {
                        "high": "🔴",
                        "medium": "🟡",
                        "low": "🔵",
                    }.get(f.get("severity", "low"), "⚪")

                    comment_body = (
                        f"{severity_emoji} **{f.get('title', 'Issue')}** "
                        f"({f.get('severity', 'unknown')} / {f.get('category', 'general')})\n\n"
                        f"{f.get('body', '')}"
                    )

                    if f.get("suggested_fix"):
                        comment_body += f"\n\n**Suggested fix:**\n```\n{f['suggested_fix']}\n```"

                    inline_comments.append(
                        ReviewComment(
                            path=f.get("file", ""),
                            position=position,
                            line=f.get("line"),
                            body=comment_body,
                        )
                    )

            # Publish inline findings and summary in one commit-pinned request for webhook jobs.
            head = state.get("expected_head")
            if head:
                marker = f"<!-- agcra:{head} -->"
                if not client.already_reviewed(repo, pr_number, marker):
                    client.post_review(
                        repo,
                        pr_number,
                        ReviewSubmission(
                            body=summary + "\n\n" + marker,
                            event=review_event if inline_comments else "COMMENT",
                            comments=inline_comments,
                            commit_sha=head,
                        ),
                    )
            elif inline_comments:
                submission = ReviewSubmission(
                    body=f"AGCRA found {len(findings)} issue(s) in this PR.",
                    event=review_event,
                    comments=inline_comments,
                )
                client.post_review(repo, pr_number, submission)

            # Post the summary as a separate issue comment
            if summary and not head:
                client.post_issue_comment(repo, pr_number, summary)

        logger.info(
            f"✅ Posted {len(inline_comments)} inline comments "
            f"and summary to {repo} PR #{pr_number}"
        )

        # Record the review in feedback store
        try:
            from src.feedback.store import FeedbackStore

            store = FeedbackStore()
            store.record_review(
                repo=repo,
                pr_number=pr_number,
                quality_score=state.get("quality_score", 0),
                findings_count=len(findings),
            )
        except Exception as e:
            logger.warning(f"Could not record review in feedback store: {e}")

        return {
            "review_posted": True,
            "errors": [],
        }

    except Exception as e:
        logger.error(f"❌ Failed to post results: {type(e).__name__}")
        return {
            "review_posted": False,
            "errors": [f"Failed to post results: {type(e).__name__}"],
        }
