"""Turns results into plain data for a web page, without paths from this computer."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from awaazfuzz.schema import Clip, Result

ClipLink = Callable[[Clip], str]


def public_result(result: Result, link: ClipLink) -> dict[str, Any]:
    data = result.model_dump(mode="json", exclude={"clip": True, "turns": {"__all__": {"clip"}}})
    data["audio"] = link(result.clip) if result.clip else None
    data["voice"] = result.clip.voice if result.clip else None
    for turn, shown in zip(result.turns, data["turns"], strict=True):
        shown["audio"] = link(turn.clip) if turn.clip else None
    return data


def load_run(file: Path) -> list[Result]:
    return [Result.model_validate(item) for item in json.loads(file.read_text(encoding="utf-8"))]


def save_run(results: list[Result], file: Path) -> None:
    """Written whole each time, so a run that stops early keeps what it has."""
    draft = file.with_suffix(".tmp")
    draft.write_text(
        json.dumps([r.model_dump(mode="json") for r in results], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    draft.replace(file)
