"""
Central configuration module for AGCRA.

Loads environment variables from .env file, validates required keys,
and provides typed access to all settings.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

# pyrefly: ignore [missing-import]
from dotenv import load_dotenv

# Load .env file from project root
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env.app")
load_dotenv(_PROJECT_ROOT / ".env")

logger = logging.getLogger(__name__)


class ConfigError(ValueError):
    """Raised when a required configuration value is missing."""


@dataclass(frozen=True)
class Settings:
    """Typed application settings loaded from environment variables."""

    # ── GitHub ──────────────────────────────────────────────────
    github_token: str = ""
    github_webhook_secret: str = ""
    target_repo: str = ""
    app_id: str = ""
    app_key: str = ""

    @property
    def repositories(self) -> tuple[str, ...]:
        return tuple(r.strip().lower() for r in self.target_repo.split(",") if r.strip())

    # ── Anthropic / Claude ──────────────────────────────────────
    anthropic_api_key: str = ""
    review_model: str = "openai/gpt-oss-120b"

    # ── Google Gemini ────────────────────────────────────────────
    gemini_api_key: str = ""

    # ── Groq ─────────────────────────────────────────────────────
    groq_api_key: str = ""
    groq_fallback_model: str = ""
    llm_provider: str = "groq"  # "anthropic", "gemini", or "groq"

    # ── Server ──────────────────────────────────────────────────
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"

    # ── Storage Paths ───────────────────────────────────────────
    chroma_db_path: str = field(default_factory=lambda: str(_PROJECT_ROOT / "data" / "chroma_db"))
    feedback_db_path: str = field(
        default_factory=lambda: str(_PROJECT_ROOT / "data" / "feedback.db")
    )

    # ── Review Behavior ─────────────────────────────────────────
    review_event: str = "COMMENT"  # COMMENT or REQUEST_CHANGES
    max_findings_per_pr: int = 20
    min_severity: str = "low"  # low, medium, high

    def validate(self, *, webhook: bool = False, public: bool = False) -> None:
        """Validate that all required settings are present. Raises ConfigError on failure."""
        missing: list[str] = []

        if webhook and bool(self.app_id) != bool(self.app_key):
            raise ConfigError("Set both GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY for App mode")
        if (
            (webhook or not public)
            and not self.github_token.strip()
            and not (self.app_id and self.app_key)
        ):
            missing.append("GITHUB_TOKEN")
        if webhook and not self.github_webhook_secret.strip():
            missing.append("GITHUB_WEBHOOK_SECRET")
        if webhook and not self.repositories:
            missing.append("TARGET_REPO")

        if self.llm_provider not in ("groq", "anthropic", "gemini"):
            raise ConfigError("LLM_PROVIDER must be groq, anthropic or gemini")
        if not getattr(self, f"{self.llm_provider}_api_key").strip():
            missing.append(f"{self.llm_provider.upper()}_API_KEY")
        if not self.review_model:
            raise ConfigError("Set REVIEW_MODEL to an available model for this provider.")

        if missing:
            raise ConfigError(
                f"Missing required environment variables: {', '.join(missing)}. "
                f"Copy .env.example to .env and fill in the values."
            )

        # Validate enum-like fields
        if self.review_event not in ("COMMENT", "REQUEST_CHANGES", "APPROVE"):
            raise ConfigError(
                f"REVIEW_EVENT must be COMMENT, REQUEST_CHANGES, or APPROVE. "
                f"Got: {self.review_event}"
            )

        if self.min_severity not in ("low", "medium", "high"):
            raise ConfigError(
                f"MIN_SEVERITY must be low, medium, or high. Got: {self.min_severity}"
            )


def load_settings(*, webhook: bool = False, public: bool = False) -> Settings:
    """Load settings from environment variables and validate."""
    provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
    default_model = "openai/gpt-oss-120b" if provider == "groq" else ""
    settings = Settings(
        github_token=os.getenv("GITHUB_TOKEN", ""),
        github_webhook_secret=os.getenv("GITHUB_WEBHOOK_SECRET", ""),
        target_repo=os.getenv("TARGET_REPO", ""),
        app_id=os.getenv("GITHUB_APP_ID", ""),
        app_key=os.getenv("GITHUB_APP_PRIVATE_KEY", "").replace("\\n", "\n"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        review_model=os.getenv("REVIEW_MODEL", default_model).strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        groq_fallback_model=os.getenv("GROQ_FALLBACK_MODEL", "").strip(),
        llm_provider=provider,
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        chroma_db_path=os.getenv("CHROMA_DB_PATH", str(_PROJECT_ROOT / "data" / "chroma_db")),
        feedback_db_path=os.getenv("FEEDBACK_DB_PATH", str(_PROJECT_ROOT / "data" / "feedback.db")),
        review_event=os.getenv("REVIEW_EVENT", "COMMENT"),
        max_findings_per_pr=int(os.getenv("MAX_FINDINGS_PER_PR", "20")),
        min_severity=os.getenv("MIN_SEVERITY", "low"),
    )

    settings.validate(webhook=webhook, public=public)
    return settings


def setup_logging(level: str = "INFO") -> None:
    """Configure logging for the application."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s │ %(levelname)-8s │ %(name)s │ %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
