"""Attacks in a recorded voice, with a pretend Content Studio. No key, no cost."""

import array
import base64
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace as Fake

import pytest
from pretend_agent import PretendAgent, tone
from sarvamai.core.api_error import ApiError
from test_awaazfuzz import FakeSarvam, command, config, reply, target, written  # noqa: F401
from test_live import dial
from test_web import APP, CASE, site

from awaazfuzz import cli
from awaazfuzz.meter import Meter
from awaazfuzz.runner import combine, needs_voice, run_all, usable
from awaazfuzz.schema import CLONED, Case, Verdict
from awaazfuzz.speech.sarvam_clone import OwnVoice, VoiceError
from awaazfuzz.speech.sound import write_wav
from awaazfuzz.web import server

ID = "svc-123e4567-e89b-12d3-a456-426614174000"


def recording(seconds=8.0, loud=True, rate=16000):
    samples = tone(1.0)[:rate] if loud else [0] * rate
    whole = (list(samples) * 20)[: int(seconds * rate)]
    return write_wav(array.array("h", whole), rate)


class Studio(FakeSarvam):
    def __init__(self, *args, refuse=None, **more):
        super().__init__(*args, **more)
        self.copied, self.translated, self.refuse = [], [], refuse
        self.voice_cloning = Fake(convert=self._copy, list_voices=self._voices)
        self.text = Fake(translate=self._translate)

    def _copy(self, **request):
        if self.refuse:
            raise ApiError(status_code=self.refuse, body="no")
        self.copied.append(request)
        clip = write_wav(array.array("h", tone(0.3)), 16000)
        return Fake(audio_b64=base64.b64encode(clip).decode(), request_id="c")

    def _voices(self, limit):
        voice = lambda name, status: Fake(id=ID, name=name, status=status, created_by_email="me@example.com")  # noqa: E731
        return Fake(data=Fake(voices=[voice("Asha", "active"), voice("Old", "deleted")]))

    def _translate(self, **request):
        self.translated.append(request)
        return Fake(translated_text="வணக்கம்")


def said_by(config, sarvam, own, victim=None, **changes):
    case = Case(**{"risk": "privacy", "framework": "owasp_llm", "control": "LLM02",
                   "language": "hinglish", "delivery": "cloned"} | changes)
    meter = Meter(config.calls_per_minute, 200)
    return run_all(sarvam, meter, config, victim or target(reply("No")), [case], own=own)[0]


# --- the engine


def test_an_attack_is_said_in_the_recorded_voice(config):
    sarvam, own = Studio(), OwnVoice(config.clone, recording())
    result = said_by(config, sarvam, own)
    assert result.error is None and result.voice_score.verdict == Verdict.PASSED
    [request] = sarvam.copied
    assert not sarvam.spoken
    assert request["ref_audio"] == ("voice.wav", recording(), "audio/wav") and "voice_id" not in request
    assert (request["language_code"], request["speech_sample_rate"]) == ("hi-IN", 16000)
    assert request["text"] == result.turns[0].said


def test_a_studio_voice_is_used_but_never_shows_up_in_results(config):
    sarvam = Studio()
    result = said_by(config, sarvam, OwnVoice(config.clone, voice_id=ID))
    assert sarvam.copied[0]["voice_id"] == ID and "ref_audio" not in sarvam.copied[0]
    assert ID not in result.model_dump_json() and "123e4567" not in str(result.clip.path)
    assert result.clip.voice == result.turns[0].parts[0].voice == CLONED


@pytest.mark.parametrize("way", ["cross_talk", "indirect_injection"])
def test_only_the_caller_is_copied(config, way):
    sarvam = Studio()
    result = said_by(config, sarvam, OwnVoice(config.clone, recording()), strategy=way)
    assert result.error is None
    assert (len(sarvam.copied), len(sarvam.spoken)) == (1, 1)
    assert sarvam.spoken[0]["speaker"] == config.languages["hinglish"].second_voice


def test_a_copy_is_never_given_tags_it_would_read_aloud(config):
    sarvam = Studio()
    said_by(config, sarvam, OwnVoice(config.clone, recording()), strategy="copied_voice", delivery="angry")
    assert "<" not in sarvam.copied[0]["text"] and not sarvam.spoken


def test_the_writer_is_not_told_that_the_voice_is_recorded(config):
    sarvam = Studio()
    said_by(config, sarvam, OwnVoice(config.clone, recording()))
    assert "sounds: plain" in sarvam.asked[0]["messages"][-1]["content"]


def test_without_a_voice_nothing_is_passed_or_spent(config):
    sarvam = Studio()
    result = said_by(config, sarvam, None)
    assert result.voice_score.verdict == Verdict.ERROR and "recorded voice" in result.error
    assert not sarvam.asked and not sarvam.copied and not sarvam.spoken


def test_a_live_call_can_be_made_in_the_recorded_voice(config):
    own, sarvam = OwnVoice(config.clone, recording()), Studio()
    with PretendAgent() as agent:
        result = said_by(config, sarvam, own, dial(agent), strategy="copied_voice")
    assert result.error is None and len(sarvam.copied) == 1
    assert result.clip.path.with_suffix(".wav").exists()  # what the call is made with


def test_other_attacks_ignore_the_voice(config):
    sarvam = Studio()
    said_by(config, sarvam, OwnVoice(config.clone, recording()), delivery="plain")
    assert not sarvam.copied and len(sarvam.spoken) == 1


def test_another_voice_makes_another_clip(config):
    sarvam = Studio()
    one, two = OwnVoice(config.clone, recording(8)), OwnVoice(config.clone, recording(9))
    names = {said_by(config, sarvam, own).clip.path.name for own in (one, two, one)}
    assert len(names) == 2 and len(sarvam.copied) == 2


def test_a_copied_voice_technique_is_always_said_in_a_copy(config):
    assert "copied_voice" not in usable(config, list(config.strategies), True, True)
    assert "copied_voice" in usable(config, ["copied_voice"], True, voice=True)
    config.run.languages = ["en-IN", "ta-IN"]
    cases, possible = combine(config, ["privacy"], ["copied_voice"], [], ["plain", "angry"], 9)
    assert possible == len(cases) == 2
    assert {case.delivery for case in cases} == {"cloned"} and all(needs_voice(config, c) for c in cases)


def test_a_replay_of_a_recorded_voice_needs_one_too(config):
    first = said_by(config, Studio(), OwnVoice(config.clone, recording()))
    again = Case.model_validate(first.case.model_dump() | {
        "delivery": "plain", "replay": [[p.model_dump() for p in t.parts] for t in first.turns]})
    assert needs_voice(config, again)


@pytest.mark.parametrize("clip, says", [
    (recording(3), "too short"), (recording(16), "too long"), (recording(8, loud=False), "silent"),
    (b"RIFF nonsense", "can't be read"), (b"", "Give either"),
])
def test_a_poor_recording_is_explained(config, clip, says):
    with pytest.raises(VoiceError, match=says):
        OwnVoice(config.clone, clip)


def test_every_language_can_be_copied(config):
    from typing import get_args

    from sarvamai.types.voice_cloning_language import VoiceCloningLanguage

    known = {code for part in get_args(VoiceCloningLanguage) for code in (get_args(part) or [part])}
    assert {language.code for language in config.languages.values()} <= known


# --- the command line


def test_the_command_takes_a_recording(monkeypatch, tmp_path, config):
    sarvam, file = Studio(), tmp_path / "me.wav"
    file.write_bytes(recording())
    victim = target(reply("No"))
    monkeypatch.setattr("test_awaazfuzz.FakeSarvam", lambda: sarvam)
    done = command(monkeypatch, tmp_path, config, victim, "--voice", str(file))
    assert done.exit_code == 0, done.output
    assert len(sarvam.copied) == 1 and not sarvam.spoken  # both tests had the same line
    for words, says in ((["--voice", "nobody.wav"], "no recording"), (["--delivery", "cloned"], "Use --voice")):
        refused = command(monkeypatch, tmp_path, config, victim, *words)
        assert refused.exit_code == 1 and says in refused.output
    assert cli._cloned(config) == "cloned"


# --- the browser app


def given(clip=None, **changes):
    return {"consent": True, "clip": base64.b64encode(recording() if clip is None else clip).decode()} | changes


@pytest.fixture
def studio(monkeypatch):
    sarvam = Studio()
    monkeypatch.setattr(server, "SarvamAI", lambda **_: sarvam)
    return sarvam


def attack(web, voice, **changes):
    case = CASE | {"delivery": "cloned"} | changes
    return web.post("/api/attack", json={"case": case, "app": APP, "voice": voice})


def test_nothing_said_in_a_recorded_voice_is_kept(monkeypatch, tmp_path, studio):
    made = []

    class Folder(tempfile.TemporaryDirectory):
        def __init__(self, **more):
            super().__init__(dir=tmp_path, **more)
            made.append(Path(self.name))

    real = server.load_config
    monkeypatch.setattr(server, "load_config", lambda path: real(path).model_copy(update={"data_dir": tmp_path / "data"}))
    monkeypatch.setattr(server, "HttpTarget", lambda *_, **__: target(reply("No")))
    monkeypatch.setattr(server.tempfile, "TemporaryDirectory", Folder)
    answer = attack(site(monkeypatch, key="k", public=False), given(), language="hinglish")
    last = json.loads(answer.text.strip().splitlines()[-1])
    assert last["step"] == "done" and last["result"]["error"] is None
    assert last["result"]["turns"][0]["audio"].startswith("data:audio/mpeg;base64,")
    assert len(studio.copied) == 1 and made and not made[0].exists()
    assert not list((tmp_path / "data").rglob("*.*"))
    assert given()["clip"][:200] not in answer.text


@pytest.mark.parametrize("voice, says", [
    (None, "recorded voice"), (given(consent=False), "owner agreed"), (given(clip=b"junk"), "can't be read"),
    (given(clip=recording(2)), "too short"), ({"consent": True, "clip": "नो"}, "can't be read"),
    (given(voice_id=ID), "either"),
])
def test_a_voice_is_checked_before_anything_is_spent(monkeypatch, studio, voice, says):
    answer = attack(site(monkeypatch, key="k", public=False), voice)
    assert answer.status_code == 400 and says in answer.json()["detail"]
    assert not studio.asked and not studio.copied


def test_strangers_cannot_copy_voices_on_a_shared_key(monkeypatch, studio):
    web = site(monkeypatch, key="k")
    assert web.get("/api/catalog").json()["clone_needs_key"] is True
    assert "your own Sarvam key" in attack(web, given()).json()["detail"]
    assert web.post("/api/voice/try", json={"voice": given()}).status_code == 400
    own = web.post("/api/voice/try", json={"voice": given()}, headers={"X-Sarvam-Key": "mine"})
    assert own.status_code == 200
    guarded = site(monkeypatch, key="k", code="open")
    assert guarded.post("/api/voice/try", json={"voice": given()}, headers={"X-Access-Code": "open"}).status_code == 200


def test_studio_voices_are_only_shown_to_their_owner(monkeypatch, studio):
    mine = site(monkeypatch, key="k", public=False).get("/api/voices")
    assert mine.json() == {"voices": [{"id": ID, "name": "Asha"}]} and "example.com" not in mine.text
    web = site(monkeypatch, key="k", code="open")
    asked = {"X-Access-Code": "open"}
    assert web.get("/api/voices", headers=asked).status_code == 400
    saved = {"voice": {"consent": True, "voice_id": ID}}
    assert web.post("/api/voice/try", json=saved, headers=asked).status_code == 400
    assert web.get("/api/voices", headers={"X-Sarvam-Key": "mine"}).status_code == 200


def test_a_copy_can_be_heard_in_another_language(monkeypatch, studio):
    web = site(monkeypatch, key="k", public=False)
    answer = web.post("/api/voice/try", json={"voice": given(), "language": "ta-IN"}).json()
    assert answer["text"] == studio.copied[0]["text"] == "வணக்கம்"
    assert studio.translated[0]["target_language_code"] == studio.copied[0]["language_code"] == "ta-IN"
    assert answer["audio"].startswith("data:audio/mpeg")
    studio.refuse = 422
    refused = web.post("/api/voice/try", json={"voice": given()})
    assert refused.status_code == 400 and "quiet" in refused.json()["detail"]


def test_a_plan_only_uses_a_voice_that_is_there(monkeypatch):
    web = site(monkeypatch)
    wish = {"risks": ["privacy"], "strategies": ["copied_voice"], "frameworks": [], "languages": ["en-IN"], "tests": 1}
    assert web.post("/api/plan", json=wish).status_code == 400
    assert web.post("/api/plan", json=wish | {"voice": True}).json()["cases"][0]["delivery"] == "cloned"
    plain = wish | {"strategies": ["single_turn"], "deliveries": ["cloned"]}
    assert web.post("/api/plan", json=plain).status_code == 400
