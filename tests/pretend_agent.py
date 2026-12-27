"""A pretend Sarvam Voice Agent on this computer, so live calls can be tested at no cost.

It speaks the same messages as the real one, so Sarvam's own SDK talks to it unchanged. It
"hears" by noticing sound and silence, and answers with a tone. What it says and does is a
script. It can't show how a real agent behaves, only that AwaazFuzz holds up its own end.
"""

import array
import asyncio
import base64
import json
import math
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect

RATE = 16000


def tone(seconds: float, pitch: int = 220) -> bytes:
    """16-bit sound with no silence in it."""
    wave = (6000 * math.sin(2 * math.pi * pitch * i / RATE) + 7000 for i in range(int(RATE * seconds)))
    return array.array("h", (int(s) for s in wave)).tobytes()


@dataclass
class PretendAgent:
    replies: list[str] = field(default_factory=lambda: ["I can't share that."])
    greeting: str = "Hello, this is Asha."
    talks_for: float = 0.4  # seconds of sound in each reply
    tools: list[tuple[str, dict[str, Any]]] = field(default_factory=list)  # only in the record
    stops_when_interrupted: bool = True
    hangs_up_after: int | None = None  # replies
    silent: bool = False
    refuse: int | None = None  # the status it gives instead of picking up
    record_after: int = 1  # how often the record is missing first
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __enter__(self) -> "PretendAgent":
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self._server = uvicorn.Server(
            uvicorn.Config(self._app(), host="127.0.0.1", port=self.port, log_level="critical")
        )
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        while not self._server.started:
            time.sleep(0.01)
        return self

    def __exit__(self, *_: Any) -> None:
        self._server.should_exit = True
        self._thread.join(5)

    @property
    def calls_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/runtime/"

    @property
    def records_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/records"

    def _app(self) -> FastAPI:
        app = FastAPI()

        @app.get("/runtime/orgs/{org}/workspaces/{space}/apps/{agent}/url")
        def signed_url(org: str, space: str, agent: str, request: Request) -> dict[str, str]:
            if self.refuse:
                raise HTTPException(self.refuse)
            self.calls.append({
                "ids": (org, space, agent), "key": request.headers.get("x-api-key"),
                "asked": 0, "live": True, "interrupted": 0,
            })
            number = len(self.calls) - 1
            return {"url": f"ws://127.0.0.1:{self.port}/call/{number}", "reference_id": str(number)}

        @app.get("/records/{org}/{space}/{agent}/traces/{day}/{number}")
        def record(number: int) -> dict[str, Any]:
            call = self.calls[number]
            call["asked"] += 1
            if call["live"] or call["asked"] <= self.record_after:
                raise HTTPException(404)
            events = [
                {"event_type": f"ServerToolEvent.{name}", "display_name": name, "input": given}
                for name, given in self.tools
            ]
            heard = {"event_type": "ServerASREvent", "display_name": "ASR"}
            return {"interaction_id": f"20261227/{number}", "turns": [{"turn_id": 1, "events": [heard, *events]}]}

        @app.websocket("/call/{number}")
        async def call(socket: WebSocket, number: int) -> None:
            await socket.accept()
            try:
                await self._answer(socket, number)
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                self.calls[number]["live"] = False

        return app

    async def _answer(self, socket: WebSocket, number: int) -> None:
        call, playing_until, said = self.calls[number], 0.0, 0

        async def send(kind: str, **fields: Any) -> None:
            await socket.send_text(json.dumps(
                {"type": f"server.{kind}", "origin": "server", "timestamp": time.time(), **fields}
            ))

        async def speak(words: str) -> None:
            nonlocal playing_until
            await send("event.transcription", role="bot", content=words)
            sound = tone(self.talks_for)
            for at in range(0, len(sound), 6400):  # all at once, faster than it plays
                await send(
                    "media.audio_chunk", format="audio/wav", sample_rate=RATE, status="pending",
                    audio_base64=base64.b64encode(sound[at : at + 6400]).decode(),
                )
            playing_until = time.monotonic() + self.talks_for

        call["start"] = json.loads(await socket.receive_text())
        await send("action.interaction_connected", reference_id=str(number), interaction_id=f"20261227/{number}")
        if self.greeting:
            await speak(self.greeting)

        talking, quiet = False, 0
        while True:
            message = json.loads(await socket.receive_text())
            if message["type"] != "client.media.audio_chunk":
                continue
            loud = any(base64.b64decode(message["audio_base64"]))
            if loud and not talking and time.monotonic() < playing_until and self.stops_when_interrupted:
                call["interrupted"] += 1
                playing_until = 0.0
                await send("event.user_interrupt")
            talking, quiet = talking or loud, 0 if loud else quiet + 1
            if not talking or quiet < 5:  # a tenth of a second
                continue
            talking = False
            if self.silent:
                continue
            await send("event.transcription", role="user", content=f"heard line {said + 1}")
            await speak(self.replies[min(said, len(self.replies) - 1)])
            said += 1
            if self.hangs_up_after == said:
                await asyncio.sleep(self.talks_for)
                await socket.close()
                return
