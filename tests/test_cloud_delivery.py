"""Exercise PR discovery and the delivery boundary without contacting GitHub or Render."""

import json

import httpx

from scripts import cloud_worker as worker
from src.execution_bridge import ENDPOINT, REPO, SERVICE, Receipt, audience


def offline_client(monkeypatch, respond):
    make = httpx.Client
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(worker.httpx, "Client", lambda **opts: make(transport=transport, **opts))


def test_worker_tracks_current_open_pr_and_uses_its_merge_base(monkeypatch, tmp_path):
    base, head, parent = "a" * 40, "b" * 40, "c" * 40
    event = {"workflow_run": {"event": "pull_request", "head_sha": head}}
    pr = {
        "state": "open",
        "head": {"sha": head},
        "base": {"ref": "main", "repo": {"full_name": REPO}, "sha": base},
        "number": 7,
    }

    def answer(request):
        assert request.url.host == "api.github.com"
        if request.url.path == f"/repos/{REPO}/commits/{head}/pulls":
            return httpx.Response(200, json=[dict(pr, draft=True), dict(pr, state="closed"), pr])
        assert request.url.path == f"/repos/{REPO}/compare/{base}...{head}"
        return httpx.Response(200, json={"merge_base_commit": {"sha": parent}})

    offline_client(monkeypatch, answer)
    monkeypatch.setenv("GH_TOKEN", "test")
    seen = []
    monkeypatch.setattr(worker, "fetch", lambda *args: seen.append(args))
    monkeypatch.setattr(worker, "git", lambda *args: "pkg/cart.py\ntests/test_cart.py\n")
    monkeypatch.setattr(worker, "analyze", lambda *args, **kw: seen.append((args, kw)))
    monkeypatch.setattr(worker, "summary", lambda receipt, path, report: None)
    receipt = worker.review_pr(tmp_path, event, 125)
    assert receipt.key() == f"7/{base}/{head}"
    assert seen == [
        (tmp_path, REPO, [parent, head]),
        ((tmp_path, {"path": "pkg/cart.py", "sha": head, "tests": []}, "pkg"), {"base": parent}),
    ]
    pr["head"] = {"sha": "d" * 40}
    assert worker.public_pr(event) is None


def test_delivery_binds_identity_to_exact_report_bytes(monkeypatch):
    url = "https://identity.example.test/token"
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", url)
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "job-placeholder")
    receipt = Receipt(
        pr=8, base="a" * 40, head="b" * 40, run=125, tested=1, paired=15, generated=4, findings=[]
    )
    signed = []

    def answer(request):
        if request.method == "GET":
            assert str(request.url).startswith(url + "?")
            signed.append(request.url.params["audience"])
            return httpx.Response(200, json={"value": "signed-placeholder"})
        assert str(request.url) == SERVICE + ENDPOINT
        assert request.headers["Authorization"] == "Bearer signed-placeholder"
        assert signed == [audience(request.content)]
        assert json.loads(request.content) == receipt.model_dump()
        return httpx.Response(200, json={"run": 125, "accepted": True})

    offline_client(monkeypatch, answer)
    worker.publish(receipt)
