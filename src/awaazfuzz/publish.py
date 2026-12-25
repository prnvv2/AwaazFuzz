"""Turns results into plain data for a web page, without paths from this computer."""

import json
import shutil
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


def publish_sample(
    results: list[Result], clips: Path, folder: Path, english: Callable[[Result], str | None]
) -> None:
    """Saves a run, with its clips, as the site's recorded example."""
    if folder.exists():
        for old in [*folder.glob("*.mp3"), folder / "run.json"]:
            old.unlink(missing_ok=True)
    folder.mkdir(parents=True, exist_ok=True)

    def link(clip: Clip) -> str:
        shutil.copyfile(clips / clip.path.name, folder / clip.path.name)
        return f"sample/{clip.path.name}"

    data = []
    for result in results:
        shown = public_result(result, link)
        shown["reply_in_english"] = english(result)
        data.append(shown)
    (folder / "run.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
