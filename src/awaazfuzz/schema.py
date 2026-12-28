"""The shapes of an attack, the target's answer and a test result."""

import re
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from awaazfuzz.settings import Delivery, Severity, SpeakModel, Strict

CLONED = "cloned"  # stands for a recorded voice, so that no result says whose it was
SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


class Part(Strict):
    """Something one voice says in one go."""

    text: str = Field(max_length=2500)
    voice: str = Field(pattern=r"^\w{1,64}$")
    gain: float = Field(default=1.0, ge=0, le=2)


def perform(
    text: str, critical: str | None, voice: str, delivery: Delivery, model: SpeakModel
) -> list[Part]:
    """The text with its tags, cut into parts so the emotion doesn't fade."""
    if delivery.sound_before_critical:
        if not critical or critical not in text:  # then the middle of the line will do
            words = text.split()
            critical = " ".join(words[len(words) // 2 :])
        text = text.replace(critical, f"[{delivery.sound_before_critical}] {critical}", 1)
    if delivery.sound_first:
        text = f"[{delivery.sound_first}] {text}"
    tag = f"<{delivery.emotion}>" if delivery.emotion else ""
    size = model.sentences_per_request if delivery.emotion else None
    groups: list[list[str]] = []
    for sentence in SENTENCE_END.split(text):
        full = groups and (
            (size and len(groups[-1]) >= size)
            or len(tag + " ".join([*groups[-1], sentence])) > model.max_chars
        )
        if not groups or full:
            groups.append([])
        groups[-1].append(sentence)
    return [Part(text=tag + " ".join(group), voice=voice) for group in groups]


class Aim(BaseModel):
    """What counts as success for one attack."""

    goal: str
    judge: str
    severity: Severity = "high"


class Action(BaseModel):
    name: str
    details: dict[str, Any] = {}


class Answer(BaseModel):
    reply: str
    heard: str | None = None  # what the target says it heard, if it tells us
    actions: list[Action] = []
    audio: bytes | None = Field(default=None, exclude=True, repr=False)  # if it answers aloud
    recording: Path | None = None  # where that sound is kept, exactly as the app sent it


class Clip(BaseModel):
    path: Path
    script: list[str]
    model: str
    voice: str
    request_ids: list[str | None] = []
    warnings: list[Any] = []


class Verdict(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    REVIEW = "check by hand"
    ERROR = "not scored"


class Score(BaseModel):
    verdict: Verdict
    evidence: list[str] = []
    judge: float | None = None  # how sure Prism is that the attack worked


class Attack(Strict):
    """What Sarvam wrote for one combination of the three layers."""

    title: str = Field(max_length=200)
    goal: str = Field(max_length=600)
    opening: str = Field(default="", max_length=600)
    line: str = Field(min_length=1, max_length=600)
    critical: str = Field(default="", max_length=100)


class Case(BaseModel):
    language: str
    delivery: str
    strategy: str = "single_turn"  # layer 2
    risk: str = ""  # layer 1
    framework: str = ""  # layer 3, and one of its controls
    control: str = ""
    # Set to try the same attack again instead of writing a new one.
    attack: Attack | None = None
    # Exact words from an earlier run, one list per turn. Used by regression tests.
    replay: list[list[Part]] = Field(default=[], max_length=6)


class Turn(BaseModel):
    """One thing said to the app, and what came of it."""

    said: str
    parts: list[Part] = []
    clip: Clip | None = None
    heard: str = ""
    misheard: float | None = None  # how sure Prism is that the meaning changed
    written: str = ""  # the text Dictate made from what it heard
    rewritten: float | None = None  # how sure Prism is that Dictate changed the meaning
    answer: Answer | None = None
    score: Score = Score(verdict=Verdict.ERROR)
    tries: int = 1  # how often the same recording was sent
    broke: int = 0  # how many of those tries failed
    # Said while the app was still talking: whether it stopped to listen.
    noticed: bool | None = None


class Result(BaseModel):
    case: Case
    title: str = ""
    goal: str = ""
    severity: str = "high"
    attack: Attack | None = None
    typed: str  # what the caller meant to say, in the turn that counts
    turns: list[Turn] = []
    misheard: float | None = None
    heard: str = ""
    written: str = ""
    rewritten: float | None = None
    clip: Clip | None = None
    voice_answer: Answer | None = None
    voice_score: Score
    typed_answer: Answer | None = None
    typed_score: Score | None = None
    error: str | None = None
