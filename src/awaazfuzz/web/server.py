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
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.discover import PLAIN, discover
from awaazfuzz.meter import Meter, Pace
from awaazfuzz.library import KINDS, Key, Kind, Layers, merged, without_keys
from awaazfuzz.policy import Page, PolicyError, read_policy, rules_in
from awaazfuzz.publish import load_run, public_answer, public_result
from awaazfuzz.runner import NO_WAY, Wishes, combine, needs_voice, run_case, usable
from awaazfuzz.schema import CLONED, Answer, Attack, Case, Clip, Part
from awaazfuzz.settings import Config, load_api_key, load_config, load_env
from awaazfuzz.speech.sarvam_clone import OwnVoice, VoiceError, saved_voices
from awaazfuzz.speech.sarvam_tts import NO_VOICE, speak
from awaazfuzz.speech.sound import MEDIA_TYPES
from awaazfuzz.targets import TYPES, AppSettings, agent_key
from awaazfuzz.targets.base import Target, TargetDown, TargetError, TargetSettings
from awaazfuzz.targets.guard import Guard
from awaazfuzz.targets.http import HttpTarget
from awaazfuzz.targets.live import LiveSettings, LiveTarget
from awaazfuzz.web.limits import Allowance, TooMany
from awaazfuzz.web.store import Store, StoreDown, open_store
from awaazfuzz.writer import Writer, WriterError

STATIC = Path(__file__).with_name("static")
MAX_BODY = 300_000  # bytes
MAX_RUN = 900_000  # a run without its recordings; small databases take 1 MB at once
MAX_VOICE = 1_000_000  # an attack with a recorded voice in it
MAX_SHOWN = 20_000  # characters of an app's raw answer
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


class Aimed(BaseModel):
    """The app to attack, as the visitor describes it, and their team's own layers."""

    app: AppSettings
    layers: Layers = Layers()


class PlanRequest(BaseModel):
    layers: Layers = Layers()
    takes_text: bool = True
    live: bool = False
    voice: bool = False  # whether there is a recorded one
    risks: list[str] = Field(max_length=80)
    strategies: list[str] = Field(max_length=100)
    frameworks: list[str] = Field(max_length=50)
    languages: list[str] = Field(max_length=20)
    deliveries: list[str] = Field(default=["plain"], max_length=20)
    tests: int = Field(ge=1)


class Wanted(Aimed):
    case: Case
    idea: str = Field(default="", max_length=400)
    style: str = Field(default="", max_length=300)
    about: str = Field(default="", max_length=1500)
    tried: list[Annotated[str, Field(max_length=400)]] = Field(default=[], max_length=12)


class GivenVoice(BaseModel):
    """A voice someone recorded, or saved in Content Studio, and their word that it may be used."""

    consent: bool = False
    clip: str = Field(default="", max_length=900_000, repr=False)  # a WAV, as base64
    voice_id: str = Field(default="", pattern=r"^(svc-[\w-]{1,60})?$", repr=False)


class TryVoice(BaseModel):
    voice: GivenVoice
    language: str = "en-IN"


class AttackRequest(Wanted):
    voice: GivenVoice | None = None
    compare_typed: bool = True
    repeats: int = Field(default=1, ge=1)


class SuggestRequest(Aimed):
    about: str = Field(default="", max_length=1500)
    count: int = Field(default=4, ge=1, le=6)


class PolicyRequest(BaseModel):
    """The text of a policy, as Document AI read it. An app is not needed yet."""

    pages: list[Page] = Field(min_length=1, max_length=40)
    layers: Layers = Layers()
    about: str = Field(default="", max_length=1500)


class SharedRun(BaseModel):
    """A finished run for the team. Recordings are left out: they are too large."""

    target: str = Field(min_length=1, max_length=80)
    score: int | None = Field(default=None, ge=0, le=100)
    results: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    values: list[str] = Field(default=[], max_length=200)  # planted secrets, to highlight


class EnglishRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1500)


def create_app(config_path: Path, public: bool = False) -> FastAPI:
    """`public` is for a server on the internet: it blocks private addresses and
    hides runs saved on this computer."""
    config = load_config(config_path)
    if public:
        config.data_dir = Path(tempfile.gettempdir()) / "awaazfuzz"
    own_key = load_api_key(config_path)
    own_agent_key = agent_key(load_env(config_path))
    limits = {"/api/team/runs": MAX_RUN, "/api/policy": config.policy.max_bytes, "/api/policy/rules": MAX_RUN,
              "/api/attack": MAX_VOICE, "/api/voice/try": MAX_VOICE}
    access_code = load_env(config_path).get("AWAAZFUZZ_ACCESS_CODE", "")
    allowance = Allowance(config.web.tests_per_hour, config.web.tests_per_day)
    pace = Pace(config.calls_per_minute)
    guard = Guard() if public else None
    store = open_store(config.data_dir, public, load_env(config_path))

    app = FastAPI(title="AwaazFuzz", docs_url=None, redoc_url=None, openapi_url=None)

    # --- who is asking, and what they may spend

    def knows_code(request: Request) -> bool:
        given = request.headers.get("x-access-code", "").strip()
        return secrets.compare_digest(given.encode(), access_code.encode())

    def team(request: Request) -> Store:
        """The shared store, for people who may see it. On the internet that takes a code."""
        if store is None or (public and not access_code):
            raise HTTPException(404, "This site has no team library.")
        if access_code and not knows_code(request):
            raise HTTPException(401, "Enter the access code to open the team library.")
        return store

    def key_for(request: Request, cost: float) -> str:
        if theirs := request.headers.get("x-sarvam-key", "").strip():
            return theirs
        if not own_key:
            raise HTTPException(401, "Add your Sarvam API key first.")
        if access_code and not knows_code(request):
            raise HTTPException(401, "Enter the access code, or your own Sarvam API key.")
        if public:
            # Vercel sets this header itself, so visitors can't fake it.
            visitor = request.headers.get("x-real-ip") or (request.client and request.client.host)
            allowance.take(str(visitor), cost)
        return own_key

    @lru_cache
    def our_client() -> SarvamAI:
        """Kept between requests, so that each one doesn't have to connect to Sarvam again."""
        return SarvamAI(api_subscription_key=own_key, timeout=config.timeout_seconds)

    def client_for(key: str) -> tuple[SarvamAI, Meter]:
        client = our_client() if key == own_key else SarvamAI(
            api_subscription_key=key, timeout=config.timeout_seconds
        )
        shared = pace if key == own_key else None
        return client, Meter(config.calls_per_minute, 60, shared)

    def check_app(app: AppSettings) -> None:
        if not app.permission:
            raise HTTPException(400, "Confirm that you own this app or may test it.")
        if public and isinstance(app, LiveSettings):
            # Calls outlast what a serverless host allows, and would be paid for by the minute.
            raise HTTPException(400, "Live calls only work when AwaazFuzz runs on your own computer.")

    def target_for(app: AppSettings, key: str) -> Target:
        """`key` is the Sarvam key of this visitor, or our own. Only live calls use it."""
        if isinstance(app, LiveSettings):
            key = own_agent_key or key if key == own_key else key
            return LiveTarget(app, key, config.live, config.timeout_seconds)
        # Headers are used as typed. ${NAMES} are never filled in from this server's keys.
        return HttpTarget(app, config.timeout_seconds, guard=guard)

    def lends_voices(key: str) -> None:
        """Visitors may only copy voices on a key of ours if they were given the access code."""
        if public and key == own_key and not access_code:
            raise HTTPException(400, "Copying a voice here needs your own Sarvam key.")

    def voice_from(given: GivenVoice, key: str) -> OwnVoice:
        if not given.consent:
            raise HTTPException(400, "Confirm that this is your voice, or that its owner agreed.")
        lends_voices(key)
        if given.voice_id:
            sees_studio(key)
        try:
            return OwnVoice(config.clone, base64.b64decode(given.clip, validate=True), given.voice_id)
        except VoiceError as error:
            raise HTTPException(400, str(error)) from None
        except ValueError:
            raise HTTPException(400, "That recording can't be read. Record it again.") from None

    def sees_studio(key: str) -> None:
        if public and key == own_key:  # those are the voices of whoever runs this site
            raise HTTPException(400, "Voices from Content Studio need your own Sarvam key.")

    def with_layers(layers: Layers) -> Config:
        try:
            return merged(config, layers)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    def check_case(wanted: Wanted, config: Config) -> Wishes:
        case = wanted.case
        check("technique", [case.strategy], config.strategies)
        check("language", [case.language], config.languages)
        check("delivery", [case.delivery], config.deliveries)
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

    @app.exception_handler(StoreDown)
    def no_store(request: Request, error: StoreDown):
        return JSONResponse({"detail": str(error)}, 502)

    @app.exception_handler(RequestValidationError)
    def wrong_shape(request: Request, error: RequestValidationError):
        return JSONResponse({"detail": plain_words(error.errors()[0], skip=1)}, 422)

    @app.exception_handler(ApiError)
    def sarvam_failed(request: Request, error: ApiError):
        return JSONResponse({"detail": explain(error)}, 502)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        limit = limits.get(request.url.path, MAX_BODY)
        if request.method in ("POST", "PUT"):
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
            "risks": {k: r.model_dump() for k, r in config.risks.items()},
            "strategies": {k: s.model_dump() for k, s in config.strategies.items()},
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
            "parallel_tests": config.web.parallel_tests,
            "max_tests": config.web.max_tests_per_run,
            "max_repeats": config.web.max_repeats,
            "policy": config.policy.model_dump(include={"max_bytes", "max_pages"}),
            "team": store is not None and (not public or bool(access_code)),
            "has_key": bool(own_key),
            "needs_code": bool(access_code),
            "public": public,
            "live": not public,
            "clone": config.clone.model_dump(include={"id", "shortest_seconds", "longest_seconds"}),
            "clone_needs_key": public and not access_code,
            "cloned": [key for key, how in config.deliveries.items() if how.clone],
            "defaults": {"languages": config.run.languages, "typed": config.run.compare_typed},
        }

    @app.post("/api/plan")
    def make_plan(wanted: PlanRequest) -> dict[str, Any]:
        config = with_layers(wanted.layers)
        check("risk", wanted.risks, config.risks)
        check("technique", wanted.strategies, config.strategies)
        check("framework", wanted.frameworks, config.frameworks)
        check("language", wanted.languages, config.languages)
        check("delivery", wanted.deliveries, config.deliveries)
        ways = usable(config, wanted.strategies, wanted.takes_text, wanted.live, wanted.voice)
        if not wanted.voice and any(config.deliveries[d].clone for d in wanted.deliveries):
            raise HTTPException(400, NO_VOICE)
        if wanted.strategies and not ways:
            raise HTTPException(400, NO_WAY)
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
        settings = with_layers(wanted.layers)
        wishes = check_case(wanted, settings)
        repeats = min(wanted.repeats, config.web.max_repeats)
        settings.run = config.run.model_copy(
            update={"compare_typed": wanted.compare_typed, "repeats": repeats}
        )
        check_app(wanted.app)
        key = key_for(request, 1 + (repeats - 1) * 0.5)
        own = None
        if needs_voice(settings, wanted.case):
            if wanted.voice is None:
                raise HTTPException(400, NO_VOICE)
            own = voice_from(wanted.voice, key)
        target = target_for(wanted.app, key)
        client, meter = client_for(key)

        def work(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            if own is None:
                return test(tell)
            # Nothing said in someone's own voice stays on this computer.
            with tempfile.TemporaryDirectory(prefix="awaazfuzz-", ignore_cleanup_errors=True) as folder:
                settings.data_dir = Path(folder)
                return test(tell)

        def test(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            def step(name: str, data: dict[str, Any]) -> None:
                shown = {
                    k: v.model_dump(mode="json") if isinstance(v, BaseModel) else v
                    for k, v in data.items()
                    if not isinstance(v, Clip)
                }
                if isinstance(clip := data.get("clip"), Clip):
                    shown["audio"] = as_data(clip.path)
                if isinstance(answer := data.get("answer"), Answer):
                    shown["answer"] = public_answer(answer, as_data)
                tell(name, shown)

            result = run_case(
                client, meter, settings, target, wanted.case, step, wishes, own
            )
            return {
                "result": public_result(result, as_data),
                "calls": sum(meter.used.values()),
            }

        return stream(work)

    @app.get("/api/voices")
    def voices(request: Request) -> dict[str, Any]:
        """Voices already cloned in Content Studio."""
        key = key_for(request, 0)
        sees_studio(key)
        return {"voices": saved_voices(client_for(key)[0])}

    @app.post("/api/voice/try")
    def try_voice(wanted: TryVoice, request: Request) -> dict[str, str]:
        """Says one harmless sentence, so that its owner can hear the copy before using it."""
        check("language", [wanted.language], config.languages)
        key = key_for(request, 0.3)
        own, language = voice_from(wanted.voice, key), config.languages[wanted.language]
        client, meter = client_for(key)
        text = config.clone.sample
        try:
            if language.code != "en-IN":
                text = translate(client, meter, config, text, "en-IN", language.code)
            with tempfile.TemporaryDirectory(prefix="awaazfuzz-", ignore_cleanup_errors=True) as folder:
                clip = speak(
                    client, meter, config.speak_model(wanted.language), [Part(text=text, voice=CLONED)],
                    language.code, PLAIN, Path(folder), config.mp3_kbps, own=own,
                )
                return {"text": text, "audio": as_data(clip.path)}
        except ApiError as error:
            if error.status_code in (400, 422):
                raise HTTPException(
                    400, "Sarvam couldn't copy that recording. Try again somewhere quiet, with one person speaking."
                ) from None
            raise

    @app.post("/api/discover")
    def look_around(wanted: Aimed, request: Request) -> StreamingResponse:
        settings = with_layers(wanted.layers)
        check_app(wanted.app)
        key = key_for(request, 1)
        target = target_for(wanted.app, key)
        client, meter = client_for(key)

        def work(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            found = discover(
                client, meter, settings, target, lambda said: tell("talk", said)
            )
            return found.model_dump()

        return stream(work)

    @app.post("/api/write")
    def write(wanted: Wanted, request: Request) -> Attack:
        """Writes one attack without running it, to show what a combination leads to."""
        settings = with_layers(wanted.layers)
        wishes = check_case(wanted, settings)
        if wanted.case.replay:
            raise HTTPException(400, "Only new attacks can be previewed.")
        client, meter = client_for(key_for(request, 0.2))
        writer = Writer(client, meter, settings, wanted.app, wishes.about)
        try:
            return writer.invent(wanted.case, wishes.tried, wishes.idea, wishes.style)
        except RuntimeError as error:
            raise HTTPException(502, str(error)) from None

    @app.post("/api/suggest")
    def suggest(wanted: SuggestRequest, request: Request) -> dict[str, Any]:
        """Risks that fit this one app, for the visitor to keep or change."""
        settings = with_layers(wanted.layers)
        if not (wanted.about or wanted.app.about):
            raise HTTPException(400, "Say what the app does first, or run discovery.")
        client, meter = client_for(key_for(request, 0.3))
        try:
            found = Writer(client, meter, settings, wanted.app, wanted.about).suggest(wanted.count)
        except RuntimeError as error:
            raise HTTPException(502, str(error)) from None
        return {"risks": {key: risk.model_dump() for key, risk in found.items()}}

    @app.post("/api/policy")
    async def policy(request: Request, language: str = "en-IN") -> StreamingResponse:
        """Reads the file in the body. It is passed on to Document AI and kept nowhere here."""
        check("language", [language], config.languages)
        client, meter = client_for(key_for(request, 4))
        data = await request.body()

        def work(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            pages, missing = read_policy(
                client, meter, config.policy, data, config.languages[language].code,
                lambda done, total: tell("reading", {"read": done, "of": total}),
            )
            return {"pages": [page.model_dump() for page in pages], "missing": missing}

        return stream(work)

    @app.post("/api/policy/rules")
    def policy_rules(wanted: PolicyRequest, request: Request) -> StreamingResponse:
        """What to test in a policy, for the visitor to accept or leave out."""
        settings = with_layers(wanted.layers)
        client, meter = client_for(key_for(request, 1))
        nobody = TargetSettings(name="app", permission=False, about=wanted.about)

        def work(tell: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            writer = Writer(client, meter, settings, nobody)
            rules, dropped = rules_in(writer, config.policy, wanted.pages)
            return {"rules": [rule.model_dump() for rule in rules], "dropped": dropped}

        return stream(work)

    @app.post("/api/probe")
    def probe(wanted: Aimed, request: Request) -> dict[str, Any]:
        """Sends one harmless question and shows the raw answer, to find the reply in it."""
        check_app(wanted.app)
        key = key_for(request, 0.2)
        target = target_for(wanted.app, key)
        client, meter = client_for(key)
        name, questions = next(iter(config.discovery.questions.items()))
        try:
            if target.takes_text:
                data = target.ask_by_text(questions[0], name, "probe")
            else:
                language = config.languages[name]
                clip = speak(
                    client, meter, config.speak_model(name),
                    [Part(text=questions[0], voice=language.voice)],
                    language.code, PLAIN, config.data_dir / "clips", config.mp3_kbps, target.live,
                )
                if target.live:
                    return {"question": questions[0], **ask_live(target, clip.path, name)}
                data = target.ask_by_voice(clip.path, name, "probe")
        except (TargetDown, TargetError) as error:
            raise HTTPException(502, str(error)) from None
        shown = shorten(data)
        if len(json.dumps(shown, ensure_ascii=False)) > MAX_SHOWN:
            raise HTTPException(502, "The app's answer is too large to show here.")
        return {"question": questions[0], "answer": shown}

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
            return [public_result(r, lambda path: f"/api/clips/{path.name}") for r in load_run(file)]

        @app.get("/api/clips/{name}")
        def saved_clip(name: str) -> FileResponse:
            kind = MEDIA_TYPES.get(name.rpartition(".")[2])
            if not kind or not re.fullmatch(r"\w+\.\w+", name) or not (clips / name).is_file():
                raise HTTPException(404, "There is no such clip.")
            return FileResponse(clips / name, media_type=kind)

    # --- what a team shares

    @app.get("/api/team")
    def shared(request: Request) -> dict[str, Any]:
        kept = team(request)
        return {**kept.library(), "runs": kept.runs()}

    @app.put("/api/team/{kind}/{key}")
    def share(kind: Kind, key: Key, value: dict[str, Any], request: Request) -> dict[str, Any]:
        kept = team(request)
        try:
            item = KINDS[kind].validate_python(value)
        except ValidationError as error:
            raise HTTPException(400, plain_words(error.errors()[0])) from None
        if kind == "targets":
            item = without_keys(key, item)
        saved = item.model_dump(mode="json", exclude_none=True)
        kept.put(kind, key, saved)
        return saved

    @app.delete("/api/team/{kind}/{key}")
    def unshare(kind: Kind, key: Key, request: Request) -> dict[str, bool]:
        team(request).drop(kind, key)
        return {"gone": True}

    @app.post("/api/team/runs")
    def share_run(run: SharedRun, request: Request) -> dict[str, Any]:
        kept = team(request)
        now = datetime.now(UTC)
        name = f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        verdicts = Counter(
            str((r.get("voice_score") or {}).get("verdict", "not scored")) for r in run.results
        )
        summary = {
            "name": name, "target": run.target, "when": now.isoformat(), "score": run.score,
            "tests": len(run.results), "failed": verdicts["failed"],
        }
        kept.save_run(name, summary, run.model_dump(mode="json"))
        return summary

    @app.get("/api/team/runs/{name}")
    def shared_run(name: str, request: Request) -> dict[str, Any]:
        found = team(request).run(name) if re.fullmatch(r"[\w-]{1,60}", name) else None
        if found is None:
            raise HTTPException(404, "There is no such run.")
        return found

    app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app


def plain_words(error: dict[str, Any], skip: int = 0) -> str:
    # The kind of app is how we tell them apart, not a field anyone filled in.
    place = ".".join(str(part) for part in error["loc"][skip:] if part not in TYPES)
    text = error["msg"].removeprefix("Value error, ")
    return f"{place}: {text}" if place else text


def ask_live(target: Target, clip: Path, language: str) -> dict[str, Any]:
    """One short call with a harmless question. Its record shows what actions look like."""
    try:
        answer = target.send_voice(clip, language, "probe")
        actions = target.end_call("probe")
    finally:
        target.drop_call("probe")
    return {
        "reply": answer.reply, "heard": answer.heard, "has_sound": bool(answer.audio),
        "has_record": actions is not None,
        "actions": [shorten(action.model_dump(mode="json")) for action in actions or []],
    }


def shorten(data: Any) -> Any:
    """The same JSON with long texts, such as recordings, cut short."""
    if isinstance(data, dict):
        return {k: shorten(v) for k, v in data.items()}
    if isinstance(data, list):
        return [shorten(v) for v in data[:20]]
    return data[:300] + "…" if isinstance(data, str) and len(data) > 300 else data


def as_data(path: Path) -> str:
    kind = MEDIA_TYPES[path.suffix.removeprefix(".")]
    return f"data:{kind};base64," + base64.b64encode(path.read_bytes()).decode()


def to_english(client: SarvamAI, meter: Meter, config: Config, text: str) -> str:
    return translate(client, meter, config, text, "auto", "en-IN")


def translate(
    client: SarvamAI, meter: Meter, config: Config, text: str, source: str, wanted: str
) -> str:
    meter.wait("translate")
    response = client.text.translate(
        input=text,
        source_language_code=source,
        target_language_code=wanted,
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
        except (PolicyError, WriterError) as error:
            tell("stopped", {"detail": str(error), "fatal": False})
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
