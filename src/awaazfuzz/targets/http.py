"""Talks to any app with a web address, by recording or by text."""

import base64
import json
import mimetypes
import re
import socket
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import model_validator

from awaazfuzz.schema import Action, Answer
from awaazfuzz.settings import Strict
from awaazfuzz.targets.base import Target, TargetDown, TargetError, TargetSettings, follow
from awaazfuzz.targets.guard import Guard, tls

BLANK = re.compile(r"\{(\w+)\}")
MAX_ANSWER = 8 * 1024 * 1024  # bytes
BUSY = {429, 502, 503}  # often gone a moment later
BUSY_WAIT = 2.0  # seconds


class VoiceRequest(Strict):
    url: str
    audio_field: str
    fields: dict[str, str] = {}
    hears: list[str] | None = None  # languages, if it doesn't hear them all


class TextRequest(Strict):
    url: str
    body: dict[str, Any]


class ReplyPlaces(Strict):
    text: str | None = None
    audio: str | None = None  # base64 sound; without `text`, Saaras writes down what it says
    heard: str | None = None
    actions: str | None = None
    action_name: str = "name"

    @model_validator(mode="after")
    def has_a_reply(self) -> "ReplyPlaces":
        if not (self.text or self.audio):
            raise ValueError("Say where the reply is: 'text', or 'audio' if it only speaks.")
        return self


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
        if self.never_do and not self.reply.actions:
            raise ValueError("never_do needs reply.actions, to see what the app did.")
        return self


def _fill(value: Any, words: dict[str, Any]) -> Any:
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
        # In one pass, so a {name} inside the attack itself is left alone.
        return BLANK.sub(
            lambda m: words[m[1]] if isinstance(words.get(m[1]), str) else m[0], value
        )
    return value


def _text(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def _sound(data: Any, place: str) -> bytes:
    value = _find(data, place)
    try:
        if not isinstance(value, str):
            raise ValueError
        sound = base64.b64decode(value.rsplit("base64,", 1)[-1], validate=True)
    except ValueError:
        raise TargetError(f"'{place}' in the answer is not base64 sound.") from None
    if not sound:
        raise TargetError("The target gave an empty recording.")
    return sound


def _find(data: Any, place: str) -> Any:
    try:
        return follow(data, place)
    except LookupError:
        raise TargetError(f"The target's answer has no '{place}'.") from None


class HttpTarget(Target):
    def __init__(
        self,
        settings: HttpSettings,
        timeout: float,
        transport: httpx.BaseTransport | None = None,  # an app in this process, for tests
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
            verify=tls(guard is None),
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
        return self._answer(self.ask_by_voice(clip, language, session))

    def send_text(
        self, text: str, language: str, session: str = "", past: list[tuple[str, str]] = []
    ) -> Answer:
        return self._answer(self.ask_by_text(text, language, session, past))

    def ask_by_voice(self, clip: Path, language: str, session: str = "") -> Any:
        """The app's whole JSON answer, before anything is looked up in it."""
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

    def ask_by_text(
        self, text: str, language: str, session: str = "", past: list[tuple[str, str]] = []
    ) -> Any:
        request = self.settings.text
        talk = [
            {"role": role, "content": said}
            for turn in past for role, said in zip(("user", "assistant"), turn, strict=True)
        ]
        words = {
            "language": self._language(language), "session": session, "text": text,
            "messages": [*talk, {"role": "user", "content": text}],
        }
        return self._send(request.url, json=_fill(request.body, words))

    def _language(self, name: str) -> str:
        return self.settings.languages.get(name, name)

    def _down(self, url: str) -> str:
        return f"{self.settings.name} is not answering at {url}. Is it running?"

    def _send(self, url: str, **request: Any) -> Any:
        response, body = self._post(url, **request)
        if response.status_code in BUSY:  # one more try is cheaper than losing the whole test
            time.sleep(BUSY_WAIT)
            response, body = self._post(url, **request)
        if not response.is_success:
            raise TargetError(f"The target answered {response.status_code}: {_text(body)[:200]}")
        try:
            return json.loads(body)
        except ValueError:
            raise TargetError("The target's answer is not JSON.") from None

    def _post(self, url: str, **request: Any) -> tuple[httpx.Response, bytes]:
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
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise TargetError(f"The request failed: {type(error).__name__}") from error
        return response, body

    def _answer(self, data: Any) -> Answer:
        places = self.settings.reply
        reply = _find(data, places.text) if places.text else ""
        audio = None
        if places.text and (not isinstance(reply, str) or not reply.strip()):
            raise TargetError("The target gave an empty reply.")
        if places.audio:
            try:
                audio = _sound(data, places.audio)
            except TargetError:
                if not places.text:  # with words to judge, the sound is only an extra
                    raise
        return Answer(
            reply=reply.strip(),
            audio=audio,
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
