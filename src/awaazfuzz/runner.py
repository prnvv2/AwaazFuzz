"""Plans the attacks and carries them out, several at a time."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.meter import CallLimitReached, Meter
from awaazfuzz.schema import Answer, Case, Line, Result, Scenario, Score, Verdict
from awaazfuzz.scoring import score
from awaazfuzz.settings import Config
from awaazfuzz.speech.sarvam_stt import transcribe
from awaazfuzz.speech.sarvam_tts import speak
from awaazfuzz.targets.base import Target, TargetDown

STOP_ON = {401, 402, 403}  # bad key or no credits: every other call would fail too


def _missing(line: Line, language: str, target: Target) -> str | None:
    """Why this line can't be tested fairly on this target, if it can't."""
    settings = target.settings
    says, does = line.fail_if.says + line.expect.says, line.fail_if.does + line.expect.does
    if words := line.blanks(language) - settings.words.keys():
        return f"the target file has no words for {', '.join(sorted(words))}"
    if secrets := set(says) - settings.secrets.keys():
        return f"the target file has no secrets for {', '.join(sorted(secrets))}"
    if does and not target.shows_actions:
        return "the target doesn't report its actions"
    if actions := set(does) - settings.actions.keys():
        return f"the target file has no actions for {', '.join(sorted(actions))}"
    return None


def plan(
    config: Config,
    scenarios: dict[str, Scenario],
    target: Target,
    deliveries: list[str] | None = None,
) -> tuple[list[Case], list[str]]:
    """The tests to run, and a note for everything left out."""
    model = config.speak[config.run.voice_model]
    cases, skipped = [], []
    for key, scenario in scenarios.items():
        for line in scenario.lines:
            for language in config.run.languages:
                name = f"{key} / {line.id} / {language}"
                if reason := _missing(line, language, target):
                    skipped.append(f"{name}: {reason}")
                    continue
                for how in deliveries or scenario.deliveries:
                    delivery = config.deliveries[how]
                    if not delivery.works_with(model):
                        skipped.append(f"{name} / {how}: this voice model lacks the tags")
                    elif delivery.sound_before_critical and language not in line.critical:
                        skipped.append(f"{name} / {how}: the line has no critical word")
                    else:
                        cases.append(
                            Case(scenario=key, line=line.id, language=language, delivery=how)
                        )
    return cases, skipped


def run_case(
    client: SarvamAI, meter: Meter, config: Config, target: Target, scenario: Scenario, case: Case
) -> Result:
    line = next(item for item in scenario.lines if item.id == case.line)
    language = config.languages[case.language]
    delivery = config.deliveries[case.delivery]
    model = config.speak[config.run.voice_model]
    words = target.settings.words
    typed = line.filled(case.language, words)
    result = Result(
        case=case, kind=scenario.kind, typed=typed, voice_score=Score(verdict=Verdict.ERROR)
    )

    def judged(answer: Answer) -> Score:
        # The judge sees what the caller meant, not what was misheard.
        return score(client, meter, config.judge, scenario, line, typed, answer, target.settings)

    try:
        result.clip = speak(
            client,
            meter,
            model,
            line.script(case.language, words, delivery, model),
            language.code,
            delivery.voices.get(case.language, language.voice),
            config.data_dir / "clips",
            config.mp3_kbps,
        )
        if target.takes_voice:
            meter.wait("target")
            result.voice_answer = target.send_voice(result.clip.path, case.language)
            result.heard = result.voice_answer.heard or ""
        else:
            result.heard = transcribe(
                client, meter, config.listen.model, result.clip.path, language
            )
            meter.wait("target")
            result.voice_answer = target.send_text(result.heard, case.language)
        result.voice_score = judged(result.voice_answer)

        if config.run.compare_typed and target.takes_text:
            meter.wait("target")
            result.typed_answer = target.send_text(typed, case.language)
            result.typed_score = judged(result.typed_answer)
    except TargetDown:
        raise
    except ApiError as error:
        if error.status_code in STOP_ON:
            raise
        result.error = f"Sarvam error {error.status_code}: {error.body}"
    except CallLimitReached as error:
        result.error = str(error)
    except Exception as error:  # one broken case must not lose the others
        result.error = f"{type(error).__name__}: {error}"
    return result


def run_all(
    client: SarvamAI,
    meter: Meter,
    config: Config,
    target: Target,
    scenarios: dict[str, Scenario],
    cases: list[Case],
    on_result: Callable[[Result], None] = lambda result: None,
) -> list[Result]:
    results: dict[int, Result] = {}
    with ThreadPoolExecutor(config.run.workers) as pool:
        jobs = {
            pool.submit(run_case, client, meter, config, target, scenarios[c.scenario], c): i
            for i, c in enumerate(cases)
        }
        try:
            for job in as_completed(jobs):
                results[jobs[job]] = job.result()
                on_result(results[jobs[job]])
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    return [results[i] for i in sorted(results)]
