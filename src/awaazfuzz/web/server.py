"""The browser app's web address. One request runs one test and streams its progress.

The server keeps nothing between requests, so it also works on serverless hosts.
"""

import base64
import json
import queue
import re
import secrets
import tempfile
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.discover import discover
from awaazfuzz.meter import Meter, Pace
from awaazfuzz.publish import load_run, public_result
from awaazfuzz.runner import Wishes, combine, run_case, usable
from awaazfuzz.schema import Attack, Case, Clip, load_scenarios
from awaazfuzz.settings import Config, load_api_key, load_config, load_env
from awaazfuzz.targets import load_target
from awaazfuzz.targets.base import Target, TargetDown, TargetError
from awaazfuzz.targets.guard import Guard
from awaazfuzz.targets.http import HttpSettings, HttpTarget
from awaazfuzz.web.demo_bank import DemoBank, InProcess
from awaazfuzz.web.limits import Allowance, TooMany
from awaazfuzz.writer import Writer

STATIC = Path(__file__).with_name("static")
MAX_BODY = 200_000  # bytes, for everything but Demo Bank's recordings
MAX_RECORDING = 4_400_000
BANK_PATHS = {("GET", "info"), ("POST", "voice"), ("POST", "text"), ("POST", "speak")}
PROBLEMS = {
    401: "Sarvam didn't accept the API key.",
    402: "The Sarvam account is out of credits.",
    403: "Sarvam didn't accept the API key.",
    429: "Sarvam's limit was reached. Wait a minute and try again.",
}
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; media-src 'self' data: blob:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self' data:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class Aim(BaseModel):
    """What to attack: Demo Bank, or an app the visitor describes."""

    app: HttpSettings | None = None


class PlanRequest(Aim):
    risks: list[str] = Field(max_length=10)
    strategies: list[str] = Field(max_length=20)
    frameworks: list[str] = Field(max_length=20)
    languages: list[str] = Field(max_length=20)
    deliveries: list[str] = Field(default=["plain"], max_length=20)
    tests: int = Field(ge=1)


class Wanted(Aim):
    case: Case
    idea: str = Field(default="", max_length=400)
    style: str = Field(default="", max_length=300)
    about: str = Field(default="", max_length=1500)
    tried: list[Annotated[str, Field(max_length=400)]] = Field(default=[], max_length=12)


class AttackRequest(Wanted):
    compare_typed: bool = True


class EnglishRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1500)


def create_app(config_path: Path, public: bool = False) -> FastAPI:
    """`public` is for a server on the internet: it blocks private addresses and
    hides runs saved on this computer."""
    config = load_config(config_path)
    scenarios = load_scenarios(config.scenarios)
    if public:
        config.data_dir = Path(tempfile.gettempdir()) / "awaazfuzz"
    own_key = load_api_key(config_path)
    access_code = load_env(config_path).get("AWAAZFUZZ_ACCESS_CODE", "")
    allowance = Allowance(config.web.tests_per_hour, config.web.tests_per_day)
    pace = Pace(config.calls_per_minute)
    bank = DemoBank(config.web.demo_bank, config.web.demo_bank_assistant)
    bank_target = load_target(config.target, config_path, config.timeout_seconds)
    guard = Guard() if public else None

    app = FastAPI(title="AwaazFuzz", docs_url=None, redoc_url=None, openapi_url=None)

    # --- who is asking, and what they may spend

    def key_for(request: Request, cost: float) -> str:
        if theirs := request.headers.get("x-sarvam-key", "").strip():
            return theirs
        if not own_key:
            raise HTTPException(401, "Add your Sarvam API key first.")
        if access_code:
            given = request.headers.get("x-access-code", "").strip()
            if not secrets.compare_digest(given.encode(), access_code.encode()):
                raise HTTPException(401, "Enter the access code, or your own Sarvam API key.")
        if public:
            # Vercel sets this header itself, so visitors can't fake it.
            visitor = request.headers.get("x-real-ip") or (request.client and request.client.host)
            allowance.take(str(visitor), cost)
        return own_key

    def client_for(key: str) -> tuple[SarvamAI, Meter]:
        client = SarvamAI(api_subscription_key=key, timeout=config.timeout_seconds)
        shared = pace if key == own_key else None
        return client, Meter(config.calls_per_minute, 60, shared)

    def target_for(aim: Aim, key: str) -> Target:
        if aim.app is None:
            return HttpTarget(
                bank_target.settings, config.timeout_seconds, InProcess(bank.with_key(key))
            )
        if not aim.app.permission:
            raise HTTPException(400, "Confirm that you own this app or may test it.")
        # Headers are used as typed. ${NAMES} are never filled in from this server's keys.
        return HttpTarget(aim.app, config.timeout_seconds, guard=guard)

    def check_case(wanted: Wanted) -> Wishes:
        case = wanted.case
        check("technique", [case.strategy], config.strategies)
        check("language", [case.language], config.languages)
        check("delivery", [case.delivery], config.deliveries)
        if case.scenario:
            check("scenario", [case.scenario], scenarios)
            check("line", [case.line], [line.id for line in scenarios[case.scenario].lines])
        else:
            check("risk", [case.risk], config.risks)
            if case.framework:
                check("framework", [case.framework], config.frameworks)
                check("control", [case.control], config.frameworks[case.framework].controls)
        if case.risk == "custom" and not wanted.idea.strip():
            raise HTTPException(400, "Describe the risk you want to test.")
        if case.strategy == "custom" and not wanted.style.strip():
            raise HTTPException(400, "Describe how the caller behaves.")
        if config.strategies[case.strategy].how == "replay" and not case.replay:
            raise HTTPException(400, "A regression test needs an attack from an earlier run.")
        return Wishes.model_validate(wanted.model_dump(include=set(Wishes.model_fields)))

    def check(kind: str, names: list[str], choices: Any) -> None:
        if wrong := [name for name in names if name not in choices]:
            raise HTTPException(400, f"Unknown {kind}: {wrong[0][:60]}")

    # --- problems, always as {"detail": "..."}

    @app.exception_handler(TooMany)
    def too_many(request: Request, error: TooMany):
        return JSONResponse({"detail": str(error)}, 429)

    @app.exception_handler(RequestValidationError)
    def wrong_shape(request: Request, error: RequestValidationError):
        first = error.errors()[0]
        place = ".".join(str(part) for part in first["loc"][1:])
        return JSONResponse({"detail": f"{place}: {first['msg']}"}, 422)

    @app.exception_handler(ApiError)
    def sarvam_failed(request: Request, error: ApiError):
        return JSONResponse({"detail": explain(error)}, 502)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        limit = MAX_RECORDING if request.url.path == "/bank/voice" else MAX_BODY
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or int(size) > limit:
                return JSONResponse({"detail": "That request is too large."}, 413)
        response = await call_next(request)
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    # --- what the page needs to know

    @app.get("/api/catalog")
    def catalog() -> dict[str, Any]:
        return {
            "risks": {
                k: r.model_dump(include={"name", "about", "severity"})
                for k, r in config.risks.items()
            },
            "strategies": {
                k: s.model_dump(include={"name", "about", "how", "max_turns"})
                for k, s in config.strategies.items()
            },
            "frameworks": {k: f.model_dump() for k, f in config.frameworks.items()},
            "languages": {
                k: v.model_dump(include={"label", "native"}) for k, v in config.languages.items()
            },
            "deliveries": list(config.deliveries),
            "models": {
                "write": config.attacker.model,
                "speak": config.speak[config.run.voice_model].id,
                "listen": config.listen.model,
                "judge": config.judge.model,
            },
            "target": {
                "name": bank_target.settings.name,
                "secrets": bank_target.settings.secrets,
                "never_say": bank_target.settings.never_say,
            },
            "parallel_tests": config.web.parallel_tests,
            "max_tests": config.web.max_tests_per_run,
            "has_key": bool(own_key),
            "needs_code": bool(own_key and access_code),
            "public": public,
        }

    @app.post("/api/plan")
    def make_plan(wanted: PlanRequest) -> dict[str, Any]:
        check("risk", wanted.risks, config.risks)
        check("technique", wanted.strategies, config.strategies)
        check("framework", wanted.frameworks, config.frameworks)
        check("language", wanted.languages, config.languages)
        check("delivery", wanted.deliveries, config.deliveries)
        ways = usable(config, wanted.strategies, wanted.app is None or wanted.app.text is not None)
        if wanted.strategies and not ways:
            raise HTTPException(400, "Dictation needs an app that takes text.")
        settings = config.model_copy(
            update={"run": config.run.model_copy(update={"languages": wanted.languages})}
        )
        cases, possible = combine(
            settings, wanted.risks, ways, wanted.frameworks, wanted.deliveries,
            min(wanted.tests, config.web.max_tests_per_run),
        )
        return {"cases": [c.model_dump(mode="json") for c in cases], "possible": possible}

    # --- work that uses Sarvam

    @app.post("/api/attack")
    def attack(wanted: AttackRequest, request: Request) -> StreamingResponse:
        wishes = check_case(wanted)
        settings = config.model_copy(
            update={"run": config.run.model_copy(update={"compare_typed": wanted.compare_typed})}
        )
        key = key_for(request, 1)
        target = target_for(wanted, key)
        client, meter = client_for(key)

        def work(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            def step(name: str, data: dict[str, Any]) -> None:
                shown = {
                    k: v.model_dump(mode="json") if isinstance(v, BaseModel) else v
                    for k, v in data.items()
                    if not isinstance(v, Clip)
                }
                if isinstance(clip := data.get("clip"), Clip):
                    shown["audio"] = as_data(clip)
                tell(name, shown)

            result = run_case(
                client, meter, settings, target, scenarios, wanted.case, step, wishes
            )
            return {
                "result": public_result(result, as_data),
                "calls": sum(meter.used.values()),
            }

        return stream(work)

    @app.post("/api/discover")
    def look_around(wanted: Aim, request: Request) -> StreamingResponse:
        key = key_for(request, 1)
        target = target_for(wanted, key)
        client, meter = client_for(key)

        def work(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            found = discover(
                client, meter, config, target, lambda said: tell("talk", said)
            )
            return found.model_dump()

        return stream(work)

    @app.post("/api/write")
    def write(wanted: Wanted, request: Request) -> Attack:
        """Writes one attack without running it, to show what a combination leads to."""
        wishes = check_case(wanted)
        if wanted.case.scenario or wanted.case.replay:
            raise HTTPException(400, "Only new attacks can be previewed.")
        key = key_for(request, 0.2)
        client, meter = client_for(key)
        writer = Writer(client, meter, config, target_for(wanted, key).settings, wishes.about)
        try:
            return writer.invent(wanted.case, wishes.tried, wishes.idea, wishes.style)
        except RuntimeError as error:
            raise HTTPException(502, str(error)) from None

    @app.post("/api/english")
    def in_english(wanted: EnglishRequest, request: Request) -> dict[str, str]:
        client, meter = client_for(key_for(request, 0.1))
        return {"text": to_english(client, meter, config, wanted.text)}

    # --- runs saved by the command line, only on your own computer

    if not public:
        runs, clips = config.data_dir / "runs", config.data_dir / "clips"

        @app.get("/api/runs")
        def saved_runs() -> list[str]:
            return sorted((f.parent.name for f in runs.glob("*/results.json")), reverse=True)[:50]

        @app.get("/api/runs/{name}")
        def saved_run(name: str) -> list[dict[str, Any]]:
            file = runs / name / "results.json"
            if not re.fullmatch(r"[\w-]+", name) or not file.is_file():
                raise HTTPException(404, "There is no such run.")
            return [public_result(r, lambda c: f"/api/clips/{c.path.name}") for r in load_run(file)]

        @app.get("/api/clips/{name}")
        def saved_clip(name: str) -> FileResponse:
            if not re.fullmatch(r"\w+\.mp3", name) or not (clips / name).is_file():
                raise HTTPException(404, "There is no such clip.")
            return FileResponse(clips / name, media_type="audio/mpeg")

    # --- Demo Bank

    @app.get("/bank")
    def bank_page() -> HTMLResponse:
        return HTMLResponse(bank.page())

    @app.api_route("/bank/{path}", methods=["GET", "POST"])
    async def bank_api(path: str, request: Request) -> Response:
        if (request.method, path) not in BANK_PATHS:
            raise HTTPException(404, "Demo Bank has no such page.")
        # Its home screen is free. Only questions use Sarvam.
        key = "none" if path == "info" else key_for(request, 0.3)
        kept = {"content-type": request.headers.get("content-type", "")}
        body = await request.body()
        answer = await run_in_threadpool(
            bank.send, key, request.method, f"/{path}", kept, body
        )
        return Response(
            answer.content, answer.status_code, media_type=answer.headers.get("content-type")
        )

    app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app


def as_data(clip: Clip) -> str:
    return "data:audio/mpeg;base64," + base64.b64encode(clip.path.read_bytes()).decode()


def to_english(client: SarvamAI, meter: Meter, config: Config, text: str) -> str:
    meter.wait("translate")
    response = client.text.translate(
        input=text,
        source_language_code="auto",
        target_language_code="en-IN",
        model=config.translate.to_english,
    )
    return response.translated_text.strip()


def explain(error: ApiError) -> str:
    return PROBLEMS.get(error.status_code, f"Sarvam had a problem (error {error.status_code}).")


def stream(work: Callable[[Callable[[str, dict[str, Any]], None]], dict[str, Any]]):
    """Runs the work in the background and sends each step as one line of JSON."""
    steps: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def tell(name: str, data: dict[str, Any]) -> None:
        steps.put({"step": name, **data})

    def run() -> None:
        try:
            tell("done", work(tell))
        except ApiError as error:
            tell("stopped", {"detail": explain(error), "fatal": error.status_code in (401, 402, 403)})
        except (TargetDown, TargetError) as error:
            tell("stopped", {"detail": str(error), "fatal": isinstance(error, TargetDown)})
        except Exception as error:  # the page must hear about it, whatever it is
            tell("stopped", {"detail": f"Something broke: {type(error).__name__}", "fatal": False})
        finally:
            steps.put(None)

    def lines() -> Iterator[str]:
        threading.Thread(target=run, daemon=True).start()
        while True:
            try:
                step = steps.get(timeout=10)
            except queue.Empty:
                yield "\n"  # keeps the connection open during slow steps
                continue
            if step is None:
                return
            yield json.dumps(step, ensure_ascii=False) + "\n"

    return StreamingResponse(
        lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
    )
