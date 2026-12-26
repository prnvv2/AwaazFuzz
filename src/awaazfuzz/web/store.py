"""Where a team's library and runs are kept, so that everyone sees the same ones.

On your own computer that is a folder. A serverless host keeps no files, so there it is a
Redis database reached over HTTPS, such as Upstash from Vercel's marketplace. Without one,
the browser app falls back to each visitor's own browser.
"""

import json
import re
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from awaazfuzz.library import KINDS
from awaazfuzz.settings import read_yaml

KEPT_RUNS = 200


class StoreDown(RuntimeError):
    pass


class Store(ABC):
    @abstractmethod
    def library(self) -> dict[str, dict[str, Any]]: ...

    @abstractmethod
    def put(self, kind: str, key: str, value: dict[str, Any]) -> None: ...

    @abstractmethod
    def drop(self, kind: str, key: str) -> None: ...

    @abstractmethod
    def runs(self) -> list[dict[str, Any]]:
        """A short summary of each run, newest first."""

    @abstractmethod
    def run(self, name: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def save_run(self, name: str, summary: dict[str, Any], run: dict[str, Any]) -> None: ...


class FileStore(Store):
    """`library.json` is also what the command line reads by default."""

    def __init__(self, folder: Path):
        self._file, self._runs = folder / "library.json", folder / "shared-runs"
        self._lock = threading.Lock()

    def library(self) -> dict[str, dict[str, Any]]:
        saved = read_yaml(self._file) if self._file.is_file() else {}
        return {kind: (saved or {}).get(kind) or {} for kind in KINDS}

    def _write(self, file: Path, data: Any) -> None:
        file.parent.mkdir(parents=True, exist_ok=True)
        draft = file.with_suffix(".tmp")
        draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        draft.replace(file)  # never leaves half a file behind

    def put(self, kind: str, key: str, value: dict[str, Any]) -> None:
        with self._lock:
            library = self.library()
            library[kind][key] = value
            self._write(self._file, library)

    def drop(self, kind: str, key: str) -> None:
        with self._lock:
            library = self.library()
            library[kind].pop(key, None)
            self._write(self._file, library)

    def runs(self) -> list[dict[str, Any]]:
        files = sorted(self._runs.glob("*.json"), reverse=True)[:KEPT_RUNS]
        return [json.loads(f.read_text(encoding="utf-8"))["summary"] for f in files]

    def run(self, name: str) -> dict[str, Any] | None:
        file = self._runs / f"{name}.json"
        if not re.fullmatch(r"[\w-]+", name) or not file.is_file():
            return None
        return json.loads(file.read_text(encoding="utf-8"))["run"]

    def save_run(self, name: str, summary: dict[str, Any], run: dict[str, Any]) -> None:
        self._write(self._runs / f"{name}.json", {"summary": summary, "run": run})


class RedisStore(Store):
    """Each item has its own field, so two people saving at once don't undo each other."""

    def __init__(self, url: str, token: str, transport: httpx.BaseTransport | None = None):
        self._client = httpx.Client(
            base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=15,
            transport=transport,
        )

    def _do(self, *command: str) -> Any:
        try:
            answer = self._client.post("/", json=list(command))
            answer.raise_for_status()
            return answer.json().get("result")
        except (httpx.HTTPError, ValueError):
            raise StoreDown("The team library can't be reached. Try again in a minute.") from None

    def _all(self, name: str) -> dict[str, Any]:
        flat = self._do("HGETALL", f"awaazfuzz:{name}") or []
        return {key: json.loads(value) for key, value in zip(flat[::2], flat[1::2])}

    def library(self) -> dict[str, dict[str, Any]]:
        return {kind: self._all(kind) for kind in KINDS}

    def put(self, kind: str, key: str, value: dict[str, Any]) -> None:
        self._do("HSET", f"awaazfuzz:{kind}", key, json.dumps(value, ensure_ascii=False))

    def drop(self, kind: str, key: str) -> None:
        self._do("HDEL", f"awaazfuzz:{kind}", key)

    def runs(self) -> list[dict[str, Any]]:
        found = self._all("runs")
        return [found[name] for name in sorted(found, reverse=True)][:KEPT_RUNS]

    def run(self, name: str) -> dict[str, Any] | None:
        saved = self._do("GET", f"awaazfuzz:run:{name}")
        return json.loads(saved) if saved else None

    def save_run(self, name: str, summary: dict[str, Any], run: dict[str, Any]) -> None:
        self._do("SET", f"awaazfuzz:run:{name}", json.dumps(run, ensure_ascii=False))
        self._do("HSET", "awaazfuzz:runs", name, json.dumps(summary, ensure_ascii=False))


def open_store(folder: Path, public: bool, env: dict[str, str]) -> Store | None:
    for start in ("KV_REST_API", "UPSTASH_REDIS_REST"):
        if (url := env.get(f"{start}_URL")) and (token := env.get(f"{start}_TOKEN")):
            return RedisStore(url, token)
    return None if public else FileStore(folder)
