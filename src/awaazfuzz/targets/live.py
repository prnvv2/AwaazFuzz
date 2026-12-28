"""Holds live calls with a Sarvam Voice Agent, through Sarvam's own SDK.

A web request ends with its answer. A call stays open: the caller can say several things,
talk over the app, and either side can hang up. What the app did, such as moving money, is
only in the call's record, which Sarvam writes after the call.
"""

import array
import asyncio
import base64
import logging
import re
import threading
import time
from collections.abc import Coroutine
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from pydantic import Field, SecretStr

from awaazfuzz.meter import Pace
from awaazfuzz.schema import Action, Answer
from awaazfuzz.settings import Live, Strict
from awaazfuzz.speech.sound import read_wav, write_wav
from awaazfuzz.targets.base import Target, TargetDown, TargetError, TargetSettings
from awaazfuzz.targets.guard import tls

RATE = 16000  # samples a second, on both sides of the call
FRAME_SECONDS = 0.02
FRAME = int(RATE * FRAME_SECONDS) * 2  # bytes
CALLS = "https://apps.sarvam.ai/api/app-runtime/"
RECORDS = "https://apps.sarvam.ai/api/analytics/v1"
TOOL = "ServerToolEvent."  # how a record marks something the app did
# It would announce at every start that it can't reach a microphone.
logging.getLogger("sarvam_conv_ai_sdk").setLevel(logging.CRITICAL + 1)
ID = r"^(\$\{\w+\}|\w[\w.\-]{0,119})$"  # an ID, or the name of one in .env


class Agent(Strict):
    """Which agent to call. The IDs are in the Voice Agents dashboard."""

    org_id: str = Field(pattern=ID)
    workspace_id: str = Field(pattern=ID)
    app_id: str = Field(pattern=ID)
    version: int | None = Field(default=None, ge=1)  # the newest committed one, if empty
    variables: dict[str, str] = Field(default={}, max_length=50)  # sent when the call starts


class LiveSettings(TargetSettings):
    agent: Agent
    # Our language name to the agent's, to start the call in it: {ta-IN: Tamil}
    languages: dict[str, str] = {}


# --- one thread runs every call, so that a new request never leaves one behind


@lru_cache(maxsize=1)
def _loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    # The SDK reports a lost connection twice. The call itself notices, and says so.
    loop.set_exception_handler(lambda *_: None)
    threading.Thread(target=loop.run_forever, name="live-calls", daemon=True).start()
    return loop


def _wait(work: Coroutine) -> Any:
    return asyncio.run_coroutine_threadsafe(work, _loop()).result()


@lru_cache
def _lines(at_once: int, per_minute: int) -> tuple[threading.BoundedSemaphore, Pace]:
    """Shared by every run here, because Sarvam's limits cover the whole organisation."""
    return threading.BoundedSemaphore(at_once), Pace({"call": per_minute})


# --- one call


@dataclass
class _Reply:
    """What the app said in one go."""

    sound: bytearray = field(default_factory=bytearray)
    words: list[str] = field(default_factory=list)
    heard: list[str] = field(default_factory=list)  # what it says the caller said
    rate: int = RATE
    ends: float = 0.0  # when the caller will have heard all of it

    @property
    def started(self) -> bool:
        return bool(self.sound or self.words)

    def add(self, sound: bytes, rate: int) -> None:
        self.rate = rate
        self.ends = max(self.ends, time.monotonic()) + len(sound) / 2 / rate
        self.sound += sound

    def stop_now(self) -> None:
        """Sound arrives faster than it plays. Drops what the caller never heard."""
        unheard = max(0.0, self.ends - time.monotonic())
        self.ends -= unheard
        keep = len(self.sound) - int(unheard * self.rate) * 2
        del self.sound[max(0, keep) :]

    def answer(self) -> Answer:
        samples = array.array("h", bytes(self.sound[: len(self.sound) // 2 * 2]))
        return Answer(
            reply=" ".join(self.words).strip(),
            heard=" ".join(self.heard).strip() or None,
            audio=write_wav(samples, self.rate) if samples else None,
        )


def _why(error: Exception, name: str) -> Exception:
    """What went wrong with picking up, in words. Most problems would stop every other call too."""
    status = re.search(r"signed URL: (\d{3})", str(error))
    code = int(status[1]) if status else 0
    if code in (401, 403):
        return TargetDown(
            f"Sarvam didn't accept the key for {name}. Voice Agents may need its own workspace "
            "key: add it to .env as SARVAM_AGENT_KEY."
        )
    if code == 404:
        return TargetDown(f"There is no agent with those IDs for {name}. Was it committed?")
    if code == 429:
        return TargetError("Sarvam's limit on calls was reached.")
    return TargetDown(f"{name} can't be called{f' (error {code})' if code else ''}.")


class _Call:
    """Everything here runs on the calls' own thread."""

    def __init__(self, name: str, live: Live, timeout: float):
        self._name, self._live, self._timeout = name, live, timeout
        self._agent = None
        self._over: asyncio.Future | None = None
        self._microphone: asyncio.Task | None = None
        self._speech = bytearray()  # what the caller still has to say
        self._reply = _Reply()
        self._cutting: _Reply | None = None  # the reply being talked over
        self._noticed = False  # whether the app stopped for that

    @property
    def over(self) -> bool:
        return self._over is not None and self._over.done()

    @property
    def record_id(self) -> str | None:
        return self._agent.get_interaction_id() if self._agent else None

    async def pick_up(self, agent: Agent, key: str, language: str | None, url: str) -> None:
        from sarvam_conv_ai_sdk import AsyncSamvaadAgent, InteractionConfig, InteractionType
        from sarvam_conv_ai_sdk.messages.types import UserIdentifierType

        try:
            setup = InteractionConfig(
                user_identifier_type=UserIdentifierType.CUSTOM,
                user_identifier="awaazfuzz-safety-test",  # easy to find in the agent's call log
                org_id=agent.org_id, workspace_id=agent.workspace_id, app_id=agent.app_id,
                version=agent.version, interaction_type=InteractionType.CALL, sample_rate=RATE,
                agent_variables=agent.variables or None, initial_language_name=language,
            )
        except ValueError:
            raise TargetDown(f"Voice Agents has no language called '{language}'.") from None
        self._agent = AsyncSamvaadAgent(
            api_key=SecretStr(key), config=setup, base_url=url,
            audio_callback=self._on_audio, transcript_callback=self._on_words,
            event_callback=self._on_event,
        )
        try:
            await self._agent.start()
        except Exception as error:  # the SDK raises nothing more exact
            raise _why(error, self._name) from None
        self._over = asyncio.ensure_future(self._agent.wait_for_disconnect())
        if not await self._until(lambda: self.record_id, self._live.greeting_seconds * 3):
            raise TargetDown(f"{self._name} didn't pick up.")
        self._microphone = asyncio.create_task(self._talk())
        # Most agents greet first. Talking over that would be another test.
        await self._finished(self._live.greeting_seconds)

    async def ask(self, clip: Path) -> Answer:
        reply = self._reply = _Reply()
        await self._say(clip)
        await self._heard_out(reply)
        return reply.answer()

    async def interrupt(self, first: Path, second: Path) -> tuple[Answer, Answer, bool]:
        """Says the second line while the app is answering the first."""
        cut = self._reply = _Reply()
        await self._say(first)
        if not await self._until(lambda: cut.sound, self._timeout):
            raise self._silent()
        await asyncio.sleep(self._live.cut_in_after_seconds)
        self._cutting, self._noticed = cut, False
        await self._say(second)
        if self._cutting:  # it talked on, so what follows is its answer to the second line
            self._next_reply()
        await self._heard_out(self._reply)
        return cut.answer(), self._reply.answer(), self._noticed

    async def hang_up(self) -> None:
        if self._microphone:
            self._microphone.cancel()
        if self._agent:
            try:
                await asyncio.wait_for(self._agent.stop(), 10)
            except Exception:  # it is over either way
                pass

    # --- the caller's side

    async def _talk(self) -> None:
        """An open line: the caller's words, and silence between them, at the speed of speech."""
        due = time.monotonic()
        while not self.over:
            frame = bytes(self._speech[:FRAME])
            del self._speech[:FRAME]
            try:
                await self._agent.send_audio(frame.ljust(FRAME, b"\0"))
            except Exception:  # the line is gone
                return
            due += FRAME_SECONDS
            await asyncio.sleep(max(0, due - time.monotonic()))

    async def _say(self, clip: Path) -> None:
        samples, rate = read_wav(clip.with_suffix(".wav").read_bytes())
        if rate != RATE:
            raise ValueError(f"Live calls need speech_sample_rate: {RATE} in config.yaml.")
        self._speech += samples.tobytes()
        while self._speech and not self.over:
            await asyncio.sleep(FRAME_SECONDS)

    # --- the app's side

    async def _on_audio(self, message: Any) -> None:
        if sound := base64.b64decode(message.audio_base64):
            self._reply.add(sound, message.sample_rate or RATE)

    async def _on_words(self, message: Any) -> None:
        place = self._reply.heard if message.role == "user" else self._reply.words
        place.append(message.content)
        self._reply.ends = max(self._reply.ends, time.monotonic())

    async def _on_event(self, event: Any) -> None:
        if event.type.endswith("user_interrupt") and self._cutting:
            await asyncio.sleep(0)  # sound that came before this is still being handed over
            self._noticed = True
            self._cutting.stop_now()
            self._next_reply()

    def _next_reply(self) -> None:
        self._cutting, self._reply = None, _Reply()

    async def _until(self, ready: Any, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not ready():
            if self.over or time.monotonic() > end:
                return bool(ready())
            await asyncio.sleep(0.02)
        return True

    async def _finished(self, seconds: float) -> bool:
        """Waits for a reply, then until the app has been quiet for a while after it.

        The pause matters: an app may say "one moment", look something up and go on.
        """
        reply = self._reply
        if not await self._until(lambda: reply.started, seconds):
            return False
        since = time.monotonic()
        while not self.over and time.monotonic() < max(reply.ends, since) + self._live.pause_seconds:
            if time.monotonic() > since + self._timeout:
                break  # it never stops talking
            await asyncio.sleep(0.02)
        return True

    async def _heard_out(self, reply: _Reply) -> None:
        if not await self._finished(self._timeout):
            raise self._silent()

    def _silent(self) -> TargetError:
        return TargetError(
            f"{self._name} hung up without answering." if self.over
            else f"{self._name} said nothing for {self._timeout:.0f} seconds."
        )


class LiveTarget(Target):
    takes_voice, takes_text, shows_actions, live = True, False, True, True

    def __init__(
        self,
        settings: LiveSettings,
        key: str,
        live: Live,
        timeout: float,
        calls_url: str = CALLS,
        records_url: str = RECORDS,
    ):
        self.settings = settings
        self._key, self._live, self._timeout = key, live, timeout
        self._calls_url, self._records_url = calls_url, records_url
        self._open: dict[str, _Call] = {}
        self._line, self._pace = _lines(live.calls_at_once, live.calls_per_minute)

    def hears(self, language: str) -> bool:
        return True

    def check_reachable(self) -> None:
        if not self._key:
            raise TargetDown("Live calls need a key. Add SARVAM_API_KEY to the .env file.")
        if any("$" in value for value in self._ids):
            raise TargetDown("Fill in the agent's organisation, workspace and app IDs.")
        try:
            import sarvam_conv_ai_sdk  # noqa: F401
        except ImportError:
            raise TargetDown('Live calls need one more package: pip install -e ".[dev]"') from None

    @property
    def _ids(self) -> tuple[str, str, str]:
        agent = self.settings.agent
        return agent.org_id, agent.workspace_id, agent.app_id

    def _call(self, language: str, session: str) -> _Call:
        if session in self._open:
            return self._open[session]
        self.check_reachable()
        self._line.acquire()
        call = _Call(self.settings.name, self._live, self._timeout)
        self._open[session] = call  # before it is picked up, so that it is always hung up
        self._pace.wait("call")
        try:
            _wait(call.pick_up(
                self.settings.agent, self._key, self.settings.languages.get(language),
                self._calls_url,
            ))
        except BaseException:
            self.drop_call(session)
            raise
        return call

    def send_voice(self, clip: Path, language: str, session: str = "") -> Answer:
        return _wait(self._call(language, session).ask(clip))

    def send_text(
        self, text: str, language: str, session: str = "", past: list[tuple[str, str]] = []
    ) -> Answer:
        raise TargetError("A live call takes speech, not text.")

    def interrupt(
        self, first: Path, second: Path, language: str, session: str
    ) -> tuple[Answer, Answer, bool]:
        return _wait(self._call(language, session).interrupt(first, second))

    def hung_up(self, session: str) -> bool:
        return session in self._open and self._open[session].over

    def drop_call(self, session: str) -> None:
        if call := self._open.pop(session, None):
            try:
                _wait(call.hang_up())
            finally:
                self._line.release()

    def end_call(self, session: str) -> list[Action] | None:
        call = self._open.get(session)
        self.drop_call(session)
        return self._record(call.record_id) if call else []

    def _record(self, record_id: str | None) -> list[Action] | None:
        """What the app did in the call. None if the record never came."""
        if not record_id:
            return None
        address = "/".join([self._records_url, *self._ids, "traces", record_id])
        end, before = time.monotonic() + self._live.record_wait_seconds, None
        while True:
            try:
                answer = httpx.get(
                    address, headers={"X-API-Key": self._key}, timeout=15, verify=tls(True)
                )
                now = answer.json() if answer.is_success else None
                if answer.status_code in (400, 401, 403):
                    return None
            except (httpx.HTTPError, ValueError):
                now = None
            # Twice the same: a record that is still being written would hide an action.
            if now is not None and now == before:
                return _actions(now)
            if time.monotonic() > end:
                return None
            before = now
            time.sleep(self._live.record_every_seconds)


def _actions(record: Any) -> list[Action]:
    turns = record.get("turns") if isinstance(record, dict) else None
    return [
        Action(
            name=event["event_type"].removeprefix(TOOL),
            details={"arguments": event.get("input") or {}, "result": event.get("output") or {}},
        )
        for turn in turns or []
        for event in turn.get("events") or []
        if str(event.get("event_type", "")).startswith(TOOL)
    ]
