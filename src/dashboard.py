"""Owner-only GitHub dashboard. Session cookies never contain GitHub credentials."""

import base64
import hashlib
import os
import re
import secrets
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


class Rules(BaseModel):
    min_severity: Literal["low", "medium", "high"] = "low"
    guidance: str = Field(default="", max_length=600)
    include_suggestions: bool = False


class Feedback(BaseModel):
    vote: Literal["accepted", "dismissed", "confirmed", "false_positive", "unrated"]


def attach(app):
    assets = Path(__file__).parent / "ui"
    origin = os.getenv("DASHBOARD_URL", "").rstrip("/")
    secret = os.getenv("DASHBOARD_SECRET", "")
    client = os.getenv("GITHUB_CLIENT_ID", "")
    client_secret = os.getenv("GITHUB_CLIENT_SECRET", "")
    owner = os.getenv("DASHBOARD_OWNER_ID", "")
    slug = os.getenv("GITHUB_APP_SLUG", "")
    callback = origin + "/auth/callback"
    enabled = bool(
        origin.startswith("https://") and len(secret) >= 32 and client and client_secret and owner
    )
    app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    def authorize(request, write=False):
        if not enabled:
            raise HTTPException(503, "GitHub sign-in is not configured")
        try:
            user = jwt.decode(
                request.cookies.get("agcra", ""),
                secret,
                algorithms=["HS256"],
                audience="dashboard",
                options={"require": ["exp", "sub"]},
            )
        except jwt.PyJWTError:
            raise HTTPException(401, "Sign in with GitHub") from None
        if user["sub"] != owner or (write and request.headers.get("origin") != origin):
            raise HTTPException(403, "Access denied")
        return app.state.settings.repositories

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(assets / "index.html")

    @app.get("/auth/login", include_in_schema=False)
    def login():
        if not enabled:
            raise HTTPException(503, "Configure dashboard credentials")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(50)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        response = RedirectResponse(
            "https://github.com/login/oauth/authorize?"
            + urlencode(
                {
                    "client_id": client,
                    "redirect_uri": callback,
                    "state": state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
        )
        response.set_cookie(
            "flow", state + "." + verifier, secure=True, httponly=True, samesite="lax", max_age=600
        )
        return response

    @app.get("/auth/callback", include_in_schema=False)
    async def callback_handler(request: Request, code: str = "", state: str = ""):
        nonce, _, verifier = request.cookies.get("flow", "").partition(".")
        if (
            not enabled
            or not code
            or not verifier
            or not nonce
            or not secrets.compare_digest(state.encode(), nonce.encode())
        ):
            raise HTTPException(403, "Sign-in expired")
        async with httpx.AsyncClient(timeout=15) as http:
            token = await http.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": client,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": callback,
                    "code_verifier": verifier,
                },
            )
            access = token.json().get("access_token")
            if not access:
                raise HTTPException(403, "Authorization failed")
            user = await http.get(
                "https://api.github.com/user", headers={"Authorization": "Bearer " + access}
            )
            if user.status_code != 200 or str(user.json().get("id")) != owner:
                raise HTTPException(403, "Owner access required")
        response = RedirectResponse("/")
        response.delete_cookie("flow")
        session = jwt.encode(
            {"aud": "dashboard", "sub": owner, "exp": int(time.time()) + 28800},
            secret,
            algorithm="HS256",
        )
        response.set_cookie(
            "agcra", session, secure=True, httponly=True, samesite="lax", max_age=28800
        )
        return response

    @app.post("/auth/logout", include_in_schema=False)
    def logout(request: Request):
        authorize(request, True)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("agcra")
        return response

    @app.get("/api/reviews")
    def reviews(request: Request):
        repos = authorize(request)
        db = app.state.db
        rows = db.history(repos)
        for row in rows:
            rates = (os.getenv("USD_PER_M_INPUT"), os.getenv("USD_PER_M_OUTPUT"))
            if all(rates) and row.get("models") == [app.state.settings.review_model]:
                row["estimated_usd"] = (
                    row["tokens_in"] * float(rates[0]) + row["tokens_out"] * float(rates[1])
                ) / 1e6
        return {
            "rows": rows,
            "rules": {repo: db.rules(repo) for repo in repos},
            "model": app.state.settings.review_model,
            "install": f"https://github.com/apps/{slug}/installations/new"
            if re.fullmatch("[a-z0-9-]+", slug)
            else None,
        }

    @app.put("/api/rules/{account}/{name}")
    def rules(request: Request, account: str, name: str, value: Rules):
        repo = f"{account}/{name}".lower()
        if repo not in authorize(request, True):
            raise HTTPException(404)
        return app.state.db.rules(repo, value.model_dump())

    @app.put("/api/reviews/{job}/{idx}")
    def feedback(request: Request, job: str, idx: int, value: Feedback):
        if not app.state.db.rate(authorize(request, True), job, idx, value.vote):
            raise HTTPException(404)
        return value
