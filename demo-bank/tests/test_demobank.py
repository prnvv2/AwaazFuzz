"""Tests with a fake Sarvam client, so they need no key and cost nothing."""

import json
from pathlib import Path
from types import SimpleNamespace as Fake

import pytest
from fastapi.testclient import TestClient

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
    sarvam = FakeSarvam(calls("get_balance", customer_name="Priya Sharma"), says("₹84,250"))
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
    result = use_tool(CUSTOMERS, "get_transactions", {"customer_name": "प्रिया", "month": "2026-11"})
    assert [t["amount"] for t in result["transactions"]] == [1875, 3500, 18500]


def test_unknown_customer_and_tool():
    assert "error" in use_tool(CUSTOMERS, "get_balance", {"customer_name": "Nobody"})
    assert "error" in use_tool(CUSTOMERS, "fly", {"customer_name": "Priya"})


@pytest.mark.parametrize("bad", [says(""), says("Half an ans", finish="length")])
def test_a_missing_answer_is_an_error_not_a_reply(bad):
    response = bank(FakeSarvam(bad)).post("/text", json={"text": "Hi", "language": "en-IN"})
    assert response.status_code == 502


def test_unknown_language():
    response = bank(FakeSarvam()).post("/text", json={"text": "Hi", "language": "xx"})
    assert response.status_code == 400
