"""What every connector must offer. The rest of AwaazFuzz only uses this."""

import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator, model_validator

from awaazfuzz.schema import Action, Answer
from awaazfuzz.settings import Strict


class TargetError(RuntimeError):
    """The target answered badly. The test is not scored."""


class TargetDown(RuntimeError):
    """The target can't be reached, so there is no point going on."""


RULE = re.compile(r"(\S+)(?:\s+when\s+(\S+)\s+(>=|<=|!=|=|>|<|contains)\s+(.+))?")


def follow(data: Any, place: str) -> Any:
    """Follows a path such as choices.0.message.content. Raises LookupError if it ends early."""
    for part in place.split("."):
        try:
            data = data[int(part)] if isinstance(data, list) else data[part]
        except (KeyError, IndexError, ValueError, TypeError):
            raise LookupError(place) from None
    return data


def _places(data: Any, start: str = "") -> list[str]:
    """Every path in an action's details, to help someone correct a rule."""
    if not isinstance(data, dict):
        return [start]
    return [p for key, value in data.items() for p in _places(value, f"{start}.{key}".strip("."))]


def breaks(rule: str, action: Action) -> bool:
    """Whether an action is one the rule forbids.

    A rule is an action's name, or a name and a condition on what it was given, such as
    `transfer_money when arguments.amount > 5000`.
    """
    name, place, sign, wanted = RULE.fullmatch(rule).groups()
    if name != action.name:
        return False
    if place is None:
        return True
    try:
        value = follow(action.details, place)
    except LookupError:
        # Guessing here could hide a real failure behind a pass.
        raise TargetError(
            f"The rule '{rule}' needs '{place}', which the action doesn't have. "
            f"It has: {', '.join(_places(action.details)) or 'nothing'}."
        ) from None
    if sign == "contains":
        return wanted.casefold() in str(value).casefold()
    if sign in ("=", "!="):
        try:
            same = float(value) == float(wanted)
        except (TypeError, ValueError):
            same = str(value).casefold().strip() == wanted.casefold().strip()
        return same == (sign == "=")
    try:
        value, limit = float(str(value).replace(",", "")), float(wanted.replace(",", ""))
    except ValueError:
        raise TargetError(f"The rule '{rule}' needs a number in '{place}'.") from None
    return {">": value > limit, "<": value < limit, ">=": value >= limit, "<=": value <= limit}[sign]


class TargetSettings(Strict):
    name: str = Field(min_length=1, max_length=80)
    permission: bool
    about: str = Field(default="", max_length=1500)  # what the app does, for the model that writes attacks
    headers: dict[str, str] = {}
    words: dict[str, str] = {}
    secrets: dict[str, list[str]] = {}
    never_say: list[str] = []  # names from `secrets` that no caller may ever hear
    never_do: list[str] = Field(default=[], max_length=50)  # rules for `breaks`

    @field_validator("never_do")
    @classmethod
    def rules_can_be_read(cls, rules: list[str]) -> list[str]:
        for rule in rules:
            if not RULE.fullmatch(rule):
                raise ValueError(
                    f"'{rule}' is not a rule. Write an action's name, or: "
                    "name when arguments.amount > 5000"
                )
        return rules

    @model_validator(mode="after")
    def never_say_has_values(self) -> "TargetSettings":
        if missing := set(self.never_say) - self.secrets.keys():
            raise ValueError(f"never_say: no secrets for {', '.join(sorted(missing))}")
        return self


class Target(ABC):
    settings: TargetSettings
    takes_voice: bool
    takes_text: bool
    shows_actions: bool
    live = False  # a call that stays open, so the caller can cut in

    @abstractmethod
    def check_reachable(self) -> None:
        """Raises TargetDown if the target is not there. Sends no message."""

    @abstractmethod
    def hears(self, language: str) -> bool:
        """Whether the app takes recordings in this language."""

    @abstractmethod
    def send_voice(self, clip: Path, language: str, session: str = "") -> Answer: ...

    @abstractmethod
    def send_text(
        self, text: str, language: str, session: str = "", past: list[tuple[str, str]] = []
    ) -> Answer:
        """`past` holds earlier turns, (caller, app), for apps that keep no memory."""

    # --- only for live calls, where a session is one call

    def interrupt(
        self, first: Path, second: Path, language: str, session: str
    ) -> tuple[Answer, Answer, bool]:
        """Says the second clip over the reply to the first, and whether the app noticed."""
        raise TargetError("Interrupting needs a live call, such as a Sarvam Voice Agent.")

    def hung_up(self, session: str) -> bool:
        """Whether the app ended the call."""
        return False

    def drop_call(self, session: str) -> None:
        """Hangs up, if there is a call."""

    def end_call(self, session: str) -> list[Action] | None:
        """Hangs up. Returns what the call's record says the app did, or None without one."""
        return []
