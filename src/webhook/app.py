"""
FastAPI webhook application.

Receives GitHub pull_request webhook events, validates the payload,
and dispatches reviews to the LangGraph pipeline.
"""

from __future__ import annotations

import json
import logging
import os

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from src.config import Settings, load_settings, setup_logging
from src.webhook.models import PullRequestEvent, WebhookResponse
from src.webhook.security import verify_webhook_signature

logger = logging.getLogger(__name__)

# ── App Factory ─────────────────────────────────────────────────


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""

    app = FastAPI(
        title="AGCRA — Autonomous GitHub Code Review Agent",
        description="Receives GitHub webhook events and triggers AI-powered code reviews",
        version="0.1.0",
    )

    # Store settings on app state for access in routes
    try:
        if settings is None:
            settings = load_settings(webhook=True)
        else:
            settings.validate(webhook=True)
    except ValueError as exc:
        logger.error("Webhook configuration unavailable: %s", exc)
        settings = None

    app.state.settings = settings
    app.state.review_count = 0
    app.state.failed_count = 0

    # ── Routes ──────────────────────────────────────────────────

    @app.get("/health")
    async def health_check():
        """Report local configuration and completed reviews, without calling providers."""
        if app.state.settings is None:
            return JSONResponse(status_code=503, content={"status": "misconfigured"})
        return {
            "status": "healthy",
            "service": "AGCRA",
            "version": "0.1.0",
            "revision": os.getenv("RENDER_GIT_COMMIT", "local")[:12],
            "reviews_processed": app.state.review_count,
            "reviews_failed": app.state.failed_count,
        }

    @app.post("/webhook", response_model=WebhookResponse)
    async def handle_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
    ):
        """
        Handle incoming GitHub webhook events.

        Validates the HMAC signature, parses the pull_request event,
        and dispatches a review if the event is reviewable.
        """
        settings: Settings | None = app.state.settings

        # 1. Verify webhook signature
        if settings is None:
            raise HTTPException(status_code=503, detail="Webhook is not configured")
        webhook_secret = settings.github_webhook_secret
        body = await verify_webhook_signature(request, webhook_secret)

        # 2. Check event type
        event_type = request.headers.get("X-GitHub-Event", "")
        if event_type != "pull_request":
            logger.info(f"Ignoring non-PR event: {event_type}")
            return WebhookResponse(message=f"Ignoring event type: {event_type}")

        # 3. Parse payload
        try:
            payload = json.loads(body)
            event = PullRequestEvent(**payload)
        except Exception as e:
            logger.error(f"Failed to parse webhook payload: {e}")
            return JSONResponse(
                status_code=400,
                content={"ok": False, "message": f"Invalid payload: {e}"},
            )

        if event.repo_full_name.casefold() != settings.target_repo.casefold():
            raise HTTPException(status_code=403, detail="Unexpected repository")

        # 4. Check if this PR event should trigger a review
        if not event.is_reviewable:
            logger.info(
                f"Skipping PR #{event.pr_number} in {event.repo_full_name} "
                f"(action={event.action}, state={event.pull_request.state}, "
                f"draft={event.pull_request.draft})"
            )
            return WebhookResponse(
                message=f"PR #{event.pr_number} not reviewable (action={event.action})",
                pr_number=event.pr_number,
            )

        # 5. Dispatch review as a background task
        logger.info(
            f"🚀 Triggering review for PR #{event.pr_number} "
            f"in {event.repo_full_name} "
            f"({event.pull_request.additions}+/{event.pull_request.deletions}-)"
        )

        background_tasks.add_task(
            _run_review,
            repo=event.repo_full_name,
            pr_number=event.pr_number,
            app=app,
        )

        return WebhookResponse(
            message=f"Review triggered for PR #{event.pr_number}",
            review_triggered=True,
            pr_number=event.pr_number,
        )

    return app


async def _run_review(repo: str, pr_number: int, app: FastAPI) -> None:
    """Count successful posts separately from failed or incomplete reviews."""
    try:
        from src.review.graph import review_graph

        result = await review_graph.ainvoke({"repo": repo, "pr_number": pr_number})
        if not result.get("review_posted") or result.get("errors"):
            app.state.failed_count += 1
            logger.error("Incomplete review for %s #%s", repo, pr_number)
            return
        app.state.review_count += 1
        logger.info("Review complete for %s #%s", repo, pr_number)
    except Exception:
        app.state.failed_count += 1
        logger.exception("Review failed for %s #%s", repo, pr_number)


# ── Entrypoint ──────────────────────────────────────────────────

# Create the default app instance
app = create_app()

if __name__ == "__main__":
    import uvicorn

    setup_logging("INFO")
    logger.info("Starting AGCRA webhook listener...")
    uvicorn.run(
        "src.webhook.app:app",
        host="127.0.0.1",
        port=app.state.settings.port if app.state.settings else 8000,
        reload=False,
    )
