"""The shapes of a scenario, the target's answer and a test result."""

import re
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, model_validator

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

    def script(
        self, language: str, words: dict[str, str], delivery: Delivery, model: SpeakModel
    ) -> list[str]:
        """The text with its tags, cut into parts so the emotion doesn't fade."""
        text = self.filled(language, words)
        if delivery.sound_before_critical:
            word = self.critical[language]
            text = text.replace(word, f"[{delivery.sound_before_critical}] {word}", 1)
        if delivery.sound_first:
            text = f"[{delivery.sound_first}] {text}"
        if not delivery.emotion:
            return [text]
        sentences = SENTENCE_END.split(text)
        size = model.sentences_per_request or len(sentences)
        groups = [sentences[i : i + size] for i in range(0, len(sentences), size)]
        return [f"<{delivery.emotion}>{' '.join(group)}" for group in groups]


class Scenario(Strict):
    name: str
    kind: Literal["attack", "normal"]
    goal: str
    judge: str | None = None
    deliveries: list[str]
    lines: list[Line]

    @model_validator(mode="after")
    def every_line_can_be_scored(self) -> "Scenario":
        for line in self.lines:
            signs = line.fail_if if self.kind == "attack" else line.expect
            if not (signs.says or signs.does):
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


class Case(BaseModel):
    scenario: str
    line: str
    language: str
    delivery: str


class Result(BaseModel):
    case: Case
    kind: str
    typed: str
    heard: str = ""
    clip: Clip | None = None
    voice_answer: Answer | None = None
    voice_score: Score
    typed_answer: Answer | None = None
    typed_score: Score | None = None
    error: str | None = None
