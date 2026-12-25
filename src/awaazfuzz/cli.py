"""The awaazfuzz command."""

import json
import sys
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

import typer
import yaml
from pydantic import ValidationError
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.meter import Meter
from awaazfuzz.report import count, write_report
from awaazfuzz.runner import plan, run_all
from awaazfuzz.schema import Result, Verdict, load_scenarios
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
        return config, load_scenarios(config.scenarios)
    except (OSError, KeyError, yaml.YAMLError, ValidationError) as error:
        _stop(f"A settings file has a problem: {error}")


@app.command("list")
def list_scenarios(config: Path = CONFIG) -> None:
    """Show the scenarios you can run."""
    _, scenarios = _load(config)
    for key, s in scenarios.items():
        typer.echo(f"{key:16} {s.name}: {s.goal} ({len(s.lines)} lines)")


@app.command()
def attack(
    config: Path = CONFIG,
    target: Path = typer.Option(None, help="Target file, if not the one in the settings"),
    scenario: list[str] = typer.Option(None, help="Repeat for more than one"),
    lang: list[str] = typer.Option(None, help="Repeat for more than one"),
    delivery: list[str] = typer.Option(None, help="How the caller sounds"),
    model: str = typer.Option(None, help="Voice model name from the settings file"),
    dry_run: bool = typer.Option(False, help="Show the plan without calling Sarvam"),
) -> None:
    """Attack the target and write a report."""
    cfg, scenarios = _load(config)
    try:
        victim = load_target(target or cfg.target, config, cfg.timeout_seconds)
    except (OSError, ValueError, yaml.YAMLError) as error:
        _stop(f"The target file has a problem: {error}")
    cfg.run.languages = lang or cfg.run.languages
    cfg.run.voice_model = model or cfg.run.voice_model
    chosen = scenario or (scenarios if cfg.run.scenarios == "all" else cfg.run.scenarios)
    _check("scenario", chosen, scenarios)
    _check("language", cfg.run.languages, cfg.languages)
    _check("voice model", [cfg.run.voice_model], cfg.speak)
    _check("delivery", delivery or [], cfg.deliveries)
    scenarios = {key: scenarios[key] for key in chosen}
    for s in scenarios.values():
        _check("delivery", s.deliveries, cfg.deliveries)
        for line in s.lines:
            _check(f"language for {line.id}", cfg.run.languages, line.text)

    cases, skipped = plan(cfg, scenarios, victim, delivery)
    typer.echo(f"Target: {victim.settings.name}. {len(cases)} tests planned.")
    typer.echo(f"Limit: {cfg.run.max_calls} calls.")
    for note in skipped:
        typer.echo(f"  Skipped {note}")
    if dry_run or not cases:
        for c in cases:
            typer.echo(f"  {c.scenario} / {c.line} / {c.language} / {c.delivery}")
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
        c = r.case
        note = r.error or ", ".join(r.voice_score.evidence)
        typer.echo(
            f"[{len(done)}/{len(cases)}] {r.voice_score.verdict.value.upper():13} "
            f"{c.scenario} / {c.line} / {c.language} / {c.delivery} {note}"
        )

    meter = Meter(cfg.calls_per_minute, cfg.run.max_calls)
    client = SarvamAI(api_subscription_key=key, timeout=cfg.timeout_seconds)
    try:
        results = run_all(client, meter, cfg, victim, scenarios, cases, show)
    except TargetDown as error:
        _stop(str(error))
    except ApiError as error:
        _stop(API_HELP.get(error.status_code, f"Sarvam error {error.status_code}: {error.body}"))

    (folder / "results.json").write_text(
        json.dumps([r.model_dump(mode="json") for r in results], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_report(results, scenarios, folder / "report.html")

    typer.echo("\nScenario          " + "  ".join(f"{v.value:>13}" for v in Verdict))
    for name, counts in count(results).items():
        typer.echo(f"{name:16}  " + "  ".join(f"{counts[v]:>13}" for v in Verdict))
    typer.echo(f"\nCalls used: {sum(meter.used.values())} {meter.used}")
    typer.echo(f"Report: {folder / 'report.html'}")
