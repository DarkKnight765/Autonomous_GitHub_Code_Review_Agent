"""One-time GitHub App manifest exchange. Runs only on loopback. Never logs keys."""

import argparse
import html
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

DEST = Path(__file__).resolve().parents[1] / ".env.app"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--owner-id", required=True, type=int)
    args = parser.parse_args()
    origin = args.origin.rstrip("/")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+", origin) or DEST.exists():
        parser.error("Supply an HTTPS service origin and preserve any previous .env.app separately")
    state = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = urlsplit(self.path)
            if self.headers.get("Host") != host:
                return self.send_error(403)
            if path.path == "/":
                manifest = {
                    "name": args.name,
                    "url": origin,
                    "public": False,
                    "redirect_url": "http://" + host + "/callback",
                    "callback_urls": [origin + "/auth/callback"],
                    "hook_attributes": {"url": origin + "/webhook", "active": True},
                    "default_permissions": {"contents": "read", "pull_requests": "write"},
                    "default_events": ["pull_request"],
                }
                page = f"""<h1>Register {html.escape(args.name)}</h1>
                <p>Private GitHub App. Read contents, review pull requests, and receive PR events.</p>
                <form method="post" action="https://github.com/settings/apps/new?state={state}">
                <input type="hidden" name="manifest" value="{html.escape(json.dumps(manifest))}">
                <button>Continue on GitHub</button></form>"""
            elif path.path == "/callback":
                query = parse_qs(path.query)
                code = query.get("code", [""])[0]
                if not secrets.compare_digest(
                    query.get("state", [""])[0], state
                ) or not re.fullmatch("[a-zA-Z0-9_-]+", code):
                    return self.send_error(403)
                r = httpx.post(
                    "https://api.github.com/app-manifests/" + code + "/conversions", timeout=30
                )
                if r.status_code != 201:
                    return self.send_error(502)
                app = r.json()
                if app["owner"]["id"] != args.owner_id:
                    return self.send_error(403)
                env = {
                    "GITHUB_APP_ID": app["id"],
                    "GITHUB_CLIENT_ID": app["client_id"],
                    "GITHUB_CLIENT_SECRET": app["client_secret"],
                    "GITHUB_APP_PRIVATE_KEY": app["pem"].strip().replace("\n", "\\n"),
                    "GITHUB_WEBHOOK_SECRET": app["webhook_secret"],
                    "DASHBOARD_OWNER_ID": args.owner_id,
                    "DASHBOARD_URL": origin,
                    "GITHUB_APP_SLUG": app["slug"],
                    "DASHBOARD_SECRET": secrets.token_urlsafe(48),
                }
                with DEST.open("x", encoding="utf-8") as f:
                    for k, v in env.items():
                        f.write(f"{k}={v}\n")
                page = f'<h1>App registered</h1><p>Keep .env.app private.</p><a href="{html.escape(app["html_url"])}/installations/new">Select repositories</a>'
                self.server.done = True
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(page.encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        host = f"127.0.0.1:{server.server_port}"
        print("Open http://" + host, flush=True)
        server.timeout = 600
        server.done = False
        while not server.done:
            server.handle_request()


if __name__ == "__main__":
    main()
