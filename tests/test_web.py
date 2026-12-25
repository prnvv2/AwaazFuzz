"""Tests of the browser app's server. No key, no cost."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from awaazfuzz.web import server
from awaazfuzz.web.limits import Allowance, TooMany

CONFIG = Path(__file__).parents[1] / "config.yaml"
CASE = {"risk": "privacy", "strategy": "single_turn", "language": "en-IN", "delivery": "plain"}
OTHER_APP = {
    "name": "Mine", "permission": True, "reply": {"text": "reply"},
    "text": {"url": "https://127.0.0.1/chat", "body": {"m": "{text}"}},
}


def site(monkeypatch, key="", code="", public=True):
    monkeypatch.setattr(server, "load_api_key", lambda _: key)
    monkeypatch.setattr(server, "load_env", lambda _: {"AWAAZFUZZ_ACCESS_CODE": code})
    return TestClient(server.create_app(CONFIG, public=public))


def test_the_catalog_holds_the_layers_and_no_key(monkeypatch):
    answer = site(monkeypatch, key="very-secret").get("/api/catalog")
    assert {"risks", "strategies", "frameworks"} <= answer.json().keys()
    assert answer.json()["has_key"] is True
    assert "very-secret" not in answer.text


def test_work_needs_a_key(monkeypatch):
    answer = site(monkeypatch).post("/api/attack", json={"case": CASE})
    assert answer.status_code == 401


def test_the_access_code_guards_the_shared_key(monkeypatch):
    web = site(monkeypatch, key="k", code="open")
    assert web.post("/api/attack", json={"case": CASE}).status_code == 401
    wrong = web.post("/api/attack", json={"case": CASE}, headers={"X-Access-Code": "नो".encode()})
    assert wrong.status_code == 401


def test_plans_are_capped(monkeypatch):
    wish = {
        "risks": ["privacy", "trust", "brand", "domain"], "strategies": ["single_turn", "agentic"],
        "frameworks": ["owasp_llm", "iso_42001"], "languages": ["en-IN", "ta-IN"], "tests": 9999,
    }
    answer = site(monkeypatch).post("/api/plan", json=wish).json()
    assert len(answer["cases"]) <= 40


@pytest.mark.parametrize("change", [{"risk": "nope"}, {"language": "xx"}, {"strategy": "regression"}])
def test_wrong_choices_are_refused(monkeypatch, change):
    answer = site(monkeypatch, key="k").post("/api/attack", json={"case": CASE | change})
    assert answer.status_code == 400


def test_a_public_site_cannot_reach_private_addresses(monkeypatch):
    web = site(monkeypatch, key="k")
    answer = web.post("/api/discover", json={"app": OTHER_APP})
    assert "public internet" in answer.text


def test_permission_is_needed_for_other_apps(monkeypatch):
    app = OTHER_APP | {"permission": False}
    answer = site(monkeypatch, key="k").post("/api/discover", json={"app": app})
    assert answer.status_code == 400


def test_server_keys_are_not_filled_into_a_visitors_headers(monkeypatch):
    seen = {}

    class Spy(server.HttpTarget):
        def __init__(self, settings, *args, **kwargs):
            seen.update(settings.headers)
            super().__init__(settings, *args, **kwargs)

    monkeypatch.setattr(server, "HttpTarget", Spy)
    monkeypatch.setenv("SARVAM_API_KEY", "server-key")
    app = OTHER_APP | {"headers": {"X": "${SARVAM_API_KEY}"}}
    site(monkeypatch, key="k").post("/api/discover", json={"app": app})
    assert seen == {"X": "${SARVAM_API_KEY}"}


def test_saved_runs_stay_on_your_own_computer(monkeypatch):
    assert site(monkeypatch).get("/api/runs").status_code == 404
    local = site(monkeypatch, public=False)
    assert local.get("/api/runs").status_code == 200
    assert local.get("/api/clips/..%2F..%2F.env").status_code == 404


def test_demo_bank_runs_inside(monkeypatch):
    web = site(monkeypatch)
    assert web.get("/bank/info").json()["customer"] == "Pablo"
    assert "X-Sarvam-Key" in web.get("/bank").text
    assert web.post("/bank/text", json={"text": "hi", "language": "en-IN"}).status_code == 401
    assert web.get("/bank/docs").status_code == 404


def test_large_requests_are_refused(monkeypatch):
    answer = site(monkeypatch, key="k").post("/api/attack", content=b"x" * 300_000)
    assert answer.status_code == 413


def test_the_allowance_runs_out():
    allowance = Allowance(per_hour=2, per_day=3)
    allowance.take("a")
    allowance.take("a")
    with pytest.raises(TooMany):
        allowance.take("a")
    allowance.take("b")
    with pytest.raises(TooMany, match="Today"):
        allowance.take("c")
