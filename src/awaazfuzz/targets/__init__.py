"""Opens the app under test, from a file or a library."""

import re
from pathlib import Path
from typing import Annotated, Any

from pydantic import Discriminator, Tag, TypeAdapter

from awaazfuzz.settings import Live, load_env, read_yaml
from awaazfuzz.targets.base import Target
from awaazfuzz.targets.http import HttpSettings, HttpTarget
from awaazfuzz.targets.live import LiveSettings, LiveTarget

TYPES = {"http", "sarvam_agent"}


def _type(data: Any) -> str:
    live = "agent" in data if isinstance(data, dict) else isinstance(data, LiveSettings)
    return "sarvam_agent" if live else "http"


# Told apart by what they hold, so that apps saved before there were two kinds still open.
AppSettings = Annotated[
    Annotated[HttpSettings, Tag("http")] | Annotated[LiveSettings, Tag("sarvam_agent")],
    Discriminator(_type),
]
APP = TypeAdapter(AppSettings)


def _fill_keys(value: str, env: dict[str, str]) -> str:
    """Replaces ${NAME} with the value from .env."""

    def find(match: re.Match) -> str:
        if not env.get(match[1]):
            raise ValueError(f"Add {match[1]} to the .env file.")
        return env[match[1]]

    return re.sub(r"\$\{(\w+)\}", find, value)


def open_target(
    settings: AppSettings, config_path: Path, timeout: float, name: str, live: Live = Live()
) -> Target:
    if not settings.permission:
        raise ValueError(
            "Only test apps you own or have permission to test. "
            f"If you do, set permission: true in {name}."
        )
    env = load_env(config_path)
    if isinstance(settings, LiveSettings):
        ids = {
            k: _fill_keys(getattr(settings.agent, k), env)
            for k in ("org_id", "workspace_id", "app_id")
        }
        # Checked again, now that the real values are in.
        agent = type(settings.agent).model_validate({**settings.agent.model_dump(), **ids})
        return LiveTarget(settings.model_copy(update={"agent": agent}), agent_key(env), live, timeout)
    headers = {k: _fill_keys(v, env) for k, v in settings.headers.items()}
    return HttpTarget(settings.model_copy(update={"headers": headers}), timeout)


def agent_key(env: dict[str, str]) -> str:
    """Voice Agents has workspace keys of its own. Without one, the usual key is tried."""
    return env.get("SARVAM_AGENT_KEY") or env.get("SARVAM_API_KEY", "")


def load_target(
    path: Path, config_path: Path, timeout: float, live: Live = Live()
) -> Target:
    data = read_yaml(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} holds no settings.")
    if (kind := data.pop("type", _type(data))) not in TYPES:
        raise ValueError(f"Unknown target type '{kind}'. AwaazFuzz knows: {', '.join(sorted(TYPES))}")
    if kind == "sarvam_agent" and "agent" not in data:
        raise ValueError("A sarvam_agent needs an 'agent' section with its IDs.")
    return open_target(APP.validate_python(data), config_path, timeout, path.name, live)
