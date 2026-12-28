"""Run the AGCRA webhook server locally."""

import argparse
from urllib.parse import quote

import httpx
import uvicorn

from src.config import Settings, load_settings


def check_integrations(settings: Settings) -> bool:
    """Use read-only metadata requests. No generation, reviews or publishing."""
    repo = quote(settings.target_repo, safe="/")
    checks = [
        (
            "GitHub pull requests",
            f"https://api.github.com/repos/{repo}/pulls?per_page=1",
            settings.github_token,
        ),
    ]
    checks.append(
        ("Groq model list", "https://api.groq.com/openai/v1/models", settings.groq_api_key)
    )
    ok = True
    for name, url, token in checks:
        try:
            response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=10)
            passed = response.is_success
            if passed and name == "Groq model list":
                models = {item["id"] for item in response.json()["data"]}
                passed = settings.review_model in models
                if not passed and settings.groq_fallback_model in models:
                    print(f"Using Groq fallback model {settings.groq_fallback_model}")
                    passed = True
            status = "OK" if passed else f"unavailable (HTTP {response.status_code})"
            print(f"{name}: {status}")
            ok = ok and passed
        except (httpx.HTTPError, KeyError, ValueError):
            print(f"{name}: unable to check")
            ok = False
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check service access and exit")
    args = parser.parse_args()
    settings = load_settings(webhook=True)
    if args.check:
        raise SystemExit(0 if check_integrations(settings) else 1)
    uvicorn.run("src.webhook.app:app", host="127.0.0.1", port=settings.port)


if __name__ == "__main__":
    main()
