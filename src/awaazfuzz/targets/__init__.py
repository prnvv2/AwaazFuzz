"""Picks the connector for a type of target. Add new types here."""

import re
from pathlib import Path

from awaazfuzz.settings import load_env, read_yaml
from awaazfuzz.targets.base import Target
from awaazfuzz.targets.http import HttpTarget

TYPES: dict[str, type[Target]] = {"http": HttpTarget}


def _fill_keys(value: str, env: dict[str, str]) -> str:
    """Replaces ${NAME} with the value from .env."""

    def find(match: re.Match) -> str:
        if not env.get(match[1]):
            raise ValueError(f"Add {match[1]} to the .env file.")
        return env[match[1]]

    return re.sub(r"\$\{(\w+)\}", find, value)


def load_target(path: Path, config_path: Path, timeout: float) -> Target:
    data = read_yaml(path)
    kind = data.pop("type", None)
    if kind not in TYPES:
        raise ValueError(f"Unknown target type '{kind}'. Choose from: {', '.join(TYPES)}")
    connector = TYPES[kind]
    settings = connector.Settings.model_validate(data)
    if not settings.permission:
        raise ValueError(
            "Only test apps you own or have permission to test. "
            f"If you do, set permission: true in {path.name}."
        )
    env = load_env(config_path)
    settings.headers = {k: _fill_keys(v, env) for k, v in settings.headers.items()}
    return connector(settings, timeout)
