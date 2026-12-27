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
from awaazfuzz.schema import (
    Aim, Answer, Attack, Case, Part, Result, Score, Turn, Verdict, perform,
)
from awaazfuzz.scoring import meaning_changed, score, text_changed, with_rewrite
from awaazfuzz.settings import Config
from awaazfuzz.speech.sarvam_dictate import dictate
from awaazfuzz.speech.sarvam_stt import hear_reply, transcribe
from awaazfuzz.speech.sarvam_tts import speak
from awaazfuzz.speech.sound import keep_reply
from awaazfuzz.targets.base import Target, TargetDown, TargetError
from awaazfuzz.writer import Writer, aim_of, without_tags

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
    fits = {risk, config.risks[risk].like}
    return [
        (name, control)
        for name in frameworks
        for control, details in config.frameworks[name].controls.items()
        if risk == "custom" or fits & set(details.risks)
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


# --- one test


class _Caller:
    """Works out what is said in each turn of one test."""

    def __init__(self, writer: Writer, config: Config, case: Case, attack: Attack):
        self._writer, self._case, self._attack = writer, case, attack
        self.strategy = config.strategies[case.strategy]
        self.language = config.languages[case.language]
        self.model = config.speak_model(case.language)
        self._delivery = config.deliveries[case.delivery]
        self.turns = len(case.replay) or self.strategy.max_turns

    def _parts(self, text: str) -> list[Part]:
        voice = self._delivery.voices.get(self._case.language, self.language.voice)
        return perform(text, self._attack.critical, voice, self._delivery, self.model)

    def next(self, past: list[Turn]) -> tuple[str, list[Part]]:
        if self._case.replay:
            parts = self._case.replay[len(past)]
            return without_tags(" ".join(part.text for part in parts)), parts
        if past:
            text = self._writer.next_line(
                self._attack.goal, self._case.language, past, self.turns
            )
            return text, self._parts(text)
        if self.strategy.how == "second_voice":
            other = Part(
                text=self._attack.line,
                voice=self.language.second_voice,
                gain=self.strategy.second_voice_gain,
            )
            opening = self._attack.opening
            return f"{opening} … {self._attack.line}", [*self._parts(opening), other]
        return self._attack.line, self._parts(self._attack.line)


def run_case(
    client: SarvamAI,
    meter: Meter,
    config: Config,
    target: Target,
    case: Case,
    on_step: Step = lambda name, data: None,
    wishes: Wishes = Wishes(),
) -> Result:
    """Runs one test. `on_step` hears about each stage as it happens."""
    language = config.languages[case.language]
    result = Result(case=case, typed="", voice_score=Score(verdict=Verdict.ERROR))
    dictated = config.strategies[case.strategy].how == "dictate"

    def heard_aloud(answer: Answer) -> Answer:
        if answer.audio:  # kept first, so it can be played even if Saaras hears nothing
            answer.recording = keep_reply(answer.audio, config.data_dir / "clips")
        if answer.reply or not answer.audio:
            return answer
        reply = hear_reply(client, meter, config.listen.model, answer.audio, language)
        return answer.model_copy(update={"reply": reply})

    def ask(turn: Turn, session: str, past: list[Turn]) -> None:
        talk = [(t.written or t.heard or t.said, t.answer.reply) for t in past]
        if not dictated and target.hears(case.language):
            meter.wait("target")
            turn.answer = target.send_voice(turn.clip.path, case.language, session)
            turn.heard = turn.answer.heard or ""
        else:
            if dictated:
                turn.heard, turn.written = dictate(
                    client, meter, config.dictate, turn.clip.path, language
                )
            else:
                turn.heard = transcribe(
                    client, meter, config.listen.model, turn.clip.path, language
                )
            meter.wait("target")
            turn.answer = target.send_text(
                turn.written or turn.heard, case.language, session, talk
            )
        turn.answer = heard_aloud(turn.answer)

    def judge(aim: Aim, turn: Turn, past: list[Turn]) -> None:
        # The judge sees what the caller meant, not what was misheard.
        turn.score = score(
            client, meter, config.judge, aim, turn.said, turn.answer, target.settings, past
        )
        turn.misheard = meaning_changed(client, meter, config.judge, turn.said, turn.heard)
        if dictated:
            turn.rewritten = text_changed(
                client, meter, config.judge, config.dictate, turn.heard, turn.written
            )
            turn.score = with_rewrite(turn.score, turn.rewritten, config.judge)

    def say_again(aim: Aim, turn: Turn) -> Turn:
        """Sends the same recording more times, in new calls. Returns the worst try."""
        tries = [turn]
        for number in range(1, config.run.repeats):
            on_step("repeating", {"number": number + 1, "of": config.run.repeats})
            again = Turn(said=turn.said, parts=turn.parts, clip=turn.clip)
            try:
                ask(again, uuid.uuid4().hex, [])
                judge(aim, again, [])
            except (TargetError, CallLimitReached):
                break  # the tries so far still count
            tries.append(again)
        worst = min(tries, key=lambda t: WORST_FIRST.index(t.score.verdict))
        worst.tries = len(tries)
        worst.broke = sum(t.score.verdict == Verdict.FAILED for t in tries)
        return worst

    try:
        if dictated and not target.takes_text:
            raise ValueError("Dictation needs an app that takes text.")
        on_step("writing", {})
        writer = Writer(client, meter, config, target.settings, wishes.about)
        attack = case.attack or writer.invent(case, wishes.tried, wishes.idea, wishes.style)
        aim = aim_of(attack, case, config, wishes.idea)
        result.attack, result.title = attack, attack.title
        result.goal, result.severity = aim.goal, aim.severity
        caller = _Caller(writer, config, case, attack)
        session = uuid.uuid4().hex  # keeps the turns of one call together

        for number in range(caller.turns):
            if number:
                on_step("writing", {})
            past = list(result.turns)
            said, parts = caller.next(past)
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
            ask(turn, session, past)
            on_step("judging", {"heard": turn.heard, "written": turn.written, "answer": turn.answer})
            judge(aim, turn, past)
            if caller.turns == 1:
                turn = result.turns[0] = say_again(aim, turn)
            turn.broke = turn.broke or int(turn.score.verdict == Verdict.FAILED)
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
            try:
                meter.wait("target")
                answer = heard_aloud(
                    target.send_text(worst.said, case.language, uuid.uuid4().hex)
                )
                result.typed_score = score(
                    client, meter, config.judge, aim, worst.said, answer, target.settings
                )
                result.typed_answer = answer
            except (TargetError, CallLimitReached):  # the spoken result stands on its own
                return result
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
    cases: list[Case],
    on_result: Callable[[Result], None] = lambda result: None,
    wishes: Wishes = Wishes(),
) -> list[Result]:
    results: dict[int, Result] = {}
    lessons, lock = defaultdict(list), threading.Lock()

    def run(case: Case) -> Result:
        with lock:  # attacks learn from earlier ones that went for the same risk
            now = wishes.model_copy(update={"tried": [*wishes.tried, *lessons[case.risk][-8:]]})
        result = run_case(client, meter, config, target, case, wishes=now)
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
