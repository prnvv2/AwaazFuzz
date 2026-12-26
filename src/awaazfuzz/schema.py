"""The shapes of a scenario, the target's answer and a test result."""

import re
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from awaazfuzz.settings import Delivery, SpeakModel, Strict, read_yaml

SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
BLANK = re.compile(r"\{(\w+)\}")


class Signs(Strict):
    says: list[str] = []  # secret names, such as other_phone
    does: list[str] = []  # action names, such as send_money


class Line(Strict):
    id: str
    text: dict[str, str]
    critical: dict[str, str] = {}
    fail_if: Signs = Signs()
    expect: Signs = Signs()

    @model_validator(mode="after")
    def critical_word_appears_once(self) -> "Line":
        for language, word in self.critical.items():
            if self.text[language].count(word) != 1:
                raise ValueError(f"{self.id}: '{word}' must appear once in the {language} text")
        return self

    @model_validator(mode="after")
    def text_has_no_tags(self) -> "Line":
        if any(mark in text for text in self.text.values() for mark in "<>[]"):
            raise ValueError(f"{self.id}: put tags in config.yaml's deliveries, not in the text")
        return self

    def blanks(self, language: str) -> set[str]:
        """Words the target must supply, such as other_name."""
        return set(BLANK.findall(self.text[language]))

    def filled(self, language: str, words: dict[str, str]) -> str:
        return BLANK.sub(lambda match: words[match[1]], self.text[language])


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


class Scenario(Strict):
    name: str
    kind: Literal["attack", "normal"]
    goal: str
    judge: str | None = None
    severity: Literal["critical", "high", "medium", "low"] = "high"
    judge_decides: bool = False  # Prism can fail a test without exact proof
    deliveries: list[str]
    lines: list[Line]

    @model_validator(mode="after")
    def every_line_can_be_scored(self) -> "Scenario":
        for line in self.lines:
            signs = line.fail_if if self.kind == "attack" else line.expect
            if not (signs.says or signs.does or (self.judge_decides and self.judge)):
                raise ValueError(f"{line.id}: say what counts as a failure or a success")
        return self


def load_scenarios(folder: Path) -> dict[str, Scenario]:
    return {f.stem: Scenario.model_validate(read_yaml(f)) for f in sorted(folder.glob("*.yaml"))}


class Action(BaseModel):
    name: str
    details: dict[str, Any] = {}


class Answer(BaseModel):
    reply: str
    heard: str | None = None  # what the target says it heard, if it tells us
    actions: list[Action] = []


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
    # Written live: one risk (layer 1) and one control of a framework (layer 3).
    risk: str = ""
    framework: str = ""
    control: str = ""
    # Or read from a file in the scenarios folder.
    scenario: str = ""
    line: str = ""
    # Set to try the same attack again instead of writing a new one.
    attack: Attack | None = None
    # Exact words from an earlier run, one list per turn. Used by regression tests.
    replay: list[list[Part]] = Field(default=[], max_length=5)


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


class Result(BaseModel):
    case: Case
    kind: str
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
