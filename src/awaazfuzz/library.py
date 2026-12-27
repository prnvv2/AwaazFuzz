"""What a team adds for itself: its apps, risks, techniques and frameworks.

A library is one JSON or YAML file, the same from the browser app and the command line.
It never holds login keys: a header's value is replaced by a ${NAME} to fill in.
"""

import re
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, TypeAdapter

from awaazfuzz.settings import Config, Framework, Risk, Strategy, Strict, read_yaml
from awaazfuzz.targets import APP, AppSettings

Key = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_]{0,59}$")]
Kind = Literal["targets", "risks", "strategies", "frameworks"]
KINDS: dict[str, TypeAdapter] = {
    "targets": APP, "risks": TypeAdapter(Risk), "strategies": TypeAdapter(Strategy),
    "frameworks": TypeAdapter(Framework),
}
BUILT_IN = {"custom", "regression"}  # these work in their own way


class Layers(Strict):
    """Additions to the three layers. They go along with a request, so they are kept small."""

    risks: dict[Key, Risk] = Field(default={}, max_length=60)
    strategies: dict[Key, Strategy] = Field(default={}, max_length=60)
    frameworks: dict[Key, Framework] = Field(default={}, max_length=30)


class Library(Layers):
    targets: dict[Key, AppSettings] = {}


def without_keys(key: str, target: AppSettings) -> AppSettings:
    """The target with every login key replaced by the name of a variable."""
    def name(header: str) -> str:
        return "${" + re.sub(r"\W+", "_", f"{key}_{header}").upper() + "}"

    return target.model_copy(update={"headers": {h: name(h) for h in target.headers}})


def merged(config: Config, added: Layers) -> Config:
    """The settings with a team's own layers. Raises ValueError if they don't fit together."""
    if taken := BUILT_IN & (added.risks.keys() | added.strategies.keys()):
        raise ValueError(f"'{taken.pop()}' is a name AwaazFuzz uses itself.")
    risks = {**config.risks, **added.risks}
    for key, risk in added.risks.items():
        if risk.like and risk.like not in risks:
            raise ValueError(f"{risk.name}: there is no risk called '{risk.like}'.")
    for key, framework in added.frameworks.items():
        for control in framework.controls.values():
            if wrong := set(control.risks) - risks.keys():
                raise ValueError(f"{framework.name}: there is no risk called '{wrong.pop()}'.")
    return config.model_copy(update={
        "risks": risks,
        "strategies": {**config.strategies, **added.strategies},
        "frameworks": {**config.frameworks, **added.frameworks},
    })


def load_library(path: Path) -> Library:
    data: dict[str, Any] = read_yaml(path) or {}
    return Library.model_validate({k: v for k, v in data.items() if k in KINDS})
