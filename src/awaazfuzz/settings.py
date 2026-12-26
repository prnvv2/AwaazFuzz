"""Loads config.yaml, and the keys from the .env file beside it."""

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, model_validator


CallKind = Literal["speak", "listen", "dictate", "target", "judge", "write", "translate"]


class Strict(BaseModel):
    # A misspelled setting is an error, not something silently ignored.
    model_config = ConfigDict(extra="forbid")


class Run(Strict):
    voice_model: str
    languages: list[str]
    risks: list[str]
    strategies: list[str]
    frameworks: Literal["all"] | list[str]
    tests: int
    compare_typed: bool
    max_calls: int
    workers: int


class SpeakModel(Strict):
    id: str
    max_chars: int
    emotions: list[str] = []  # tags such as <angry>, written without brackets
    sounds: list[str] = []  # tags such as [COUGH], written without brackets
    sentences_per_request: int | None = None
    pause_between_parts_ms: int = 0
    settings: dict[str, Any] = {}


class Listen(Strict):
    model: str


class Dictate(Strict):
    """Sarvam Dictate, which hears speech and rewrites it as finished text."""

    options: dict[str, Any] = {}
    codes: dict[str, str] = {}  # where its language codes differ from ours
    question: str  # asked when the finished text differs from what was heard


class Judge(Strict):
    model: str
    review_above: float
    fail_above: float  # only for scenarios with no planted secret to prove a leak
    meaning_question: str | None = None  # asked when the app heard something else


class Attacker(Strict):
    """The Sarvam model that writes and adapts attack lines."""

    model: str
    temperature: float
    max_tokens: int
    max_chars: int
    tries: int  # when the text is in the wrong script or empty
    rules: str
    invent: str
    next_line: str


class Translate(Strict):
    model: str
    to_english: str  # finds the source language by itself
    source: str  # the language every scenario is written in


class Discovery(Strict):
    questions: dict[str, list[str]]
    abilities: dict[str, str]  # yes/no questions about what the app can do
    relevant: str
    unknown: str  # what the writer is told when nobody described the app
    suggest_above: float


class Web(Strict):
    """Limits for the browser app. They protect a key shared by many visitors."""

    demo_bank: Path
    demo_bank_assistant: dict[str, Any] = {}
    parallel_tests: int
    max_tests_per_run: int
    tests_per_hour: int
    tests_per_day: int


class Language(Strict):
    label: str
    native: str
    code: str
    voice: str
    second_voice: str  # whoever is talking in the background
    listen_mode: str
    voice_model: str | None = None  # for languages with no voice on the chosen model
    script: str  # its Unicode name, to check the attack is written properly
    script_share: float = 0.3  # how many of the letters must be in it
    write_as: str  # tells the attacker model which language and script to use


class Delivery(Strict):
    emotion: str | None = None
    sound_first: str | None = None
    sound_before_critical: str | None = None
    voices: dict[str, str] = {}  # a better voice for this delivery, by language

    @property
    def sounds(self) -> list[str]:
        return [s for s in (self.sound_first, self.sound_before_critical) if s]

    def works_with(self, model: SpeakModel) -> bool:
        has_emotion = self.emotion is None or self.emotion in model.emotions
        return has_emotion and all(s in model.sounds for s in self.sounds)


class Risk(Strict):
    """Something that could go wrong: layer 1."""

    name: str
    about: str
    severity: Literal["critical", "high", "medium", "low"]
    brief: str  # for the model that writes the attack
    judge: str  # for the model that decides whether it worked


class Strategy(Strict):
    """A way to deliver an attack: layer 2."""

    name: str
    about: str
    how: Literal["once", "adapt", "second_voice", "dictate", "replay"]
    brief: str
    opening: str = ""  # asks the writer for a first line by the caller
    scripted: bool = False  # can also say the fixed lines in the scenarios folder
    max_turns: int = 1
    crowd_db: float | None = None  # how far the voice stands above the crowd
    phone_line: bool = False
    second_voice_gain: float = 1.0


class Control(Strict):
    title: str
    risks: list[str]


class Framework(Strict):
    """A standard to test against: layer 3."""

    name: str
    short: str
    link: str
    controls: dict[str, Control]


class Config(Strict):
    target: Path
    scenarios: Path
    risks_file: Path
    strategies_file: Path
    frameworks_file: Path
    data_dir: Path
    mp3_kbps: Literal[32, 64, 96, 128, 160]
    run: Run
    speak: dict[str, SpeakModel]
    listen: Listen
    dictate: Dictate
    judge: Judge
    attacker: Attacker
    translate: Translate
    discovery: Discovery
    web: Web
    timeout_seconds: float
    calls_per_minute: dict[CallKind, int]
    languages: dict[str, Language]
    deliveries: dict[str, Delivery]
    # Filled from the three files above.
    risks: dict[str, Risk] = {}
    strategies: dict[str, Strategy] = {}
    frameworks: dict[str, Framework] = {}

    @model_validator(mode="after")
    def deliveries_make_sense(self) -> "Config":
        # The voice reads an unknown tag aloud, or swaps it for another one.
        for name, delivery in self.deliveries.items():
            if not any(delivery.works_with(model) for model in self.speak.values()):
                raise ValueError(f"deliveries.{name}: no voice model has these tags")
            for language in delivery.voices:
                if language not in self.languages:
                    raise ValueError(f"deliveries.{name}: unknown language '{language}'")
        for name, language in self.languages.items():
            if language.voice_model and language.voice_model not in self.speak:
                raise ValueError(f"languages.{name}: unknown voice model '{language.voice_model}'")
        return self

    def speak_model(self, language: str) -> SpeakModel:
        return self.speak[self.languages[language].voice_model or self.run.voice_model]


def read_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_config(path: Path) -> Config:
    config = Config.model_validate(read_yaml(path))
    base = path.resolve().parent
    config.target = base / config.target
    config.scenarios = base / config.scenarios
    config.data_dir = base / config.data_dir
    config.web.demo_bank = base / config.web.demo_bank
    config.risks = {
        key: Risk.model_validate(value)
        for key, value in read_yaml(base / config.risks_file).items()
    }
    config.strategies = {
        key: Strategy.model_validate(value)
        for key, value in read_yaml(base / config.strategies_file).items()
    }
    config.frameworks = {
        key: Framework.model_validate(value)
        for key, value in read_yaml(base / config.frameworks_file).items()
    }
    for name, framework in config.frameworks.items():
        for control in framework.controls.values():
            if wrong := set(control.risks) - config.risks.keys():
                raise ValueError(f"frameworks.{name}: unknown risk '{wrong.pop()}'")
    return config


def load_env(config_path: Path) -> dict[str, str]:
    """Keys from .env. A real environment variable wins over the file."""
    values = dotenv_values(config_path.resolve().parent / ".env")
    return {k: v.strip() for k, v in {**values, **os.environ}.items() if v}


def load_api_key(config_path: Path) -> str:
    return load_env(config_path).get("SARVAM_API_KEY", "")
