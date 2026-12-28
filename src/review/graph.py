"""
LangGraph review pipeline definition.

Wires all node functions into a StateGraph and compiles it
into an executable review pipeline.
"""

from __future__ import annotations

import logging
import os
from functools import partial

from langgraph.graph import END, START, StateGraph

from src.execution_bridge import collect
from src.review.nodes import (
    aggregate_findings,
    fetch_diff,
    fetch_file_context,
    generate_summary,
    load_feedback,
    post_results,
    query_rag,
    review_chunks,
)
from src.review.regressions import review_regressions
from src.review.specialists import FOCUS, analyze, signatures, verify
from src.review.state import ReviewState

logger = logging.getLogger(__name__)


def build_review_graph() -> StateGraph:
    """
    Build the review pipeline as a LangGraph StateGraph.

    Pipeline flow:
        START → fetch_diff → fetch_file_context → query_rag → load_feedback
              → specialist branches + verification or single pass
              → aggregate_findings → generate_summary
              → post_results → END

    Returns:
        A compiled StateGraph ready to invoke.
    """
    builder = StateGraph(ReviewState)

    # ── Add Nodes ───────────────────────────────────────────────
    builder.add_node("fetch_diff", fetch_diff)
    builder.add_node("fetch_file_context", fetch_file_context)
    builder.add_node("query_rag", query_rag)
    builder.add_node("load_feedback", load_feedback)
    builder.add_node("review_chunks", review_chunks)
    builder.add_node("aggregate_findings", aggregate_findings)
    builder.add_node("generate_summary", generate_summary)
    builder.add_node("post_results", post_results)

    # ── Define Flow ─────────────────────────────────────────────
    builder.add_edge(START, "fetch_diff")
    builder.add_edge("fetch_diff", "fetch_file_context")
    builder.add_edge("fetch_file_context", "query_rag")
    builder.add_edge("query_rag", "load_feedback")
    for focus in FOCUS:
        builder.add_node(focus, partial(analyze, focus=focus))
    builder.add_node("verify", verify)
    builder.add_node("regressions", review_regressions)
    builder.add_node("execution_worker", collect)
    builder.add_node("contracts", lambda s: {"findings": signatures(s)})

    def route(state):
        mode = state.get("profile") or os.getenv("REVIEW_PROFILE", "single")
        if mode == "specialists":
            return list(FOCUS)
        if mode == "contracts":
            return "contracts"
        return "review_chunks"

    builder.add_conditional_edges("load_feedback", route, [*FOCUS, "contracts", "review_chunks"])
    builder.add_edge(list(FOCUS), "verify")
    builder.add_edge("verify", "regressions")
    builder.add_edge("regressions", "execution_worker")
    builder.add_edge("execution_worker", "aggregate_findings")
    builder.add_edge("contracts", "aggregate_findings")
    builder.add_edge("review_chunks", "aggregate_findings")
    builder.add_edge("aggregate_findings", "generate_summary")
    builder.add_conditional_edges(
        "generate_summary",
        lambda state: (
            END
            if state.get("dry_run") or state.get("public") or state.get("errors")
            else "post_results"
        ),
        [END, "post_results"],
    )
    builder.add_edge("post_results", END)

    logger.info("📐 Review graph ready")
    return builder


# ── Compile the default graph ───────────────────────────────────

review_graph = build_review_graph().compile()

logger.info("✅ Review pipeline compiled and ready")
