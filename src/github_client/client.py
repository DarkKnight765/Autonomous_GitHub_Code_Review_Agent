"""
GitHub API client wrapper using PyGithub.

Provides a clean interface for all GitHub operations needed by the
review pipeline: fetching PRs, reading diffs, posting review comments.
"""

from __future__ import annotations

import base64
import logging
import os
from contextvars import ContextVar
from dataclasses import dataclass, field

from github import Auth, Github
from github.PullRequest import PullRequest
from github.Repository import Repository

logger = logging.getLogger(__name__)
installation_token = ContextVar("installation_token", default=None)


def github_token():
    return installation_token.get() or os.getenv("GITHUB_TOKEN") or None


def app_credential(settings, installation: int, repo: str, *, read_only=False) -> str:
    """Mint a short-lived credential scoped to this repository."""
    import httpx

    auth = Auth.AppAuth(settings.app_id, settings.app_key)
    result = httpx.post(
        f"https://api.github.com/app/installations/{int(installation)}/access_tokens",
        headers={"Authorization": "Bearer " + auth.create_jwt()},
        json={
            "repositories": [repo.split("/")[1]],
            "permissions": {"contents": "read", "pull_requests": "read" if read_only else "write"},
        },
        timeout=20,
    )
    result.raise_for_status()
    return result.json()["token"]


@dataclass
class FileChange:
    """Represents a single file changed in a pull request."""

    filename: str
    status: str  # added, modified, removed, renamed
    additions: int
    deletions: int
    changes: int
    patch: str | None  # unified diff patch (None for binary files)
    previous_filename: str | None = None  # for renames


@dataclass
class ReviewComment:
    """An inline review comment to post on a specific line."""

    path: str  # file path relative to repo root
    position: int  # line position in the diff (NOT the absolute line number)
    body: str  # markdown comment body
    line: int | None = None  # absolute line on the PR head


@dataclass
class ReviewSubmission:
    """A complete review to submit on a pull request."""

    body: str  # summary comment
    event: str = "COMMENT"  # COMMENT, APPROVE, REQUEST_CHANGES
    comments: list[ReviewComment] = field(default_factory=list)
    commit_sha: str = ""


class GitHubReviewClient:
    """
    Wraps PyGithub for all GitHub operations needed by AGCRA.

    Usage:
        client = GitHubReviewClient(token="ghp_...")
        diff = client.get_pr_diff("owner/repo", 42)
        client.post_review("owner/repo", 42, submission)
    """

    def __init__(self, token: str | None) -> None:
        self._gh = Github(auth=Auth.Token(token)) if token else Github()
        logger.debug("GitHubReviewClient initialized")

    def _get_repo(self, repo_full_name: str) -> Repository:
        """Get a repository by full name (owner/repo)."""
        return self._gh.get_repo(repo_full_name)

    def _get_pr(self, repo_full_name: str, pr_number: int) -> PullRequest:
        """Get a pull request by repository and number."""
        repo = self._get_repo(repo_full_name)
        return repo.get_pull(pr_number)

    # ── Read Operations ─────────────────────────────────────────

    def snapshot(self, repo: str, head: str):
        """Use blob IDs instead of checking out or executing a contributor's code."""
        project = self._get_repo(repo)
        tree = project.get_git_tree(head, recursive=True)
        if tree.truncated:
            raise ValueError("GitHub returned an incomplete tree")
        entries = [
            (item.path, item.sha, item.size or 0)
            for item in tree.tree
            if item.type == "blob" and item.mode in {"100644", "100755"}
        ]

        def read(path, sha):
            try:
                return base64.b64decode(project.get_git_blob(sha).content).decode("utf-8")
            except UnicodeDecodeError:
                return ""

        return entries, read

    def already_reviewed(self, repo: str, number: int, marker: str) -> bool:
        slug = os.getenv("GITHUB_APP_SLUG", "").lower()
        author = slug + "[bot]" if installation_token.get() and slug else None
        for review in self._get_pr(repo, number).get_reviews():
            if marker not in (review.body or "") or not review.user:
                continue
            if not author:
                author = self._gh.get_user().login.lower()
            if (
                review.user.login.lower() == author
                and marker == f"<!-- agcra:{review.commit_id} -->"
            ):
                return True
        return False

    def get_pr_metadata(self, repo_full_name: str, pr_number: int) -> dict:
        """
        Get pull request metadata.

        Returns:
            Dict with title, body, author, branches, stats, etc.
        """
        pr = self._get_pr(repo_full_name, pr_number)
        return {
            "number": pr.number,
            "title": pr.title,
            "body": pr.body or "",
            "author": pr.user.login,
            "head_ref": pr.head.ref,
            "base_ref": pr.base.ref,
            "head_sha": pr.head.sha,
            "base_sha": pr.base.sha,
            "additions": pr.additions,
            "deletions": pr.deletions,
            "changed_files": pr.changed_files,
            "html_url": pr.html_url,
            "created_at": str(pr.created_at),
            "draft": pr.draft,
            "state": pr.state,
        }

    def get_pr_diff(self, repo_full_name: str, pr_number: int) -> list[FileChange]:
        """
        Get all file changes (diffs) for a pull request.

        Returns:
            List of FileChange objects with patch data for each changed file.
        """
        pr = self._get_pr(repo_full_name, pr_number)
        files = pr.get_files()

        changes: list[FileChange] = []
        for f in files:
            changes.append(
                FileChange(
                    filename=f.filename,
                    status=f.status,
                    additions=f.additions,
                    deletions=f.deletions,
                    changes=f.changes,
                    patch=f.patch,  # None for binary files
                    previous_filename=f.previous_filename,
                )
            )

        logger.info(f"Fetched {len(changes)} file changes for {repo_full_name} PR #{pr_number}")
        return changes

    def get_pr_file_list(self, repo_full_name: str, pr_number: int) -> list[str]:
        """Get just the list of changed file paths in a PR."""
        pr = self._get_pr(repo_full_name, pr_number)
        return [f.filename for f in pr.get_files()]

    def get_file_content(
        self,
        repo_full_name: str,
        file_path: str,
        ref: str = "main",
    ) -> str | None:
        """
        Get the content of a file at a specific ref (branch/commit).

        Returns:
            The decoded file content as a string, or None if the file
            doesn't exist or is binary.
        """
        try:
            repo = self._get_repo(repo_full_name)
            content = repo.get_contents(file_path, ref=ref)

            # get_contents can return a list for directories
            if isinstance(content, list):
                logger.warning(f"{file_path} is a directory, not a file")
                return None

            return content.decoded_content.decode("utf-8")

        except Exception as e:
            logger.warning(f"Could not fetch {file_path}@{ref}: {e}")
            return None

    # ── Write Operations ────────────────────────────────────────

    def post_review(
        self,
        repo_full_name: str,
        pr_number: int,
        submission: ReviewSubmission,
    ) -> None:
        """
        Post a complete review on a pull request.

        This creates a review with an overall comment and optional
        inline comments on specific lines.
        """
        pr = self._get_pr(repo_full_name, pr_number)

        # Build the comments list for PyGithub
        comments = []
        for c in submission.comments:
            comments.append(
                {
                    "path": c.path,
                    **({"line": c.line, "side": "RIGHT"} if c.line else {"position": c.position}),
                    "body": c.body,
                }
            )

        # Post the review
        kwargs = {}
        if submission.commit_sha:
            if pr.head.sha != submission.commit_sha or pr.state != "open" or pr.draft:
                raise ValueError("PR head or reviewable state changed")
            kwargs["commit"] = self._get_repo(repo_full_name).get_commit(submission.commit_sha)
        pr.create_review(
            **kwargs,
            body=submission.body,
            event=submission.event,
            comments=comments if comments else [],
        )

        logger.info(
            f"✅ Posted review on {repo_full_name} PR #{pr_number} "
            f"({len(comments)} inline comments, event={submission.event})"
        )

    def post_issue_comment(
        self,
        repo_full_name: str,
        pr_number: int,
        body: str,
    ) -> None:
        """
        Post a standalone comment on a PR (not tied to a review).

        Useful for posting summary reports that don't need to be
        part of a formal review.
        """
        pr = self._get_pr(repo_full_name, pr_number)
        pr.create_issue_comment(body)

        logger.info(f"💬 Posted issue comment on {repo_full_name} PR #{pr_number}")

    # ── Cleanup ─────────────────────────────────────────────────

    def close(self) -> None:
        """Close the underlying GitHub connection."""
        self._gh.close()
        logger.debug("GitHubReviewClient closed")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
