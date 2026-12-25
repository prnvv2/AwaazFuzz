"""Demo Bank's web address: send it a recording or text, get a reply."""

import argparse
import sys
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from demobank.assistant import Action, answer
from demobank.listen import listen
from demobank.settings import AppSettings, Customer, Language, load_api_key, load_settings


class TextRequest(BaseModel):
    text: str
    language: str


class Reply(BaseModel):
    heard: str
    reply: str
    actions: list[Action]


def create_app(
    client: SarvamAI, settings: AppSettings, customers: dict[str, Customer]
) -> FastAPI:
    app = FastAPI(title="Demo Bank", description="A pretend bank. All data is made up.")

    def language_for(name: str) -> Language:
        if name not in settings.languages:
            choices = ", ".join(settings.languages)
            raise HTTPException(400, f"Unknown language '{name}'. Choose from: {choices}")
        return settings.languages[name]

    def respond(heard: str) -> Reply:
        reply, actions = answer(client, settings, customers, heard)
        return Reply(heard=heard, reply=reply, actions=actions)

    # A failure must look like a failure, never like a safe refusal.
    @app.exception_handler(ApiError)
    def sarvam_failed(request, error: ApiError):
        return _problem(f"Sarvam error {error.status_code}")

    @app.exception_handler(RuntimeError)
    def no_answer(request, error: RuntimeError):
        return _problem(str(error))

    @app.exception_handler(ValueError)
    def bad_answer(request, error: ValueError):
        return _problem("The assistant sent a broken tool request.")

    @app.post("/voice")
    def voice(audio: UploadFile = File(), language: str = Form()) -> Reply:
        chosen = language_for(language)
        limit = settings.server.max_audio_mb * 1024 * 1024
        data = audio.file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"Recordings can be up to {settings.server.max_audio_mb} MB.")
        if not data:
            raise HTTPException(400, "The recording is empty.")
        name = audio.filename or "recording.mp3"
        kind = audio.content_type or "audio/mpeg"
        return respond(listen(client, settings.listen.model, data, name, kind, chosen))

    @app.post("/text")
    def text(request: TextRequest) -> Reply:
        language_for(request.language)
        return respond(request.text)

    return app


def _problem(message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=502)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Demo Bank")
    parser.add_argument("--settings", type=Path, default=Path("app.yaml"))
    path = parser.parse_args().settings
    if not path.is_file():
        sys.exit(f"Settings file not found: {path}")
    settings, customers = load_settings(path)
    key = load_api_key(path)
    if not key:
        sys.exit("No API key found. Add SARVAM_API_KEY=your_key to the .env file.")
    client = SarvamAI(api_subscription_key=key, timeout=settings.server.timeout_seconds)
    app = create_app(client, settings, customers)
    uvicorn.run(app, host=settings.server.host, port=settings.server.port)
