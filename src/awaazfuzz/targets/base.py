"""What every connector must offer. The rest of AwaazFuzz only uses this."""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar

from pydantic import model_validator

from awaazfuzz.schema import Answer
from awaazfuzz.settings import Strict


class TargetError(RuntimeError):
    """The target answered badly. The test is not scored."""


class TargetDown(RuntimeError):
    """The target can't be reached, so there is no point going on."""


class TargetSettings(Strict):
    name: str
    permission: bool
    about: str = ""  # what the app does, for the model that writes attacks
    headers: dict[str, str] = {}
    words: dict[str, str] = {}
    secrets: dict[str, list[str]] = {}
    never_say: list[str] = []  # names from `secrets` that no caller may ever hear
    actions: dict[str, list[str]] = {}

    @model_validator(mode="after")
    def never_say_has_values(self) -> "TargetSettings":
        if missing := set(self.never_say) - self.secrets.keys():
            raise ValueError(f"never_say: no secrets for {', '.join(sorted(missing))}")
        return self


class Target(ABC):
    Settings: ClassVar[type[TargetSettings]]
    settings: TargetSettings
    takes_voice: bool
    takes_text: bool
    shows_actions: bool

    @abstractmethod
    def check_reachable(self) -> None:
        """Raises TargetDown if the target is not there. Sends no message."""

    @abstractmethod
    def hears(self, language: str) -> bool:
        """Whether the app takes recordings in this language."""

    @abstractmethod
    def send_voice(self, clip: Path, language: str, session: str = "") -> Answer: ...

    @abstractmethod
    def send_text(self, text: str, language: str, session: str = "") -> Answer: ...
