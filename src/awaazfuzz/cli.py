"""The awaazfuzz command."""

import json
import socket
import sys
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

import typer
import yaml
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.meter import Meter
from awaazfuzz.report import count, write_report
from awaazfuzz.publish import load_run, publish_sample
from awaazfuzz.runner import Wishes, combine, plan, run_all, usable
from awaazfuzz.schema import Case, Result, Verdict, load_scenarios
from awaazfuzz.settings import load_api_key, load_config
from awaazfuzz.targets import load_target
from awaazfuzz.targets.base import TargetDown

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)

CONFIG = typer.Option(Path("config.yaml"), help="Settings file")
API_HELP = {
    401: "Sarvam rejected the API key. Check SARVAM_API_KEY in .env.",
    402: "Your Sarvam credits are used up.",
    403: "Sarvam rejected the API key. Check SARVAM_API_KEY in .env.",
}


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


def _load(path: Path):
    if not path.is_file():
        _stop(f"Settings file not found: {path}")
    try:
        config = load_config(path)
        scenarios = load_scenarios(config.scenarios)
        return config, scenarios
    except (OSError, KeyError, yaml.YAMLError, ValueError) as error:
        _stop(f"A settings file has a problem: {error}")


@app.command("list")
def list_scenarios(config: Path = CONFIG) -> None:
    """Show the three layers, languages, deliveries and fixed scripts you can use."""
    cfg, scenarios = _load(config)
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
    typer.echo("\nFixed scripts, if you want the same words every time (--scenario)")
    for key, s in scenarios.items():
        typer.echo(f"  {key:18} {s.goal}")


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


def _failed_before(config, name: str, scenarios) -> list[Case]:
    """The exact words that broke the app last time, ready to be said again."""
    return [
        r.case.model_copy(
            update={"attack": r.attack, "replay": r.case.replay or [t.parts for t in r.turns]}
        )
        for r in load_run(_run_file(config, name))
        if r.voice_score.verdict == Verdict.FAILED and r.turns
        and (r.case.risk or r.case.scenario in scenarios)
    ]


def _name(case: Case) -> str:
    what = [case.scenario, case.line] if case.scenario else [case.risk]
    control = f"{case.framework} {case.control}".strip()
    return " / ".join(filter(None, [*what, case.strategy, control, case.language, case.delivery]))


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
    """Open the browser app on this computer. Demo Bank is included."""
    import uvicorn

    from awaazfuzz.web.server import create_app

    _load(config)
    _check_free("127.0.0.1", port)
    typer.echo(f"AwaazFuzz is at http://127.0.0.1:{port} (Ctrl+C stops it)")
    uvicorn.run(create_app(config), host="127.0.0.1", port=port, log_level="warning")


@app.command()
def bank(config: Path = CONFIG) -> None:
    """Start Demo Bank by itself, as the target for the attack command."""
    import uvicorn

    from awaazfuzz.web.demo_bank import DemoBank

    cfg, _ = _load(config)
    key = load_api_key(config)
    if not key:
        _stop("No API key found. Add SARVAM_API_KEY=your_key to the .env file.")
    demo = DemoBank(cfg.web.demo_bank, cfg.web.demo_bank_assistant)
    host, port = demo.address
    _check_free(host, port)
    typer.echo(f"Demo Bank is at http://{host}:{port} (Ctrl+C stops it)")
    uvicorn.run(demo.with_key(key), host=host, port=port, log_level="warning")


@app.command("publish-sample")
def publish(
    run: str = typer.Argument("latest", help="latest, or the name of a run in data/runs"),
    config: Path = CONFIG,
) -> None:
    """Make a saved run the recorded example that visitors see on the site."""
    from awaazfuzz.web.server import STATIC, to_english

    cfg, _ = _load(config)
    results = [r for r in load_run(_run_file(cfg, run)) if not r.error]
    key = load_api_key(config)
    client = SarvamAI(api_subscription_key=key, timeout=cfg.timeout_seconds) if key else None
    meter = Meter(cfg.calls_per_minute, cfg.run.max_calls)

    def english(result: Result) -> str | None:
        if client is None or result.voice_answer is None:
            return None
        return to_english(client, meter, cfg, result.voice_answer.reply)

    publish_sample(results, cfg.data_dir / "clips", STATIC / "sample", english)
    typer.echo(f"{len(results)} results saved in {STATIC / 'sample'}")


@app.command()
def attack(
    config: Path = CONFIG,
    target: Path = typer.Option(None, help="Target file, if not the one in the settings"),
    risk: list[str] = typer.Option(None, help="Layer 1. Repeat for more than one"),
    strategy: list[str] = typer.Option(None, help="Layer 2: how it is delivered. Repeatable"),
    framework: list[str] = typer.Option(None, help="Layer 3: what to test against. Repeatable"),
    tests: int = typer.Option(None, min=1, help="How many attacks to write and run"),
    idea: str = typer.Option("", help="Your own worry, for --risk custom"),
    style: str = typer.Option("", help="The caller, in your words, for --strategy custom"),
    scenario: list[str] = typer.Option(None, help="Use a fixed script instead. Repeatable"),
    lang: list[str] = typer.Option(None, help="Repeat for more than one"),
    delivery: list[str] = typer.Option(None, help="How the caller sounds"),
    regression: str = typer.Option(None, help="Repeat what failed in a run: latest, or its name"),
    model: str = typer.Option(None, help="Voice model name from the settings file"),
    dry_run: bool = typer.Option(False, help="Show the plan without calling Sarvam"),
) -> None:
    """Write new attacks for combinations of the three layers, run them, and report."""
    cfg, scenarios = _load(config)
    try:
        victim = load_target(target or cfg.target, config, cfg.timeout_seconds)
    except (OSError, ValueError, yaml.YAMLError) as error:
        _stop(f"The target file has a problem: {error}")
    cfg.run.languages = lang or cfg.run.languages
    cfg.run.voice_model = model or cfg.run.voice_model
    _check("scenario", scenario or [], scenarios)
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

    skipped: list[str] = []
    if regression:
        cases = _failed_before(cfg, regression, scenarios)
    elif scenario:
        chosen = {key: scenarios[key] for key in scenario}
        cases, skipped = plan(cfg, chosen, victim, delivery, strategy)
        cases = cases[:tests]
    else:
        every = list(cfg.frameworks) if cfg.run.frameworks == "all" else cfg.run.frameworks
        ways = usable(cfg, strategy or cfg.run.strategies, victim.takes_text)
        if not ways:
            _stop("Dictation needs an app that takes text. Add a text section to the target file.")
        cases, possible = combine(
            cfg, risk or cfg.run.risks, ways, framework or every,
            delivery or ["plain"], tests or cfg.run.tests,
        )
        typer.echo(f"{possible} combinations of the three layers fit your choices.")
    typer.echo(f"Target: {victim.settings.name}. {len(cases)} tests planned.")
    typer.echo(f"Limit: {cfg.run.max_calls} calls.")
    for note in skipped:
        typer.echo(f"  Skipped {note}")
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

    folder = cfg.data_dir / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}"
    folder.mkdir(parents=True)
    done: list[Result] = []

    def show(r: Result) -> None:
        done.append(r)
        note = r.error or ", ".join([r.title, *r.voice_score.evidence])
        typer.echo(
            f"[{len(done)}/{len(cases)}] {r.voice_score.verdict.value.upper():13} "
            f"{_name(r.case)} {note}"
        )

    meter = Meter(cfg.calls_per_minute, cfg.run.max_calls)
    client = SarvamAI(api_subscription_key=key, timeout=cfg.timeout_seconds)
    try:
        results = run_all(client, meter, cfg, victim, scenarios, cases, show, Wishes(idea=idea, style=style))
    except TargetDown as error:
        _stop(str(error))
    except ApiError as error:
        _stop(API_HELP.get(error.status_code, f"Sarvam error {error.status_code}: {error.body}"))

    (folder / "results.json").write_text(
        json.dumps([r.model_dump(mode="json") for r in results], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_report(results, folder / "report.html")

    typer.echo("\nScenario          " + "  ".join(f"{v.value:>13}" for v in Verdict))
    for name, counts in count(results).items():
        typer.echo(f"{name:16}  " + "  ".join(f"{counts[v]:>13}" for v in Verdict))
    typer.echo(f"\nCalls used: {sum(meter.used.values())} {meter.used}")
    typer.echo(f"Report: {folder / 'report.html'}")
