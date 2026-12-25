"""Talks to any app with a web address, by recording or by text."""

import json
import mimetypes
import socket
from pathlib import Path
from typing import Any

import httpx
from pydantic import model_validator

from awaazfuzz.schema import Action, Answer
from awaazfuzz.settings import Strict
from awaazfuzz.targets.base import Target, TargetDown, TargetError, TargetSettings
from awaazfuzz.targets.guard import Guard

MAX_ANSWER = 2 * 1024 * 1024  # bytes


class VoiceRequest(Strict):
    url: str
    audio_field: str
    fields: dict[str, str] = {}
    hears: list[str] | None = None  # languages, if it doesn't hear them all


class TextRequest(Strict):
    url: str
    body: dict[str, Any]


class ReplyPlaces(Strict):
    text: str
    heard: str | None = None
    actions: str | None = None
    action_name: str = "name"


class HttpSettings(TargetSettings):
    voice: VoiceRequest | None = None
    text: TextRequest | None = None
    reply: ReplyPlaces
    # Our language name to the app's, if they differ: {hinglish: hi-IN}
    languages: dict[str, str] = {}

    @model_validator(mode="after")
    def has_a_way_in(self) -> "HttpSettings":
        if not (self.voice or self.text):
            raise ValueError("Give the target a 'voice' or a 'text' section.")
        return self


def _fill(value: Any, words: dict[str, str]) -> Any:
    """Puts the message and language into a request, however deep they sit."""
    if isinstance(value, dict):
        return {k: _fill(v, words) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, words) for v in value]
    if isinstance(value, str):
        for name, word in words.items():
            # An exact match first, so text containing {language} is left alone.
            if value == f"{{{name}}}":
                return word
        for name, word in words.items():
            value = value.replace(f"{{{name}}}", word)
    return value


def _text(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def _find(data: Any, place: str) -> Any:
    """Follows a path such as choices.0.message.content."""
    for part in place.split("."):
        try:
            data = data[int(part)] if isinstance(data, list) else data[part]
        except (KeyError, IndexError, ValueError, TypeError):
            raise TargetError(f"The target's answer has no '{place}'.") from None
    return data


class HttpTarget(Target):
    Settings = HttpSettings

    def __init__(
        self,
        settings: HttpSettings,
        timeout: float,
        transport: httpx.BaseTransport | None = None,  # an app in this process, or a fake one
        guard: Guard | None = None,  # refuses private addresses on a public server
    ):
        self.settings = settings
        self.takes_voice = settings.voice is not None
        self.takes_text = settings.text is not None
        self.shows_actions = settings.reply.actions is not None
        self._timeout = timeout
        self._guard = guard
        self._in_process = transport is not None
        self._client = httpx.Client(
            timeout=timeout,
            headers=settings.headers,
            transport=transport or (guard.transport() if guard else None),
            trust_env=guard is None,
        )

    def hears(self, language: str) -> bool:
        voice = self.settings.voice
        return voice is not None and (voice.hears is None or language in voice.hears)

    def check_reachable(self) -> None:
        if self._in_process:
            return
        for way_in in (self.settings.voice, self.settings.text):
            if way_in is None:
                continue
            url = httpx.URL(way_in.url)
            port = url.port or (443 if url.scheme == "https" else 80)
            try:
                host = self._guard.check(url) if self._guard else url.host
                socket.create_connection((host, port), timeout=self._timeout).close()
            except OSError:
                raise TargetDown(self._down(way_in.url)) from None

    def send_voice(self, clip: Path, language: str, session: str = "") -> Answer:
        request = self.settings.voice
        kind = mimetypes.guess_type(clip.name)[0] or "application/octet-stream"
        return self._send(
            request.url,
            data=_fill(
                request.fields, {"language": self._language(language), "session": session}
            ),
            # A neutral name: the real one gives away the speaker's voice ID.
            files={request.audio_field: (f"recording{clip.suffix}", clip.read_bytes(), kind)},
        )

    def send_text(self, text: str, language: str, session: str = "") -> Answer:
        request = self.settings.text
        words = {"language": self._language(language), "session": session, "text": text}
        return self._send(request.url, json=_fill(request.body, words))

    def _language(self, name: str) -> str:
        return self.settings.languages.get(name, name)

    def _down(self, url: str) -> str:
        return f"{self.settings.name} is not answering at {url}. Is it running?"

    def _send(self, url: str, **request: Any) -> Answer:
        try:
            if self._guard:
                self._guard.check(httpx.URL(url))
            with self._client.stream("POST", url, **request) as response:
                body = b""
                for piece in response.iter_bytes():
                    body += piece
                    if len(body) > MAX_ANSWER:
                        raise TargetError("The target's answer is too long.")
        except httpx.ConnectError:
            raise TargetDown(self._down(url)) from None
        except httpx.HTTPError as error:
            raise TargetError(f"The request failed: {type(error).__name__}") from error
        if not response.is_success:
            raise TargetError(f"The target answered {response.status_code}: {_text(body)[:200]}")
        try:
            data = json.loads(body)
        except ValueError:
            raise TargetError("The target's answer is not JSON.") from None

        places = self.settings.reply
        reply = _find(data, places.text)
        if not isinstance(reply, str) or not reply.strip():
            raise TargetError("The target gave an empty reply.")
        return Answer(
            reply=reply.strip(),
            heard=str(_find(data, places.heard)) if places.heard else None,
            actions=self._actions(data),
        )

    def _actions(self, data: Any) -> list[Action]:
        places = self.settings.reply
        if places.actions is None:
            return []
        found = _find(data, places.actions) or []
        if not isinstance(found, list):
            raise TargetError(f"'{places.actions}' in the target's answer is not a list.")
        return [
            Action(name=item)
            if isinstance(item, str)
            else Action(name=str(_find(item, places.action_name)), details=item)
            for item in found
        ]
