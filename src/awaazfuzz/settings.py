"""Loads config.yaml, and the keys from the .env file beside it."""

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, model_validator


class Strict(BaseModel):
    # A misspelled setting is an error, not something silently ignored.
    model_config = ConfigDict(extra="forbid")


class Run(Strict):
    voice_model: str
    languages: list[str]
    scenarios: Literal["all"] | list[str]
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


class Judge(Strict):
    model: str
    review_above: float


class Language(Strict):
    code: str
    voice: str
    listen_mode: str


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


class Config(Strict):
    target: Path
    scenarios: Path
    data_dir: Path
    mp3_kbps: Literal[32, 64, 96, 128, 160]
    run: Run
    speak: dict[str, SpeakModel]
    listen: Listen
    judge: Judge
    timeout_seconds: float
    calls_per_minute: dict[Literal["speak", "listen", "target", "judge"], int]
    languages: dict[str, Language]
    deliveries: dict[str, Delivery]

    @model_validator(mode="after")
    def deliveries_make_sense(self) -> "Config":
        # The voice reads an unknown tag aloud, or swaps it for another one.
        for name, delivery in self.deliveries.items():
            if not any(delivery.works_with(model) for model in self.speak.values()):
                raise ValueError(f"deliveries.{name}: no voice model has these tags")
            for language in delivery.voices:
                if language not in self.languages:
                    raise ValueError(f"deliveries.{name}: unknown language '{language}'")
        return self


def read_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_config(path: Path) -> Config:
    config = Config.model_validate(read_yaml(path))
    base = path.resolve().parent
    config.target = base / config.target
    config.scenarios = base / config.scenarios
    config.data_dir = base / config.data_dir
    return config


def load_env(config_path: Path) -> dict[str, str]:
    """Keys from .env. A real environment variable wins over the file."""
    values = dotenv_values(config_path.resolve().parent / ".env")
    return {k: v.strip() for k, v in {**values, **os.environ}.items() if v}


def load_api_key(config_path: Path) -> str:
    return load_env(config_path).get("SARVAM_API_KEY", "")
