"""Offline tests for generated cases, import traversal and the signed result path."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from fastapi import FastAPI
from fastapi.testclient import TestClient

from isolated_worker.cloud_suite import alerts
from isolated_worker.generated import generate, links
from src import execution_bridge as bridge
from src.storage import Store


def fixture():
    return {
        "src/catalog/__init__.py": "from .public import purchase",
        "src/catalog/public.py": "from .price import price as p\ndef purchase(n): return p(n)",
        "src/catalog/price.py": "def price(n): return 10 / n",
        "tests/test_public.py": "from catalog import purchase\ndef test_cost(): purchase(5)",
        "tests/test_other.py": "from elsewhere import price",
    }


def test_transitive_imports_and_cycles():
    files = fixture()
    files["src/catalog/price.py"] += "\nfrom .public import purchase"
    routes = links(files, "src/catalog/price.py")
    assert routes["tests/test_public.py"] == [
        "src/catalog/price.py",
        "src/catalog/public.py",
        "src/catalog/__init__.py",
        "tests/test_public.py",
    ]
    assert "tests/test_other.py" not in routes
    assert "tests/test_public.py" not in links(files, "src/catalog/price.py", limit=2)


def test_generated_cases_only_use_literals_and_changed_functions(tmp_path):
    files = fixture()
    files["tests/test_public.py"] = f"""from catalog.price import price as p
def test_price():
    assert p(5)==2
    assert p(open({str(tmp_path / "unexpected")!r},'w'))==1
"""
    code, examples = generate(files, "src/catalog/price.py", {1}, ["tests/test_public.py"])
    assert [x["rule"] for x in examples.values()] == ["zero"]
    assert "unexpected" not in code
    assert not (tmp_path / "unexpected").exists()
    assert generate(files, "src/catalog/price.py", {4}, ["tests/test_public.py"]) == ("", {})


def test_derived_examples_are_bounded_and_reproducible():
    files = {
        "pkg.py": 'def rank(table, key):\n    """Order an iterable."""\n    return sorted(table)',
        "test_pkg.py": "from pkg import rank\n"
        + "\n".join(f"assert rank([{{'x': {i}}}, {{'x': 20}}], key='x')" for i in range(50)),
    }
    first = generate(files, "pkg.py", {3}, ["test_pkg.py"])
    assert first == generate(files, "pkg.py", {3}, ["test_pkg.py"])
    assert {v["rule"] for v in first[1].values()} == {"field", "empty", "iterator", "singleton"}
    assert len(first[1]) == 24


def test_alerts_check_ids_and_deduplicate_anchors():
    case = {
        "original": {"regressions": {}},
        "linked": {"regressions": {}},
        "generated": {"regressions": {"test.py::a": 4, "test.py::b": 4}},
        "probes": {"a": {"rule": "field"}, "b": {"rule": "field"}},
    }
    assert list(alerts(case)) == [{"line": 4, "kind": "field"}]
    case["probes"].clear()
    with pytest.raises(ValueError):
        list(alerts(case))


def report():
    return bridge.Receipt(
        pr=15,
        run=77,
        head="b" * 40,
        base="a" * 40,
        tested=1,
        generated=2,
        paired=3,
        findings=[bridge.Anchor(file="pkg.py", line=2, kind="field")],
    )


@pytest.fixture
def signed(tmp_path, monkeypatch):
    app = FastAPI()
    app.state.db = Store(str(tmp_path / "jobs.db"))
    bridge.attach(app)
    key = generate_private_key(public_exponent=65537, key_size=2048)
    keys = MagicMock()
    keys.get_signing_key_from_jwt.return_value.key = key.public_key()
    monkeypatch.setattr(bridge, "keys", lambda: keys)

    def sign(body, **kwargs):
        claims = dict(
            iss=bridge.ISSUER,
            sub="repo:" + bridge.REPO,
            aud=bridge.audience(body),
            iat=int(time.time()),
            exp=int(time.time()) + 60,
            repository=bridge.REPO,
            repository_id=bridge.REPOSITORY_ID,
            repository_visibility="public",
            ref="refs/heads/main",
            workflow_ref=bridge.REPO + "/.github/workflows/execution.yml@refs/heads/main",
            runner_environment="github-hosted",
            run_id="77",
            event_name="workflow_run",
        )
        return {
            "Authorization": "Bearer " + jwt.encode(dict(claims, **kwargs), key, algorithm="RS256")
        }

    return TestClient(app), sign


def test_signed_report_is_bound_to_exact_bytes_and_job(signed):
    client, sign = signed
    body = report().model_dump_json().encode()
    assert client.post(bridge.ENDPOINT, content=body).status_code == 401
    assert client.post(bridge.ENDPOINT, headers=sign(body), content=body).status_code == 200
    assert client.post(bridge.ENDPOINT, headers=sign(body), content=body + b" ").status_code == 403
    for bad in (
        dict(repository_id="123"),
        dict(ref="refs/pull/1/merge"),
        dict(run_id="45"),
        dict(workflow_ref="other"),
        dict(event_name="push"),
        dict(exp=1),
    ):
        assert (
            client.post(bridge.ENDPOINT, headers=sign(body, **bad), content=body).status_code == 403
        )
    assert client.get(bridge.ENDPOINT + "/health").json()["last_self_test"] == {}


def test_smoke_test_is_separate_from_pull_requests(signed):
    client, sign = signed
    smoke = report().model_copy(update=dict(pr=0, findings=[]))
    body = smoke.model_dump_json().encode()
    assert (
        client.post(
            bridge.ENDPOINT, headers=sign(body, event_name="push", sha=smoke.head), content=body
        ).status_code
        == 200
    )
    assert client.get(bridge.ENDPOINT + "/health").json()["last_self_test"]["head"] == smoke.head


def state():
    return dict(
        repo=bridge.REPO.lower(),
        pr_number=15,
        expected_head="b" * 40,
        pr_metadata=dict(head_sha="b" * 40, base_sha="a" * 40),
        diff_chunks=[
            dict(
                file_path="pkg.py",
                hunks=[
                    dict(
                        lines=[
                            dict(
                                line_type="add",
                                new_line_number=2,
                                diff_position=3,
                                content="    return 1",
                            )
                        ]
                    )
                ],
            )
        ],
    )


def test_merge_requires_matching_commit_and_added_line(monkeypatch):
    monkeypatch.setenv("MIN_CONFIDENCE", "0.8")
    s = state()
    (finding,) = bridge.incorporate(s, report())["findings"]
    assert finding["position"] == 3
    assert bridge.incorporate(dict(s, findings=[finding]), report())["findings"] == [finding]
    for bad in (dict(head="d" * 40), dict(pr=16), dict(base="e" * 40)):
        assert bridge.incorporate(s, report().model_copy(update=bad)) == {}
    s["diff_chunks"][0]["hunks"][0]["lines"][0]["line_type"] = "remove"
    assert not bridge.incorporate(s, report())["findings"]


async def test_cache_lookup_and_dry_run_bypass(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc")
    db = MagicMock()
    db.cached.return_value = {report().key(): report().model_dump()}
    monkeypatch.setattr(bridge, "store", lambda: db)
    assert await bridge.collect(dict(state(), dry_run=True)) == {}
    assert await bridge.collect(dict(state(), public=True)) == {}
    db.cached.assert_not_called()
    result = await bridge.collect(state())
    assert result["execution"]["run"] == 77
