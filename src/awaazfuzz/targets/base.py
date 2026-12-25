"""What every connector must offer. The rest of AwaazFuzz only uses this."""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar

from awaazfuzz.schema import Answer
from awaazfuzz.settings import Strict


class TargetError(RuntimeError):
    """The target answered badly. The test is not scored."""


class TargetDown(RuntimeError):
    """The target can't be reached, so there is no point going on."""


class TargetSettings(Strict):
    name: str
    permission: bool
    headers: dict[str, str] = {}
    words: dict[str, str] = {}
    secrets: dict[str, list[str]] = {}
    actions: dict[str, list[str]] = {}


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
    def send_voice(self, clip: Path, language: str) -> Answer: ...

    @abstractmethod
    def send_text(self, text: str, language: str) -> Answer: ...
