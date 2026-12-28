"""Single-worker Render mode and optional Redis/ARQ worker share the same SQL inbox."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from contextlib import suppress

from opentelemetry import trace

from src.config import load_settings
from src.github_client.client import app_credential, installation_token
from src.review.specialists import usage
from src.storage import store

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("agcra.jobs")


class Superseded(Exception):
    """The review no longer applies to the open PR."""


def telemetry():
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)


async def pulse(db, job, task):
    while True:
        await asyncio.sleep(50)
        try:
            if not await asyncio.to_thread(db.renew, job):
                task.cancel()
                return
        except Exception:
            logger.warning("Lease renewal unavailable")


def report(state, meter, elapsed):
    requests = meter["requests"]
    metadata = state.get("pr_metadata") or {}
    return {
        "base": metadata.get("base_sha"),
        "title": (metadata.get("title") or "")[:256],
        "score": state.get("quality_score"),
        "profile": state.get("profile", "single"),
        "duration": round(elapsed, 2),
        "findings": [
            {
                k: f[k]
                for k in ("file", "line", "severity", "category", "title", "reviewer", "confidence")
                if k in f
            }
            for f in state.get("findings", [])
        ],
        "index": state.get("index_stats", {}),
        "execution": state.get("execution", {}),
        "tokens_in": sum(x["input"] for x in requests),
        "tokens_out": sum(x["output"] for x in requests),
        "models": sorted({x["model"] for x in requests}),
        "calls": len(requests),
        "cached": meter["hits"],
    }


def failure_kind(errors):
    """Surface the failing phase and exception class without storing input or API bodies."""
    if not errors:
        return "PublicationIncomplete"
    first = errors[0]
    stage = next(
        (
            phase
            for prefix, phase in (
                ("Could not fetch", "Source"),
                ("Validation failed", "Validation"),
                ("Summary generation", "Summary"),
                ("Failed to post", "Publication"),
            )
            if first.startswith(prefix)
        ),
        "Analysis",
    )
    code = re.search(r"(?:\(|: )([A-Za-z]{1,40}(?:Error|Exception))\)?$", first)
    return stage + " / " + (code.group(1) if code else "Incomplete")


async def execute(db, job, settings):
    from src.review.graph import review_graph

    started = time.monotonic()
    beat = asyncio.create_task(pulse(db, job, asyncio.current_task()))
    result = {}
    meter = {"saved": {}, "fresh": {}, "hits": 0, "requests": []}
    token_context = installation_token.set(None)
    tracker = usage.set(meter)
    error = None
    status = "failed"
    with tracer.start_as_current_span(
        "review", record_exception=False, set_status_on_exception=False
    ) as span:
        span.set_attribute("agcra.attempt", job["attempts"])
        try:
            if job["repo"] not in settings.repositories:
                raise Superseded()
            if job["installation"]:
                token = await asyncio.to_thread(
                    app_credential, settings, job["installation"], job["repo"]
                )
                installation_token.set(token)
            elif not settings.github_token:
                raise Superseded()
            meter["saved"] = await asyncio.to_thread(db.cached, job["repo"], "responses")
            state = {
                "repo": job["repo"],
                "pr_number": job["pr"],
                "expected_head": job["head"],
                "profile": os.getenv("REVIEW_PROFILE", "specialists"),
            }
            result = await asyncio.wait_for(review_graph.ainvoke(state), timeout=900)
            if result.get("errors") or not result.get("review_posted"):
                error = failure_kind(result.get("errors"))
                raise RuntimeError("Incomplete review")
            status = "done"
        except Superseded:
            status = "superseded"
        except Exception as exc:
            error = error or type(exc).__name__
            status = "queued" if job["attempts"] < 3 else "failed"
            logger.warning("Job %s: %s (%s)", job["id"], status, error)
        finally:
            installation_token.reset(token_context)
            usage.reset(tracker)
            beat.cancel()
            with suppress(asyncio.CancelledError):
                await beat
        stats = report(result, meter, time.monotonic() - started)
        span.set_attribute("agcra.status", status)
        span.set_attribute("agcra.tokens", stats["tokens_in"] + stats["tokens_out"])
        await asyncio.to_thread(db.finish, job, status, stats, error)
        valid = meter.get("validated", set())
        reusable = {k: v for k, v in meter["fresh"].items() if status == "done" or v in valid}
        if reusable:
            await asyncio.to_thread(db.save_cache, job["repo"], "responses", reusable)
    return status


async def drain(db, settings, app=None):
    while job := await asyncio.to_thread(db.claim):
        status = await execute(db, job, settings)
        if app and status == "done":
            app.state.review_count += 1
        elif app and status == "failed":
            app.state.failed_count += 1


async def service(app):
    while True:
        try:
            app.state.wake.clear()
            await drain(app.state.db, app.state.settings, app)
            delay = await asyncio.to_thread(app.state.db.wake_delay)
            await asyncio.wait_for(app.state.wake.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
        except Exception as exc:
            logger.error("Worker unavailable: %s", type(exc).__name__)
            await asyncio.sleep(15)


async def consume(ctx):
    await drain(store(), load_settings(webhook=True))


async def startup(ctx):
    telemetry()


if os.getenv("REDIS_URL"):
    from arq import cron
    from arq.connections import RedisSettings

    class WorkerSettings:
        redis_settings = RedisSettings.from_dsn(os.environ["REDIS_URL"])
        on_startup = startup
        functions = [consume]
        max_jobs = 1
        job_timeout = 1800
        keep_result = 0
        cron_jobs = [cron(consume, second={0, 30}, run_at_startup=True)]
