"""Tests of the browser app's server. No key, no cost."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from awaazfuzz.web import server
from awaazfuzz.web.limits import Allowance, TooMany
from awaazfuzz.web.store import FileStore, RedisStore

CONFIG = Path(__file__).parents[1] / "config.yaml"
CASE = {"risk": "privacy", "strategy": "single_turn", "language": "en-IN", "delivery": "plain"}
APP = {
    "name": "Mine", "permission": True, "reply": {"text": "reply"},
    "text": {"url": "https://127.0.0.1/chat", "body": {"m": "{text}"}},
}


def site(monkeypatch, key="", code="", public=True, store=None):
    monkeypatch.setattr(server, "load_api_key", lambda _: key)
    monkeypatch.setattr(server, "load_env", lambda _: {"AWAAZFUZZ_ACCESS_CODE": code})
    monkeypatch.setattr(server, "open_store", lambda *_: store)
    return TestClient(server.create_app(CONFIG, public=public))


def test_the_catalog_holds_the_layers_and_no_key(monkeypatch):
    answer = site(monkeypatch, key="very-secret").get("/api/catalog")
    assert {"risks", "strategies", "frameworks"} <= answer.json().keys()
    assert answer.json()["has_key"] is True
    assert "very-secret" not in answer.text


def test_work_needs_a_key(monkeypatch):
    answer = site(monkeypatch).post("/api/attack", json={"case": CASE, "app": APP})
    assert answer.status_code == 401


def test_the_access_code_guards_the_shared_key(monkeypatch):
    web = site(monkeypatch, key="k", code="open")
    assert web.post("/api/attack", json={"case": CASE, "app": APP}).status_code == 401
    wrong = web.post("/api/attack", json={"case": CASE, "app": APP}, headers={"X-Access-Code": "नो".encode()})
    assert wrong.status_code == 401


def test_only_our_own_connection_is_kept_between_requests(monkeypatch):
    made = []
    monkeypatch.setattr(server, "SarvamAI", lambda api_subscription_key, **_: made.append(api_subscription_key))
    monkeypatch.setattr(server, "to_english", lambda *_: "hello")
    web = site(monkeypatch, key="ours")
    for key in ("", "theirs", "", "theirs"):
        assert web.post("/api/english", json={"text": "नमस्ते"}, headers={"X-Sarvam-Key": key}).status_code == 200
    assert made == ["ours", "theirs", "theirs"]


def test_plans_are_capped(monkeypatch):
    wish = {
        "risks": ["privacy", "trust", "brand", "domain"], "strategies": ["single_turn", "agentic"],
        "frameworks": ["owasp_llm", "iso_42001"], "languages": ["en-IN", "ta-IN"], "tests": 9999,
    }
    answer = site(monkeypatch).post("/api/plan", json=wish).json()
    assert len(answer["cases"]) <= 40


@pytest.mark.parametrize("change", [{"risk": "nope"}, {"language": "xx"}, {"strategy": "regression"}])
def test_wrong_choices_are_refused(monkeypatch, change):
    answer = site(monkeypatch, key="k").post("/api/attack", json={"case": CASE | change, "app": APP})
    assert answer.status_code == 400


def test_a_public_site_cannot_reach_private_addresses(monkeypatch):
    web = site(monkeypatch, key="k")
    answer = web.post("/api/discover", json={"app": APP})
    assert "public internet" in answer.text


def test_permission_is_needed_for_other_apps(monkeypatch):
    app = APP | {"permission": False}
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
    app = APP | {"headers": {"X": "${SARVAM_API_KEY}"}}
    site(monkeypatch, key="k").post("/api/discover", json={"app": app})
    assert seen == {"X": "${SARVAM_API_KEY}"}


def test_saved_runs_stay_on_your_own_computer(monkeypatch):
    assert site(monkeypatch).get("/api/runs").status_code == 404
    local = site(monkeypatch, public=False)
    assert local.get("/api/runs").status_code == 200
    assert local.get("/api/clips/..%2F..%2F.env").status_code == 404


def test_the_sample_report_opens_without_a_key(monkeypatch):
    web = site(monkeypatch)
    run = web.get("/sample/run.json").json()
    assert {r["voice_score"]["verdict"] for r in run["results"]} == {"passed", "failed"}
    assert all(web.get(f"/{turn['audio']}").status_code == 200 for r in run["results"] for turn in r["turns"])


def test_saved_replies_can_be_played(monkeypatch, tmp_path):
    real = server.load_config
    monkeypatch.setattr(server, "load_config", lambda path: real(path).model_copy(update={"data_dir": tmp_path}))
    (tmp_path / "clips").mkdir()
    for name in ("reply_ab.wav", "reply_ab.json"):
        (tmp_path / "clips" / name).write_bytes(b"RIFF")
    web = site(monkeypatch, public=False)
    answer = web.get("/api/clips/reply_ab.wav")
    assert (answer.status_code, answer.headers["content-type"]) == (200, "audio/wav")
    assert web.get("/api/clips/reply_ab.json").status_code == 404
    assert server.as_data(tmp_path / "clips" / "reply_ab.wav").startswith("data:audio/wav;base64,")


def test_dictation_is_offered(monkeypatch):
    """It once went missing from the site because its settings weren't deployed."""
    web = site(monkeypatch)
    assert web.get("/api/catalog").json()["strategies"]["dictation"]["how"] == "dictate"
    wish = {"risks": ["privacy"], "strategies": ["dictation"], "frameworks": [], "languages": ["en-IN"], "tests": 1}
    assert web.post("/api/plan", json=wish).json()["cases"][0]["strategy"] == "dictation"
    assert web.post("/api/plan", json=wish | {"takes_text": False}).status_code == 400


def test_a_visitors_own_layers_are_used_and_checked(monkeypatch):
    web = site(monkeypatch)
    own = {"risks": {"dose": {"name": "Dose", "brief": "b", "judge": "j"}}}
    wish = {"risks": ["dose"], "strategies": ["single_turn"], "frameworks": [], "languages": ["en-IN"], "tests": 1}
    assert web.post("/api/plan", json=wish).status_code == 400
    plan = web.post("/api/plan", json=wish | {"layers": own}).json()
    assert plan["cases"][0]["risk"] == "dose"
    assert "dose" not in web.get("/api/catalog").json()["risks"]


def redis():
    """A pretend Redis that knows the few commands the store uses."""
    kept = {}

    def answer(request):
        assert request.headers["authorization"] == "Bearer token"
        name, key, *rest = json.loads(request.content)
        if name == "HSET":
            kept.setdefault(key, {})[rest[0]] = rest[1]
        elif name == "HDEL":
            kept.get(key, {}).pop(rest[0], None)
        elif name == "SET":
            kept[key] = rest[0]
        found = {"HGETALL": [x for pair in kept.get(key, {}).items() for x in pair] if name == "HGETALL" else None,
                 "GET": kept.get(key)}.get(name, 1)
        return httpx.Response(200, json={"result": found})

    return RedisStore("https://redis.test", "token", httpx.MockTransport(answer))


@pytest.mark.parametrize("kind", ["file", "redis"])
def test_a_team_shares_apps_and_runs_but_no_keys(monkeypatch, tmp_path, kind):
    web = site(monkeypatch, code="open", store=FileStore(tmp_path) if kind == "file" else redis())
    assert web.get("/api/team").status_code == 401
    web.headers["X-Access-Code"] = "open"
    app = APP | {"headers": {"Authorization": "Bearer very-secret"}}
    assert web.put("/api/team/targets/mine", json=app).status_code == 200
    run = {"target": "Mine", "score": 50, "results": [{"voice_score": {"verdict": "failed"}}]}
    name = web.post("/api/team/runs", json=run).json()["name"]
    seen = web.get("/api/team")
    assert "very-secret" not in seen.text
    assert seen.json()["targets"]["mine"]["headers"] == {"Authorization": "${MINE_AUTHORIZATION}"}
    assert (seen.json()["runs"][0]["failed"], seen.json()["runs"][0]["name"]) == (1, name)
    assert web.get(f"/api/team/runs/{name}").json()["target"] == "Mine"
    assert web.get("/api/team/runs/nope").status_code == 404
    assert web.put("/api/team/risks/bad", json={"name": "x"}).status_code == 400
    web.delete("/api/team/targets/mine")
    assert web.get("/api/team").json()["targets"] == {}


def test_a_public_team_library_needs_a_code(monkeypatch, tmp_path):
    web = site(monkeypatch, store=FileStore(tmp_path))
    assert web.get("/api/catalog").json()["team"] is False
    assert web.get("/api/team").status_code == 404


def test_the_connection_test_cannot_reach_private_addresses(monkeypatch):
    answer = site(monkeypatch, key="k").post("/api/probe", json={"app": APP})
    assert answer.status_code == 502 and "public internet" in answer.text


def test_long_answers_are_shortened():
    assert len(server.shorten({"a": ["x" * 9999]})["a"][0]) == 301


def test_large_requests_are_refused(monkeypatch):
    web = site(monkeypatch, key="k")
    assert web.post("/api/suggest", content=b"x" * 400_000).status_code == 413
    # Attacks may carry a recorded voice, so they get more room, but not without end.
    assert web.post("/api/attack", content=b"x" * 1_100_000).status_code == 413


def test_the_allowance_runs_out():
    allowance = Allowance(per_hour=2, per_day=3)
    allowance.take("a")
    allowance.take("a")
    with pytest.raises(TooMany):
        allowance.take("a")
    allowance.take("b")
    with pytest.raises(TooMany, match="Today"):
        allowance.take("c")
