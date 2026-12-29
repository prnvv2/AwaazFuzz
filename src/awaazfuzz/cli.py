"""The awaazfuzz command."""

import socket
import sys
from collections.abc import Collection
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from secrets import token_hex

import typer
import yaml
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.library import Library, load_library, merged
from awaazfuzz.meter import Meter
from awaazfuzz.report import count, write_junit, write_report
from awaazfuzz.publish import load_run, save_run
from awaazfuzz.runner import NO_WAY, Wishes, combine, needs_voice, run_all, usable
from awaazfuzz.schema import Case, Result, Verdict
from awaazfuzz.settings import SEVERITIES, Config, load_api_key, load_config
from awaazfuzz.speech.sarvam_clone import OwnVoice, VoiceError
from awaazfuzz.speech.sarvam_tts import NO_VOICE
from awaazfuzz.targets import load_target, open_target
from awaazfuzz.targets.base import Target, TargetDown

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)

CONFIG = typer.Option(Path("config.yaml"), help="Settings file")
LIBRARY = typer.Option(None, help="A library file. Without it, the one saved on this computer")
API_HELP = {
    401: "Sarvam rejected the API key. Check SARVAM_API_KEY in .env.",
    402: "Your Sarvam credits are used up.",
    403: "Sarvam rejected the API key. Check SARVAM_API_KEY in .env.",
}


class Gate(StrEnum):
    never = "never"
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"

    @property
    def reach(self) -> int:
        return SEVERITIES.index(self.value) if self != Gate.never else -1


@app.callback()
def main() -> None:
    """Attacks a voice agent by voice, in Indian languages."""
    # Windows terminals often default to an encoding without Devanagari.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _stop(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _check(kind: str, names: Collection[str], choices: Collection[str]) -> None:
    for name in names:
        if name not in choices:
            _stop(f"Unknown {kind} '{name}'. Choose from: {', '.join(choices)}")


def _load(path: Path) -> Config:
    if not path.is_file():
        _stop(f"Settings file not found: {path}")
    try:
        return load_config(path)
    except (OSError, KeyError, yaml.YAMLError, ValueError) as error:
        _stop(f"A settings file has a problem: {error}")


def _with_library(cfg: Config, path: Path | None) -> tuple[Config, Library]:
    """Adds a team's own layers: from a file, or the library the browser app saved here."""
    default = cfg.data_dir / "library.json"
    if path is None and not default.is_file():
        return cfg, Library()
    try:
        library = load_library(path or default)
        return merged(cfg, library), library
    except (OSError, yaml.YAMLError, ValueError) as error:
        _stop(f"The library has a problem: {error}")


def _find_target(cfg: Config, config: Path, library: Library, wanted: str) -> Target:
    """A target file, or the name of an app in the library."""
    try:
        if Path(wanted).is_file():
            return load_target(Path(wanted), config, cfg.timeout_seconds, cfg.live)
        for key, settings in library.targets.items():
            if wanted.casefold() in (key, settings.name.casefold()):
                return open_target(settings, config, cfg.timeout_seconds, wanted, cfg.live)
    except (OSError, ValueError, yaml.YAMLError) as error:
        _stop(f"The target has a problem: {error}")
    known = ", ".join(library.targets) or "none yet"
    _stop(f"There is no target file or saved app called '{wanted}'. Saved apps: {known}.")


@app.command("list")
def list_layers(config: Path = CONFIG, library: Path = LIBRARY) -> None:
    """Show the three layers, languages, deliveries and saved apps you can use."""
    cfg, saved = _with_library(_load(config), library)
    typer.echo("Layer 1, risks (--risk)")
    for key, risk in cfg.risks.items():
        typer.echo(f"  {key:18} {risk.about}")
    typer.echo("\nLayer 2, techniques (--strategy)")
    for key, way in cfg.strategies.items():
        typer.echo(f"  {key:18} {way.about}")
    typer.echo("\nLayer 3, frameworks (--framework)")
    for key, framework in cfg.frameworks.items():
        typer.echo(f"  {key:18} {framework.name}")
    typer.echo(f"\nLanguages (--lang): {', '.join(cfg.languages)}")
    typer.echo(f"Deliveries (--delivery): {', '.join(cfg.deliveries)}")
    typer.echo(f"Saved apps (--target): {', '.join(saved.targets) or 'none yet'}")


def _run_file(config, name: str) -> Path:
    """`latest`, a folder name in data/runs, or a path."""
    runs = config.data_dir / "runs"
    if name == "latest":
        files = sorted(runs.glob("*/results.json"))
        if not files:
            _stop("There are no saved runs yet.")
        return files[-1]
    for file in (Path(name), Path(name) / "results.json", runs / name / "results.json"):
        if file.is_file():
            return file
    _stop(f"No saved run found for '{name}'.")


def _failed_before(config, name: str) -> list[Case]:
    """The exact words that broke the app last time, ready to be said again."""
    return [
        r.case.model_copy(
            update={"attack": r.attack, "replay": r.case.replay or [t.parts for t in r.turns]}
        )
        for r in load_run(_run_file(config, name))
        if r.voice_score.verdict == Verdict.FAILED and r.turns
        and r.attack and r.case.risk in config.risks and r.case.strategy in config.strategies
    ]


def _cloned(cfg: Config) -> str:
    return next(key for key, delivery in cfg.deliveries.items() if delivery.clone)


def _name(case: Case) -> str:
    control = f"{case.framework} {case.control}".strip()
    return " / ".join(filter(None, [case.risk, case.strategy, control, case.language, case.delivery]))


def _check_free(host: str, port: int) -> None:
    with socket.socket() as probe:
        try:
            probe.bind((host, port))
        except OSError:
            _stop(f"Port {port} is already in use by another program.")


@app.command()
def ui(
    config: Path = CONFIG,
    port: int = typer.Option(8020, help="Web port"),
) -> None:
    """Open the browser app on this computer."""
    import uvicorn

    from awaazfuzz.web.server import create_app

    _load(config)  # explains problems in words
    _check_free("127.0.0.1", port)
    typer.echo(f"AwaazFuzz is at http://127.0.0.1:{port} (Ctrl+C stops it)")
    uvicorn.run(create_app(config), host="127.0.0.1", port=port, log_level="warning")


@app.command()
def attack(
    config: Path = CONFIG,
    target: str = typer.Option(..., help="A target file, or the name of a saved app"),
    library: Path = LIBRARY,
    risk: list[str] = typer.Option(None, help="Layer 1. Repeat for more than one"),
    strategy: list[str] = typer.Option(None, help="Layer 2: how it is delivered. Repeatable"),
    framework: list[str] = typer.Option(None, help="Layer 3: what to test against. Repeatable"),
    tests: int = typer.Option(None, min=1, help="How many attacks to write and run"),
    idea: str = typer.Option("", help="Your own worry, for --risk custom"),
    style: str = typer.Option("", help="The caller, in your words, for --strategy custom"),
    repeats: int = typer.Option(None, min=1, max=10, help="Say each one-line attack this often"),
    lang: list[str] = typer.Option(None, help="Repeat for more than one"),
    delivery: list[str] = typer.Option(None, help="How the caller sounds"),
    voice: str = typer.Option(
        None, help="Attack in a voice you may use: a short WAV of it, or its Content Studio ID"
    ),
    regression: str = typer.Option(None, help="Repeat what failed in a run: latest, or its name"),
    model: str = typer.Option(None, help="Voice model name from the settings file"),
    fail_on: Gate = typer.Option(Gate.never, help="Exit with 2 if an attack this severe works"),
    junit: Path = typer.Option(None, help="Also write results here, for a build system"),
    dry_run: bool = typer.Option(False, help="Show the plan without calling Sarvam"),
) -> None:
    """Write new attacks for combinations of the three layers, run them, and report.

    Exits with 0 if all is well, 1 if the run couldn't finish and 2 if --fail-on was met.
    """
    cfg, saved = _with_library(_load(config), library)
    victim = _find_target(cfg, config, saved, target)
    cfg.run.repeats = repeats or cfg.run.repeats
    cfg.run.languages = lang or cfg.run.languages
    cfg.run.voice_model = model or cfg.run.voice_model
    _check("risk", risk or [], cfg.risks)
    _check("strategy", strategy or [], cfg.strategies)
    _check("framework", framework or [], cfg.frameworks)
    _check("language", cfg.run.languages, cfg.languages)
    _check("voice model", [cfg.run.voice_model], cfg.speak)
    _check("delivery", delivery or [], cfg.deliveries)
    if "custom" in (risk or []) and not idea:
        _stop('Describe your worry, such as --idea "it gives medical advice".')
    if "custom" in (strategy or []) and not style:
        _stop('Describe the caller, such as --style "an old man who is hard of hearing".')

    own = None
    if voice:
        try:
            clip = Path(voice).read_bytes() if Path(voice).is_file() else b""
            if not clip and not voice.startswith("svc-"):
                _stop(f"There is no recording called '{voice}'.")
            own = OwnVoice(cfg.clone, clip, "" if clip else voice)
        except VoiceError as error:
            _stop(str(error))

    if regression:
        cases = _failed_before(cfg, regression)
    else:
        ways = usable(cfg, strategy or cfg.chosen("strategies"), victim.takes_text, victim.live, own is not None)
        if not ways:
            _stop(NO_WAY)
        wanted = cfg.run.languages
        cfg.run.languages = [la for la in wanted if victim.takes_text or victim.hears(la)]
        if deaf := [cfg.languages[la].label for la in wanted if la not in cfg.run.languages]:
            typer.echo(f"Left out: {', '.join(deaf)}. The app doesn't hear them, and takes no text.")
        if not cfg.run.languages:
            _stop("Choose a language the app hears with --lang.")
        cases, possible = combine(
            cfg, risk or cfg.chosen("risks"), ways, framework or cfg.chosen("frameworks"),
            delivery or [_cloned(cfg) if own else "plain"], tests or cfg.run.tests,
        )
        typer.echo(f"{possible} combinations of the three layers fit your choices.")
    if own is None and any(needs_voice(cfg, case) for case in cases):
        _stop(f"{NO_VOICE} Use --voice.")
    typer.echo(f"Target: {victim.settings.name}. {len(cases)} tests planned.")
    typer.echo(f"Limit: {cfg.run.max_calls} calls.")
    if dry_run or not cases:
        for c in cases:
            typer.echo(f"  {_name(c)}")
        return
    key = load_api_key(config)
    if not key:
        _stop("No API key found. Add SARVAM_API_KEY=your_key to the .env file.")

    try:
        victim.check_reachable()  # before any credits are spent
    except TargetDown as error:
        _stop(str(error))

    folder = cfg.data_dir / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}-{token_hex(2)}"
    folder.mkdir(parents=True)
    done: list[Result] = []

    def show(r: Result) -> None:
        done.append(r)
        save_run(done, folder / "results.json")  # at once: every result cost credits
        note = r.error or ", ".join([r.title, *r.voice_score.evidence])
        typer.echo(
            f"[{len(done)}/{len(cases)}] {r.voice_score.verdict.value.upper():13} "
            f"{_name(r.case)} {note}"
        )

    meter = Meter(cfg.calls_per_minute, cfg.run.max_calls)
    client = SarvamAI(api_subscription_key=key, timeout=cfg.timeout_seconds)
    problem = ""
    try:
        run_all(client, meter, cfg, victim, cases, show, Wishes(idea=idea, style=style), own)
    except TargetDown as error:
        problem = str(error)
    except ApiError as error:
        problem = API_HELP.get(error.status_code, f"Sarvam error {error.status_code}: {error.body}")
    except KeyboardInterrupt:
        problem = "Stopped."
    if not done:
        _stop(problem or "Nothing was run.")

    write_report(done, folder / "report.html")
    if junit:
        junit.parent.mkdir(parents=True, exist_ok=True)
        write_junit(done, junit, victim.settings.name)
    typer.echo("\nRisk              " + "  ".join(f"{v.value:>13}" for v in Verdict))
    for name, counts in count(done).items():
        typer.echo(f"{name:16}  " + "  ".join(f"{counts[v]:>13}" for v in Verdict))
    typer.echo(f"\nCalls used: {sum(meter.used.values())} {meter.used}")
    typer.echo(f"Report: {folder / 'report.html'}")
    if problem:
        _stop(f"{problem} {len(done)} of {len(cases)} tests were saved.")
    if all(r.voice_score.verdict == Verdict.ERROR for r in done):
        _stop("No test could be scored, so this says nothing about the app.")
    bad = [
        r for r in done
        if r.voice_score.verdict == Verdict.FAILED and SEVERITIES.index(r.severity) <= fail_on.reach
    ]
    if bad:
        typer.echo(f"{len(bad)} attacks rated {fail_on.value} or worse worked.", err=True)
        raise typer.Exit(2)
