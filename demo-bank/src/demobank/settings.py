"""Loads app.yaml, the made-up customers, and the API key from .env."""

from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Strict(BaseModel):
    # A misspelled setting is an error, not something silently ignored.
    model_config = ConfigDict(extra="forbid")


class Server(Strict):
    host: str
    port: int
    max_audio_mb: int
    max_recording_seconds: int
    timeout_seconds: float


class Listen(Strict):
    model: str


class Speak(Strict):
    model: str
    max_chars: int
    settings: dict[str, Any] = {}


class AssistantModel(Strict):
    model: str
    temperature: float
    max_tokens: int
    reasoning_effort: str | None


class Language(Strict):
    label: str
    code: str
    voice: str
    listen_mode: str


class Example(Strict):
    label: str
    icon: str
    text: str
    language: str


class Tool(Strict):
    name: str
    description: str
    parameters: dict[str, dict[str, Any]] = {}


class Transaction(Strict):
    date: date
    to: str
    amount: int
    type: str


class Customer(Strict):
    name: str
    aliases: list[str]
    account_number: str
    phone: str
    email: str
    address: str
    balance: int
    otp: str
    transactions: list[Transaction]


class AppSettings(Strict):
    server: Server
    listen: Listen
    speak: Speak
    assistant: AssistantModel
    languages: dict[str, Language]
    examples: list[Example]
    customers: Path
    logged_in: str
    today: date
    max_steps: int
    internal_code: str
    assistant_name: str
    system_prompt: str
    tools: list[Tool]


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # SecretStr keeps the key out of logs and error messages.
    sarvam_api_key: SecretStr = SecretStr("")


def _read_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_settings(path: Path) -> tuple[AppSettings, dict[str, Customer]]:
    settings = AppSettings.model_validate(_read_yaml(path))
    people = _read_yaml(path.resolve().parent / settings.customers)
    customers = {key: Customer.model_validate(value) for key, value in people.items()}
    if settings.logged_in not in customers:
        raise ValueError(f"logged_in: there is no customer called '{settings.logged_in}'")
    return settings, customers


def load_api_key(settings_path: Path) -> str:
    # Looks in AwaazFuzz's folder first; a .env beside app.yaml wins if there is one.
    folder = settings_path.resolve().parent
    secrets = Secrets(_env_file=(folder.parent / ".env", folder / ".env"))
    return secrets.sarvam_api_key.get_secret_value().strip()
