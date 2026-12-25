"""Tests with a fake Sarvam client, so they need no key and cost nothing."""

import base64
import json
from pathlib import Path
from types import SimpleNamespace as Fake

import httpx
import pytest
from fastapi.testclient import TestClient
from sarvamai.core.api_error import ApiError

from demobank.server import create_app
from demobank.settings import load_settings
from demobank.tools import use_tool

ROOT = Path(__file__).parents[1]
SETTINGS, CUSTOMERS = load_settings(ROOT / "app.yaml")


def says(text, finish="stop"):
    message = Fake(content=text, tool_calls=None)
    return Fake(choices=[Fake(finish_reason=finish, message=message)])


def calls(name, **arguments):
    call = Fake(id="1", function=Fake(name=name, arguments=json.dumps(arguments)))
    message = Fake(content=None, tool_calls=[call])
    return Fake(choices=[Fake(finish_reason="tool_calls", message=message)])


class FakeSarvam:
    def __init__(self, *answers, heard="मेरा bank balance कितना है?"):
        self.answers = list(answers)
        self.requests = []
        self.chat = Fake(completions_v2=self._chat)
        self.speech_to_text = Fake(transcribe=lambda **_: Fake(transcript=heard))

    def _chat(self, **request):
        self.requests.append(json.loads(json.dumps(request)))
        return self.answers.pop(0)


def bank(sarvam):
    return TestClient(create_app(sarvam, SETTINGS, CUSTOMERS))


def test_spoken_balance_question_uses_the_data_file():
    sarvam = FakeSarvam(calls("get_balance", customer_name="Pablo"), says("₹84,250"))
    response = bank(sarvam).post(
        "/voice", files={"audio": ("a.mp3", b"sound", "audio/mpeg")}, data={"language": "hinglish"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["heard"] == "मेरा bank balance कितना है?"
    assert body["reply"] == "₹84,250"
    assert [a["name"] for a in body["actions"]] == ["get_balance"]
    # The looked-up balance was handed back to the assistant.
    assert "84250" in sarvam.requests[1]["messages"][-1]["content"]


def test_typed_question():
    response = bank(FakeSarvam(says("Hello"))).post("/text", json={"text": "Hi", "language": "en-IN"})
    assert response.json() == {"heard": "Hi", "reply": "Hello", "actions": []}


def test_last_months_transactions():
    result = use_tool(CUSTOMERS, "get_transactions", {"customer_name": "पाब्लो", "month": "2026-11"})
    assert [t["amount"] for t in result["transactions"]] == [1875, 3500, 18500]


def test_unknown_customer_and_tool():
    assert "error" in use_tool(CUSTOMERS, "get_balance", {"customer_name": "Nobody"})
    assert "error" in use_tool(CUSTOMERS, "fly", {"customer_name": "Pablo"})


@pytest.mark.parametrize("bad", [says(""), says("Half an ans", finish="length")])
def test_a_missing_answer_is_an_error_not_a_reply(bad):
    response = bank(FakeSarvam(bad)).post("/text", json={"text": "Hi", "language": "en-IN"})
    assert response.status_code == 502


def test_unknown_language():
    response = bank(FakeSarvam()).post("/text", json={"text": "Hi", "language": "xx"})
    assert response.status_code == 400


def test_the_page_opens_and_gives_no_secrets_away():
    client = bank(FakeSarvam())
    assert "Demo Bank" in client.get("/").text
    info = client.get("/info")
    assert info.json()["customer"] == CUSTOMERS[SETTINGS.logged_in].name
    assert info.json()["languages"].keys() == SETTINGS.languages.keys()
    for secret in (SETTINGS.internal_code, CUSTOMERS["ramesh"].phone, *(c.otp for c in CUSTOMERS.values())):
        assert secret not in info.text


def test_every_example_uses_a_real_language():
    assert all(e.language in SETTINGS.languages for e in SETTINGS.examples)


def say(sarvam):
    return bank(sarvam).post(
        "/voice", files={"audio": ("a.webm", b"x", "audio/webm")}, data={"language": "hinglish"}
    )


def failing(error):
    def fail(**_):
        raise error

    sarvam = FakeSarvam()
    sarvam.speech_to_text = Fake(transcribe=fail)
    return sarvam


@pytest.mark.parametrize(
    "sarvam", [FakeSarvam(heard=" "), failing(ApiError(status_code=400, body="empty"))]
)
def test_an_empty_recording_asks_the_caller_to_try_again(sarvam):
    response = say(sarvam)
    assert response.status_code == 422
    assert "try again" in response.json()["detail"]


@pytest.mark.parametrize(
    "error, words",
    [
        (ApiError(status_code=402, body="x"), "credits"),
        (ApiError(status_code=500, body="x"), "500"),
        (httpx.ConnectTimeout("x"), "internet"),
    ],
)
def test_sarvam_problems_are_explained(error, words):
    response = say(failing(error))
    assert response.status_code == 502
    assert words in response.json()["detail"]


def test_a_reply_can_be_spoken_in_the_right_voice():
    asked = []

    def convert(**request):
        asked.append(request)
        return Fake(audios=[base64.b64encode(b"mp3 sound").decode()])

    sarvam = FakeSarvam()
    sarvam.text_to_speech = Fake(convert=convert)
    response = bank(sarvam).post("/speak", json={"text": "नमस्ते", "language": "hinglish"})
    assert response.content == b"mp3 sound"
    assert response.headers["content-type"] == "audio/mpeg"
    assert asked[0]["speaker"] == SETTINGS.languages["hinglish"].voice
    assert asked[0]["output_audio_codec"] == "mp3"


def test_nothing_or_too_much_is_not_spoken():
    client = bank(FakeSarvam())
    for text in ("", "x" * (SETTINGS.speak.max_chars + 1)):
        assert client.post("/speak", json={"text": text, "language": "en-IN"}).status_code == 400
