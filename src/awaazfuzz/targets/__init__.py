"""Opens the app under test, from a file or a library."""

import re
from pathlib import Path

from awaazfuzz.settings import load_env, read_yaml
from awaazfuzz.targets.base import Target
from awaazfuzz.targets.http import HttpSettings, HttpTarget


def _fill_keys(value: str, env: dict[str, str]) -> str:
    """Replaces ${NAME} with the value from .env."""

    def find(match: re.Match) -> str:
        if not env.get(match[1]):
            raise ValueError(f"Add {match[1]} to the .env file.")
        return env[match[1]]

    return re.sub(r"\$\{(\w+)\}", find, value)


def open_target(
    settings: HttpSettings, config_path: Path, timeout: float, name: str
) -> Target:
    if not settings.permission:
        raise ValueError(
            "Only test apps you own or have permission to test. "
            f"If you do, set permission: true in {name}."
        )
    env = load_env(config_path)
    headers = {k: _fill_keys(v, env) for k, v in settings.headers.items()}
    return HttpTarget(settings.model_copy(update={"headers": headers}), timeout)


def load_target(path: Path, config_path: Path, timeout: float) -> Target:
    data = read_yaml(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} holds no settings.")
    if (kind := data.pop("type", "http")) != "http":
        raise ValueError(f"Unknown target type '{kind}'. AwaazFuzz knows: http")
    return open_target(HttpSettings.model_validate(data), config_path, timeout, path.name)
