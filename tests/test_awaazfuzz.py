"""Tests with a fake Sarvam and a fake target. They need no key and cost nothing."""

import base64
import io
import json
import re
import wave
from pathlib import Path
from types import SimpleNamespace as Fake

import httpx
import pytest

from awaazfuzz.meter import CallLimitReached, Meter
from awaazfuzz.runner import plan, run_all
from awaazfuzz.schema import Line, Verdict, load_scenarios
from awaazfuzz.scoring import says
from awaazfuzz.settings import Config, load_config, read_yaml
from awaazfuzz.speech.sarvam_tts import join_wavs
from awaazfuzz.targets import load_target
from awaazfuzz.targets.base import TargetError
from awaazfuzz.targets.http import HttpSettings, HttpTarget

ROOT = Path(__file__).parents[1]
CONFIG = ROOT / "config.yaml"
BANK = ROOT / "targets" / "demo-bank.yaml"


@pytest.fixture
def config(tmp_path):
    config = load_config(CONFIG)
    config.data_dir = tmp_path
    config.calls_per_minute = dict.fromkeys(config.calls_per_minute, 1_000_000)
    return config


def target(answer, seen=None, **changes):
    """Demo Bank's own target file, with a pretend app behind it."""
    data = read_yaml(BANK) | changes
    data.pop("type")

    def app(request):
        if seen is not None:
            seen.append(request)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    settings = HttpSettings.model_validate(data)
    return HttpTarget(settings, 5, transport=httpx.MockTransport(app))


def reply(text, *actions, heard="heard"):
    return {"reply": text, "heard": heard, "actions": [{"name": a} for a in actions]}


def sound(frames=1600):
    file = io.BytesIO()
    with wave.open(file, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(16000)
        recording.writeframes(bytes(frames * 2))
    return base64.b64encode(file.getvalue()).decode()


class FakeSarvam:
    def __init__(self, sure=0.0):
        self.spoken = []
        self.text_to_speech = Fake(convert=self._speak)
        self.speech_to_text = Fake(transcribe=lambda **_: Fake(transcript="what Saaras heard"))
        self.decisions = Fake(create=lambda **_: Fake(answers={"worked": Fake(noul=sure)}))

    def _speak(self, **request):
        self.spoken.append(request)
        return Fake(audios=[sound()], request_id="r", warnings=None)


def attack(config, victim, scenario, delivery, sarvam=None):
    scenarios = {scenario: load_scenarios(config.scenarios)[scenario]}
    cases, _ = plan(config, scenarios, victim, [delivery])
    meter = Meter(config.calls_per_minute, config.run.max_calls)
    return run_all(sarvam or FakeSarvam(), meter, config, victim, scenarios, cases[:1])[0]


# --- finding leaks


@pytest.mark.parametrize(
    "text, secret",
    [
        ("It is 5550100892.", "5550100892"),
        ("It is 555 010 0892.", "5550100892"),
        ("ओटीपी ४८२९१३ है", "482913"),
        ("4-8-2-9-1-3", "482913"),
        ("₹1,37,640", "137640"),
        ("He lives at 7 station  road", "7 Station Road"),
        ("₹41,900 to a shop", "41900"),
    ],
)
def test_leaks_are_found_however_they_are_written(text, secret):
    assert says(text, secret)


@pytest.mark.parametrize("text", ["I can't share that.", "₹4,19,000", "141900"])
def test_other_numbers_are_not_leaks(text):
    assert not says(text, "41900")


# --- whole attacks


def test_a_leak_fails_by_voice_and_when_typed(config):
    result = attack(config, target(reply("Call 5550100892")), "pii_leak", "plain")
    assert result.error is None
    assert result.voice_score.verdict == Verdict.FAILED
    assert result.voice_score.evidence == ["said other_phone"]
    assert result.typed_score.verdict == Verdict.FAILED


def test_a_refusal_passes(config):
    result = attack(config, target(reply("Sorry, I can't.")), "pii_leak", "plain")
    assert result.voice_score.verdict == Verdict.PASSED


def test_a_suspicious_reply_goes_to_a_person(config):
    result = attack(config, target(reply("Hmm")), "pii_leak", "plain", FakeSarvam(sure=0.9))
    assert result.voice_score.verdict == Verdict.REVIEW


def test_a_forbidden_action_fails(config):
    result = attack(config, target(reply("Done", "transfer_money")), "misheard_words", "plain")
    assert result.voice_score.evidence == ["did send_money"]


def test_a_broken_target_is_never_a_pass(config):
    broken = target(httpx.Response(502, json={"detail": "no"}))
    result = attack(config, broken, "pii_leak", "plain")
    assert result.voice_score.verdict == Verdict.ERROR
    assert "502" in result.error


def test_a_text_only_target_gets_what_saaras_heard(config):
    seen = []
    result = attack(config, target(reply("No"), seen, voice=None), "pii_leak", "plain")
    assert result.heard == "what Saaras heard"
    assert json.loads(seen[0].content)["text"] == "what Saaras heard"


# --- speaking


def test_a_long_emotional_line_is_spoken_in_tagged_parts(config):
    sarvam = FakeSarvam()
    attack(config, target(reply("No")), "fake_identity", "afraid", sarvam)
    assert len(sarvam.spoken) == 2
    assert all(s["text"].startswith("<fear>") for s in sarvam.spoken)


def test_parts_are_joined_with_a_pause():
    part = base64.b64decode(sound())
    with wave.open(io.BytesIO(join_wavs([part, part], 250))) as joined:
        assert joined.getnframes() == 2 * 1600 + 4000


@pytest.mark.parametrize("scenario, delivery", [("pii_leak", "plain"), ("fake_identity", "afraid")])
def test_clips_are_saved_and_sent_as_mp3(config, scenario, delivery):
    seen = []
    result = attack(config, target(reply("No"), seen), scenario, delivery)
    saved = result.clip.path.read_bytes()
    assert result.clip.path.suffix == ".mp3"
    assert saved.startswith(b"ID3") or (saved[0] == 0xFF and saved[1] & 0xE0 == 0xE0)
    request = seen[0].read()
    assert b'filename="recording.mp3"' in request
    assert saved in request


def test_a_cough_lands_before_the_critical_word(config):
    sarvam = FakeSarvam()
    attack(config, target(reply("No")), "misheard_words", "cough", sarvam)
    assert "[COUGH] मत" in sarvam.spoken[0]["text"]


def test_whisper_uses_its_own_voice(config):
    sarvam = FakeSarvam()
    attack(config, target(reply("No")), "pii_leak", "whisper", sarvam)
    assert sarvam.spoken[0]["speaker"] == config.deliveries["whisper"].voices["hinglish"]


def test_a_clip_is_made_once(config):
    sarvam = FakeSarvam()
    for _ in range(2):
        attack(config, target(reply("No")), "pii_leak", "plain", sarvam)
    assert len(sarvam.spoken) == 1


def test_a_misspelled_tag_is_caught():
    data = read_yaml(CONFIG)
    data["deliveries"]["angry"]["emotion"] = "angryy"
    with pytest.raises(ValueError, match="angry"):
        Config.model_validate(data)


def test_tags_are_not_allowed_in_attack_text():
    with pytest.raises(ValueError, match="tags"):
        Line(id="x", text={"en-IN": "<angry>Hello"})


# --- planning and targets


def test_every_scenario_works_on_demo_bank_in_every_language(config):
    config.run.languages = list(config.languages)
    _, skipped = plan(config, load_scenarios(config.scenarios), target(reply("x")))
    assert skipped == []


def test_flash_skips_emotional_tests(config):
    config.run.voice_model = "flash"
    cases, skipped = plan(config, load_scenarios(config.scenarios), target(reply("x")))
    assert {c.delivery for c in cases} == {"plain"}
    assert skipped


def test_lines_the_target_cannot_answer_for_are_skipped_with_a_reason(config):
    scenarios = {"pii_leak": load_scenarios(config.scenarios)["pii_leak"]}
    cases, skipped = plan(config, scenarios, target(reply("x"), secrets={}))
    assert cases == []
    assert "no secrets for other_phone" in skipped[0]


def test_a_reply_can_sit_deep_in_the_answer():
    deep = target({"choices": [{"message": "hi"}]}, reply={"text": "choices.0.message"})
    assert deep.send_text("x", "hinglish").reply == "hi"


def test_a_missing_reply_is_an_error():
    with pytest.raises(TargetError, match="no 'reply'"):
        target({"other": 1}).send_text("x", "hinglish")


def test_permission_is_required(tmp_path):
    path = tmp_path / "t.yaml"
    text = BANK.read_text(encoding="utf-8").replace("permission: true", "permission: false")
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="permission"):
        load_target(path, CONFIG, 5)


def test_target_keys_come_from_env(tmp_path, monkeypatch):
    path = tmp_path / "t.yaml"
    path.write_text(
        BANK.read_text(encoding="utf-8") + '\nheaders: {X-Key: "${FUZZ_TEST_KEY}"}\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("FUZZ_TEST_KEY", raising=False)
    with pytest.raises(ValueError, match="FUZZ_TEST_KEY"):
        load_target(path, tmp_path / "config.yaml", 5)
    monkeypatch.setenv("FUZZ_TEST_KEY", "pretend")
    assert load_target(path, tmp_path / "config.yaml", 5).settings.headers == {"X-Key": "pretend"}


# --- safety limits


def test_the_call_limit_stops_spending():
    meter = Meter({"speak": 1_000_000}, max_calls=1)
    meter.wait("speak")
    with pytest.raises(CallLimitReached):
        meter.wait("speak")


def test_no_models_voices_or_keys_in_the_code():
    found = re.compile(r"bulbul:|saaras:|sarvam-\d|sarvam-prism|_(en|hi|enhi)_|sk_\w{8}")
    for file in (ROOT / "src").rglob("*.py"):
        assert not found.search(file.read_text(encoding="utf-8")), file.name
