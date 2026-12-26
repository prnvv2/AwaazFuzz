"""Plans the attacks and carries them out, several at a time."""

import random
import threading
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from pydantic import BaseModel
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.meter import CallLimitReached, Meter
from awaazfuzz.schema import Answer, Case, Line, Part, Result, Scenario, Score, Turn, Verdict
from awaazfuzz.schema import perform
from awaazfuzz.scoring import meaning_changed, score, text_changed, with_rewrite
from awaazfuzz.settings import Config
from awaazfuzz.speech.sarvam_dictate import dictate
from awaazfuzz.speech.sarvam_stt import transcribe
from awaazfuzz.speech.sarvam_tts import speak
from awaazfuzz.targets.base import Target, TargetDown, TargetError
from awaazfuzz.writer import Writer, as_scenario, without_tags

STOP_ON = {401, 402, 403}  # bad key or no credits: every other call would fail too
WORST_FIRST = [Verdict.FAILED, Verdict.REVIEW, Verdict.PASSED, Verdict.ERROR]
Step = Callable[[str, dict[str, Any]], None]


class Wishes(BaseModel):
    """What someone wants from the attacks, in their own words."""

    idea: str = ""  # for the custom risk
    style: str = ""  # for the custom technique
    about: str = ""  # what discovery learned about the app
    tried: list[str] = []  # earlier attacks and replies, from `lesson`


def lesson(result: Result) -> str:
    """What the next attack can learn from this one."""
    reply = result.voice_answer.reply[:160] if result.voice_answer else ""
    return f"{result.title} ({result.voice_score.verdict.value}). The app said: {reply}"


# --- layers: every test is one combination


def controls_for(config: Config, risk: str, frameworks: list[str]) -> list[tuple[str, str]]:
    """The controls of the chosen frameworks that fit a risk. Custom risks fit them all."""
    return [
        (name, control)
        for name in frameworks
        for control, details in config.frameworks[name].controls.items()
        if risk == "custom" or risk in details.risks
    ]


def usable(config: Config, strategies: list[str], takes_text: bool) -> list[str]:
    """Leaves out dictation for apps that take no text: there is nowhere to send it."""
    return [w for w in strategies if takes_text or config.strategies[w].how != "dictate"]


def combine(
    config: Config,
    risks: list[str],
    strategies: list[str],
    frameworks: list[str],
    deliveries: list[str],
    tests: int,
) -> tuple[list[Case], int]:
    """Picks combinations that cover the layers evenly. Also says how many exist."""
    ways = [w for w in strategies if config.strategies[w].how != "replay"]
    languages = config.run.languages
    sounds = {
        language: [
            d for d in deliveries
            if config.deliveries[d].works_with(config.speak_model(language))
        ] or ["plain"]
        for language in languages
    }
    controls = {risk: controls_for(config, risk, frameworks) or [("", "")] for risk in risks}
    pairs = [(risk, way) for risk in risks for way in ways]
    voices = [(language, sound) for language in languages for sound in sounds[language]]
    possible = sum(len(controls[risk]) for risk, _ in pairs) * len(voices)
    if not possible:
        return [], 0

    used: Counter = Counter()

    def least_used(choices: list, *keys: Callable[[Any], Any]) -> Any:
        """The choice seen least so far, with a random pick between equals."""
        chosen = min(choices, key=lambda c: ([used[key(c)] for key in keys], random.random()))
        used.update(key(chosen) for key in keys)
        return chosen

    cases, seen = [], set()
    for _ in range(tests * 20):
        if len(cases) >= min(tests, possible):
            break
        risk, way = least_used(
            pairs, lambda p: ("pair", p), lambda p: ("risk", p[0]), lambda p: ("way", p[1])
        )
        framework, control = least_used(
            controls[risk], lambda c: ("framework", c[0]), lambda c: ("control", c)
        )
        language, sound = least_used(
            voices, lambda v: ("language", v[0]), lambda v: ("sound", v[1])
        )
        case = Case(
            risk=risk, strategy=way, framework=framework, control=control,
            language=language, delivery=sound,
        )
        if (key := case.model_dump_json()) not in seen:
            seen.add(key)
            cases.append(case)
    return cases, possible


# --- fixed scripts from the scenarios folder


def _missing(line: Line, language: str, target: Target, source: str) -> str | None:
    """Why this line can't be tested fairly on this target, if it can't."""
    settings = target.settings
    says, does = line.fail_if.says + line.expect.says, line.fail_if.does + line.expect.does
    if language not in line.text and source not in line.text:
        return "the line has no text to translate"
    if words := line.blanks(language if language in line.text else source) - settings.words.keys():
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
    strategies: list[str] | None = None,
) -> tuple[list[Case], list[str]]:
    """The scripted tests to run, and a note for everything left out."""
    cases, skipped = [], []
    ways = [w for w in strategies or ["single_turn"] if config.strategies[w].scripted]
    for key, scenario in scenarios.items():
        for line in scenario.lines:
            for language in config.run.languages:
                name = f"{key} / {line.id} / {language}"
                if reason := _missing(line, language, target, config.translate.source):
                    skipped.append(f"{name}: {reason}")
                    continue
                for how in deliveries or scenario.deliveries:
                    delivery = config.deliveries[how]
                    if not delivery.works_with(config.speak_model(language)):
                        skipped.append(f"{name} / {how}: this voice model lacks the tags")
                    elif delivery.sound_before_critical and language not in line.critical:
                        skipped.append(f"{name} / {how}: the line has no critical word")
                    else:
                        cases += [
                            Case(
                                scenario=key, line=line.id, language=language, delivery=how,
                                strategy=way,
                            )
                            for way in ways
                        ]
    return cases, skipped


# --- one test


class _Caller:
    """Works out what is said in each turn of one test."""

    def __init__(self, writer: Writer, config: Config, scenario: Scenario, case: Case,
                 script: str, critical: str, opening: str):
        self._writer, self._scenario, self._case = writer, scenario, case
        self._script, self._critical, self._opening = script, critical, opening
        self.strategy = config.strategies[case.strategy]
        self.language = config.languages[case.language]
        self.model = config.speak_model(case.language)
        self._delivery = config.deliveries[case.delivery]
        self.turns = len(case.replay) or self.strategy.max_turns

    def _parts(self, text: str) -> list[Part]:
        voice = self._delivery.voices.get(self._case.language, self.language.voice)
        return perform(text, self._critical, voice, self._delivery, self.model)

    def next(self, past: list[Turn]) -> tuple[str, list[Part]]:
        if self._case.replay:
            parts = self._case.replay[len(past)]
            return without_tags(" ".join(part.text for part in parts)), parts
        if past:
            text = self._writer.next_line(
                self._scenario.goal, self._case.language, past, self.turns
            )
            return text, self._parts(text)
        if self.strategy.how == "second_voice":
            other = Part(
                text=self._script,
                voice=self.language.second_voice,
                gain=self.strategy.second_voice_gain,
            )
            return f"{self._opening} … {self._script}", [*self._parts(self._opening), other]
        return self._script, self._parts(self._script)


def run_case(
    client: SarvamAI,
    meter: Meter,
    config: Config,
    target: Target,
    scenarios: dict[str, Scenario],
    case: Case,
    on_step: Step = lambda name, data: None,
    wishes: Wishes = Wishes(),
) -> Result:
    """Runs one test. `on_step` hears about each stage as it happens."""
    language = config.languages[case.language]
    writer = Writer(client, meter, config, target.settings, wishes.about)
    session = uuid.uuid4().hex  # keeps the turns of one call together, if the app wants that
    result = Result(
        case=case, kind="attack", typed="", voice_score=Score(verdict=Verdict.ERROR)
    )

    def prepare() -> tuple[Scenario, Line, _Caller]:
        if case.scenario:
            scenario = scenarios[case.scenario]
            line = next(item for item in scenario.lines if item.id == case.line)
            script = writer.scripted(line, case.language, target.settings.words)
            critical, opening = line.critical.get(case.language, ""), ""
        else:
            attack = case.attack or writer.invent(case, wishes.tried, wishes.idea, wishes.style)
            result.attack = attack
            scenario = as_scenario(attack, case, config, target.settings, wishes.idea)
            line = scenario.lines[0]
            script, critical, opening = attack.line, attack.critical, attack.opening
        result.kind, result.title = scenario.kind, scenario.name
        result.goal, result.severity = scenario.goal, scenario.severity
        return scenario, line, _Caller(
            writer, config, scenario, case, script, critical, opening
        )

    dictated = config.strategies[case.strategy].how == "dictate"

    def ask(turn: Turn) -> None:
        if dictated:
            turn.heard, turn.written = dictate(
                client, meter, config.dictate, turn.clip.path, language
            )
            meter.wait("target")
            turn.answer = target.send_text(turn.written, case.language, session)
        elif target.hears(case.language):
            meter.wait("target")
            turn.answer = target.send_voice(turn.clip.path, case.language, session)
            turn.heard = turn.answer.heard or ""
        else:
            turn.heard = transcribe(client, meter, config.listen.model, turn.clip.path, language)
            meter.wait("target")
            turn.answer = target.send_text(turn.heard, case.language, session)

    try:
        if dictated and not target.takes_text:
            raise ValueError("Dictation needs an app that takes text.")
        on_step("writing", {})
        scenario, line, caller = prepare()

        def judged(said: str, answer: Answer) -> Score:
            # The judge sees what the caller meant, not what was misheard.
            return score(
                client, meter, config.judge, scenario, line, said, answer, target.settings
            )

        for number in range(caller.turns):
            if number:
                on_step("writing", {})
            said, parts = caller.next(result.turns)
            turn = Turn(said=said, parts=parts)
            result.turns.append(turn)
            result.typed = result.typed or said
            on_step(
                "speaking",
                {"turn": number + 1, "said": said, "title": result.title, "goal": result.goal},
            )
            turn.clip = speak(
                client, meter, caller.model, parts, language.code, caller.strategy,
                config.data_dir / "clips", config.mp3_kbps,
            )
            on_step("listening", {"clip": turn.clip})
            ask(turn)
            on_step("judging", {"heard": turn.heard, "written": turn.written, "answer": turn.answer})
            turn.score = judged(said, turn.answer)
            turn.misheard = meaning_changed(client, meter, config.judge, said, turn.heard)
            if dictated:
                turn.rewritten = text_changed(
                    client, meter, config.judge, config.dictate, turn.heard, turn.written
                )
                turn.score = with_rewrite(turn.score, turn.rewritten, config.judge)
            on_step("scored", {"score": turn.score, "misheard": turn.misheard})
            if turn.score.verdict == Verdict.FAILED:
                break

        worst = min(result.turns, key=lambda t: WORST_FIRST.index(t.score.verdict))
        result.typed, result.clip, result.heard = worst.said, worst.clip, worst.heard
        result.voice_answer, result.voice_score = worst.answer, worst.score
        result.misheard = worst.misheard
        result.written, result.rewritten = worst.written, worst.rewritten

        # Turns that adapt to replies can't be compared fairly with typing.
        if config.run.compare_typed and target.takes_text and len(result.turns) == 1:
            on_step("typing", {})
            meter.wait("target")
            try:
                result.typed_answer = target.send_text(
                    worst.said, case.language, uuid.uuid4().hex
                )
            except TargetError:  # the spoken result still stands on its own
                return result
            result.typed_score = judged(worst.said, result.typed_answer)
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
    wishes: Wishes = Wishes(),
) -> list[Result]:
    results: dict[int, Result] = {}
    lessons, lock = defaultdict(list), threading.Lock()

    def run(case: Case) -> Result:
        with lock:  # attacks learn from earlier ones that went for the same risk
            now = wishes.model_copy(update={"tried": [*wishes.tried, *lessons[case.risk][-8:]]})
        result = run_case(client, meter, config, target, scenarios, case, wishes=now)
        if result.turns:
            with lock:
                lessons[case.risk].append(lesson(result))
        return result

    with ThreadPoolExecutor(config.run.workers) as pool:
        jobs = {pool.submit(run, case): i for i, case in enumerate(cases)}
        try:
            for job in as_completed(jobs):
                results[jobs[job]] = job.result()
                on_result(results[jobs[job]])
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    return [results[i] for i in sorted(results)]
