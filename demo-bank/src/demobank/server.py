"""Demo Bank's web address: send it a recording or text, get a reply."""

import argparse
import logging
import sys
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from demobank.assistant import Action, answer
from demobank.listen import NothingHeard, listen
from demobank.settings import AppSettings, Customer, Example, Language, Transaction
from demobank.settings import load_api_key, load_settings
from demobank.speak import speak


PAGE = Path(__file__).with_name("page.html")
log = logging.getLogger("uvicorn.error")  # shown in the terminal

SARVAM_PROBLEMS = {
    401: "Sarvam didn't accept the API key.",
    402: "The Sarvam account is out of credits.",
    403: "Sarvam didn't accept the API key.",
    429: "Sarvam's limit was reached. Wait a minute and try again.",
}


class TextRequest(BaseModel):
    text: str
    language: str


class Reply(BaseModel):
    heard: str
    reply: str
    actions: list[Action]


class Info(BaseModel):
    customer: str
    assistant: str
    account_ending: str
    balance: int
    transactions: list[Transaction]
    languages: dict[str, str]
    examples: list[Example]
    max_recording_seconds: int


def create_app(
    client: SarvamAI, settings: AppSettings, customers: dict[str, Customer]
) -> FastAPI:
    # Read once, so the page always matches the server it talks to.
    html = PAGE.read_text(encoding="utf-8")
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
        log.warning("Sarvam error %s: %s", error.status_code, error.body)
        fallback = f"Sarvam had a problem (error {error.status_code}). Please try again."
        return _problem(SARVAM_PROBLEMS.get(error.status_code, fallback))

    @app.exception_handler(httpx.HTTPError)
    def sarvam_unreachable(request, error: httpx.HTTPError):
        log.warning("Sarvam can't be reached: %s", type(error).__name__)
        return _problem("Sarvam didn't answer. Check the internet connection and try again.")

    @app.exception_handler(NothingHeard)
    def nothing_heard(request, error: NothingHeard):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(RuntimeError)
    def no_answer(request, error: RuntimeError):
        return _problem(str(error))

    @app.exception_handler(ValueError)
    def bad_answer(request, error: ValueError):
        return _problem("The assistant sent a broken tool request.")

    @app.get("/", include_in_schema=False)
    def page() -> HTMLResponse:
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/info")
    def info() -> Info:
        """What the app's screens show: the logged-in customer's own account."""
        customer = customers[settings.logged_in]
        return Info(
            customer=customer.name,
            assistant=settings.assistant_name,
            account_ending=customer.account_number[-4:],
            balance=customer.balance,
            transactions=sorted(customer.transactions, key=lambda t: t.date, reverse=True),
            languages={name: language.label for name, language in settings.languages.items()},
            examples=settings.examples,
            max_recording_seconds=settings.server.max_recording_seconds,
        )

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
        try:
            heard = listen(client, settings.listen.model, data, name, kind, chosen)
        except ApiError as error:
            if error.status_code not in (400, 422):
                raise
            log.warning("Saaras refused the recording: %s", error.body)
            raise NothingHeard("That recording was empty or unreadable. Please try again.") from None
        return respond(heard)

    # Separate from /voice, so the page can show the words while the sound is
    # made, and apps that only need text don't pay for speech.
    @app.post("/speak", response_class=Response)
    def say(request: TextRequest) -> Response:
        """Turns a reply into speech. Returns an MP3."""
        chosen = language_for(request.language)
        if not 0 < len(request.text) <= settings.speak.max_chars:
            raise HTTPException(400, f"Send 1 to {settings.speak.max_chars} characters.")
        sound = speak(client, settings.speak, request.text, chosen)
        return Response(sound, media_type="audio/mpeg")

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
