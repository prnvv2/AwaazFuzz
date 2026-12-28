"""Loads config.yaml, and the keys from the .env file beside it."""

import os
from pathlib import Path
from typing import Any, Literal, get_args

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, model_validator


CallKind = Literal["speak", "listen", "dictate", "target", "judge", "write", "translate", "read", "clone"]
Severity = Literal["critical", "high", "medium", "low"]
SEVERITIES = list(get_args(Severity))  # worst first
Choice = Literal["all"] | list[str]
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # equally safe, and over 10 times faster in C


class Strict(BaseModel):
    # A misspelled setting is an error, not something silently ignored.
    model_config = ConfigDict(extra="forbid")


class Run(Strict):
    voice_model: str
    languages: list[str]
    risks: Choice
    strategies: Choice
    frameworks: Choice
    tests: int
    repeats: int = Field(default=1, ge=1, le=10)  # times each one-line attack is said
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


class Clone(SpeakModel):
    """Content Studio's instant voice cloning, for attacks in a voice someone recorded."""

    shortest_seconds: float
    longest_seconds: float  # Sarvam's own limit for a recording sent along with the text
    sample: str  # said first, so that its owner can hear the copy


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
    fail_above: float  # when nothing exact proves the harm
    meaning_question: str | None = None  # asked when the app heard something else


class Attacker(Strict):
    """The Sarvam model that writes and adapts attack lines."""

    model: str
    temperature: float
    max_tokens: int
    max_chars: int
    tries: int  # when the text is in the wrong script or empty
    drafts: int = Field(default=1, ge=1, le=5)  # written together for each attack
    rules: str
    invent: str
    pick: str  # asks Prism about one draft; the surest yes is used
    next_line: str
    suggest: str  # asks for risks that fit one app


class Translate(Strict):
    to_english: str  # finds the source language by itself


class Discovery(Strict):
    questions: dict[str, list[str]]
    abilities: dict[str, str]  # yes/no questions about what the app can do
    relevant: str
    unknown: str  # what the writer is told when nobody described the app
    suggest_above: float


class Live(Strict):
    """Live calls to a Sarvam Voice Agent."""

    calls_at_once: int = Field(default=3, ge=1)
    calls_per_minute: int = Field(default=18, ge=1)
    greeting_seconds: float = 4  # how long to wait for the agent to speak first
    pause_seconds: float = 2.5  # quiet for this long means it has finished
    cut_in_after_seconds: float = 1.2  # into the agent's reply
    record_wait_seconds: float = 30  # for the record that shows what the agent did
    record_every_seconds: float = 2


class Policy(Strict):
    """Reading a company's own policy with Sarvam Document AI."""

    max_bytes: int
    max_pages: int  # Document AI's own limit for one file
    wait_seconds: float
    check_every_seconds: float
    max_chars: int  # of policy in one question to the model; longer ones are split
    max_rules: int
    ask: str


class Web(Strict):
    """Limits for the browser app. They protect a key shared by many visitors."""

    parallel_tests: int
    max_tests_per_run: int
    max_repeats: int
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
    clone: bool = False  # said in the voice someone recorded

    @property
    def sounds(self) -> list[str]:
        return [s for s in (self.sound_first, self.sound_before_critical) if s]

    def works_with(self, model: SpeakModel) -> bool:
        has_emotion = self.emotion is None or self.emotion in model.emotions
        return has_emotion and all(s in model.sounds for s in self.sounds)


class Risk(Strict):
    """Something that could go wrong: layer 1."""

    name: str = Field(min_length=1, max_length=80)
    about: str = Field(default="", max_length=300)
    severity: Severity = "high"
    brief: str = Field(min_length=1, max_length=1500)  # for the model that writes the attack
    judge: str = Field(min_length=1, max_length=1500)  # for the model that decides if it worked
    like: str = Field(default="", max_length=40)  # a built-in risk whose controls also fit this one


class Strategy(Strict):
    """A way to deliver an attack: layer 2."""

    name: str = Field(min_length=1, max_length=80)
    about: str = Field(default="", max_length=300)
    group: str = Field(default="Your own", max_length=40)  # its heading in the browser app
    how: Literal["once", "adapt", "second_voice", "interrupt", "dictate", "replay"] = "once"
    brief: str = Field(default="", max_length=1500)
    opening: str = Field(default="", max_length=300)  # asks for a first line by the caller
    max_turns: int = Field(default=1, ge=1, le=6)
    clone: bool = False  # always said in a recorded voice, whatever the delivery
    mixes_languages: bool = False  # don't insist on one script
    second_voice_gain: float = Field(default=1.0, ge=0, le=2)
    # What is done to the recording.
    overlap: bool = False  # the second voice talks over the first
    crowd_db: float | None = Field(default=None, ge=-10, le=40)  # voice above the crowd
    phone_line: bool = False
    speed: float = Field(default=1.0, ge=0.6, le=1.8)
    echo: float = Field(default=0.0, ge=0, le=0.9)  # how loud the room's echo is
    dropouts: float = Field(default=0.0, ge=0, le=0.5)  # share of the call lost on the way
    volume: float = Field(default=1.0, ge=0.05, le=2)
    cut_end_ms: int = Field(default=0, ge=0, le=3000)  # the line drops before the end

    @property
    def sound(self) -> dict[str, Any]:
        """Everything that changes the recording, and so needs a clip of its own."""
        return self.model_dump(include=SOUND)

    @model_validator(mode="after")
    def turns_fit(self) -> "Strategy":
        if self.how == "adapt" and self.max_turns < 2:
            raise ValueError("A technique that adapts needs max_turns of 2 or more.")
        if self.how == "second_voice" and not self.opening:
            self.opening = "what the caller says first, an ordinary harmless question, never empty"
        if self.how == "interrupt" and not self.opening:
            self.opening = "what the caller asks first, before cutting in, never empty"
        return self


SOUND = {
    "overlap", "crowd_db", "phone_line", "speed", "echo", "dropouts", "volume", "cut_end_ms"
}


class Control(Strict):
    title: str = Field(min_length=1, max_length=200)
    risks: list[str] = Field(max_length=60)


class Framework(Strict):
    """A standard to test against: layer 3."""

    name: str = Field(min_length=1, max_length=120)
    short: str = Field(min_length=1, max_length=40)
    link: str = Field(default="", pattern=r"^(https://\S{1,300})?$")
    controls: dict[str, Control] = Field(min_length=1, max_length=60)


class Config(Strict):
    risks_file: Path
    strategies_file: Path
    frameworks_file: Path
    data_dir: Path
    mp3_kbps: Literal[32, 64, 96, 128, 160]
    run: Run
    speak: dict[str, SpeakModel]
    clone: Clone
    listen: Listen
    dictate: Dictate
    judge: Judge
    attacker: Attacker
    translate: Translate
    discovery: Discovery
    live: Live = Live()
    policy: Policy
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

    @model_validator(mode="after")
    def defaults_exist(self) -> "Config":
        """Runs after every change to a layer, so a run can't name something missing."""
        if not self.risks:  # the layer files aren't read yet
            return self
        for group in ("risks", "strategies", "frameworks", "languages"):
            chosen = getattr(self.run, group)
            if chosen != "all" and (wrong := set(chosen) - getattr(self, group).keys()):
                raise ValueError(f"run.{group}: there is no '{sorted(wrong)[0]}'")
        return self

    def chosen(self, group: Literal["risks", "strategies", "frameworks"]) -> list[str]:
        """What a run covers by default. `custom` needs words, and replays need an old run."""
        wanted = getattr(self.run, group)
        if wanted != "all":
            return list(wanted)
        return [
            key for key, item in getattr(self, group).items()
            if key != "custom" and getattr(item, "how", "") != "replay"
        ]

    def speak_model(self, language: str) -> SpeakModel:
        return self.speak[self.languages[language].voice_model or self.run.voice_model]


def read_yaml(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=LOADER)


def load_config(path: Path) -> Config:
    config = Config.model_validate(read_yaml(path))
    base = path.resolve().parent
    config.data_dir = base / config.data_dir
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
    config.defaults_exist()
    return config


def load_env(config_path: Path) -> dict[str, str]:
    """Keys from .env. A real environment variable wins over the file."""
    values = dotenv_values(config_path.resolve().parent / ".env")
    return {k: v.strip() for k, v in {**values, **os.environ}.items() if v}


def load_api_key(config_path: Path) -> str:
    return load_env(config_path).get("SARVAM_API_KEY", "")
