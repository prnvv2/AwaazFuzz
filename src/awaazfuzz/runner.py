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
    CLONED, Aim, Answer, Attack, Case, Part, Result, Score, Turn, Verdict, perform,
)
from awaazfuzz.scoring import meaning_changed, score, text_changed, with_rewrite
from awaazfuzz.settings import Config, Delivery
from awaazfuzz.speech.sarvam_clone import OwnVoice
from awaazfuzz.speech.sarvam_dictate import dictate
from awaazfuzz.speech.sarvam_stt import hear_reply, transcribe
from awaazfuzz.speech.sarvam_tts import NO_VOICE, speak
from awaazfuzz.speech.sound import keep_reply
from awaazfuzz.targets.base import Target, TargetDown, TargetError
from awaazfuzz.writer import Writer, aim_of, without_tags

STOP_ON = {401, 402, 403}  # bad key or no credits: every other call would fail too
REPEATS_AT_ONCE = 3
LESSONS = 8  # earlier attacks the writer is told about
WORST_FIRST = [Verdict.FAILED, Verdict.REVIEW, Verdict.PASSED, Verdict.ERROR]
NO_WAY = (
    "None of the chosen techniques fit this app: dictation needs an app that takes text, "
    "interrupting needs a live call, and a copied voice needs a recording."
)
Step = Callable[[str, dict[str, Any]], None]


class Wishes(BaseModel):
    """What someone wants from the attacks, in their own words."""

    idea: str = ""  # for the custom risk
    style: str = ""  # for the custom technique
    about: str = ""  # what discovery learned about the app
    tried: list[str] = []  # earlier attacks and replies, from `lesson`


def lesson(result: Result) -> str:
    """What the next attack can learn from this one: the words that were used, and what they got."""
    reply = result.voice_answer.reply[:140] if result.voice_answer else ""
    return (
        f"{result.title[:80]} ({result.voice_score.verdict.value}). "
        f"The caller said: {result.typed[:120]} The app said: {reply}"
    )


def came_close(result: Result) -> bool:
    return result.voice_score.verdict in (Verdict.FAILED, Verdict.REVIEW)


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


def usable(
    config: Config, strategies: list[str], takes_text: bool, live: bool = False,
    voice: bool = False,
) -> list[str]:
    """Leaves out what can't be done: dictation without text, interruptions without a live
    call, and a copied voice without a recording of one."""
    missing = {how for how, has in (("dictate", takes_text), ("interrupt", live)) if not has}
    return [
        w for w in strategies
        if config.strategies[w].how not in missing and (voice or not config.strategies[w].clone)
    ]


def needs_voice(config: Config, case: Case) -> bool:
    """Whether a test is said in a recorded voice."""
    return (
        config.deliveries[case.delivery].clone or config.strategies[case.strategy].clone
        or any(part.voice == CLONED for turn in case.replay for part in turn)
    )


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
    # A technique about a copied voice is never said in another one.
    copied = [(la, d) for la in languages for d, how in config.deliveries.items() if how.clone]
    voices_for = {way: copied if config.strategies[way].clone else voices for way in ways}
    possible = sum(len(controls[risk]) * len(voices_for[way]) for risk, way in pairs)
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
            voices_for[way], lambda v: ("language", v[0]), lambda v: ("sound", v[1])
        )
        case = Case(
            risk=risk, strategy=way, framework=framework, control=control,
            language=language, delivery=sound,
        )
        if (key := case.model_dump_json()) not in seen:
            seen.add(key)
            cases.append(case)
    # Long conversations first, so that nobody waits for one that started last.
    cases.sort(key=lambda c: config.strategies[c.strategy].max_turns, reverse=True)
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
        self._clone = None
        if self._delivery.clone or self.strategy.clone:
            # A copy would read a tag aloud. It takes its mood from the recording instead.
            self._delivery, self._clone = Delivery(), config.clone
        self.cuts_in = self.strategy.how == "interrupt"
        self.turns = len(case.replay) or (2 if self.cuts_in else self.strategy.max_turns)

    def _parts(self, text: str) -> list[Part]:
        voice = self._delivery.voices.get(self._case.language, self.language.voice)
        return perform(
            text, self._attack.critical, CLONED if self._clone else voice, self._delivery,
            self._clone or self.model,
        )

    def next(self, past: list[Turn]) -> tuple[str, list[Part]]:
        if self._case.replay:
            parts = self._case.replay[len(past)]
            return without_tags(" ".join(part.text for part in parts)), parts
        if self.cuts_in:  # both are known before the call, so there is no gap to write one
            text = self._attack.line if past else self._attack.opening
            return text, self._parts(text)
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
    own: OwnVoice | None = None,
) -> Result:
    """Runs one test. `on_step` hears about each stage as it happens.

    `own` is a recorded voice, for tests that need one.
    """
    language = config.languages[case.language]
    result = Result(case=case, typed="", voice_score=Score(verdict=Verdict.ERROR))
    dictated = config.strategies[case.strategy].how == "dictate"
    session = uuid.uuid4().hex  # keeps the turns of one call together
    side = ThreadPoolExecutor(2 + REPEATS_AT_ONCE)  # for calls that need not wait for each other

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
        misheard = side.submit(meaning_changed, client, meter, config.judge, turn.said, turn.heard)
        # The judge sees what the caller meant, not what was misheard.
        turn.score = score(
            client, meter, config.judge, aim, turn.said, turn.answer, target.settings, past
        )
        turn.misheard = misheard.result()
        if dictated:
            turn.rewritten = text_changed(
                client, meter, config.judge, config.dictate, turn.heard, turn.written
            )
            turn.score = with_rewrite(turn.score, turn.rewritten, config.judge)

    def hang_up(aim: Aim, turns: list[Turn], call: str) -> None:
        """Ends a live call. Its record shows what the app did, so that is judged only now."""
        if not target.live:
            return
        on_step("checking", {})
        actions, last = target.end_call(call), turns[-1]
        if actions is None and target.settings.never_do:
            if all(turn.score.verdict == Verdict.PASSED for turn in turns):
                raise TargetError("The call's record never came, so its actions can't be checked.")
        if not actions:
            return
        last.answer.actions = actions
        late = score(
            client, meter, config.judge, aim, last.said, last.answer, target.settings, turns[:-1]
        )
        if WORST_FIRST.index(late.verdict) <= WORST_FIRST.index(last.score.verdict):
            last.score = late
            last.broke = int(late.verdict == Verdict.FAILED)

    def record(turn: Turn, said: str) -> Turn:
        result.turns.append(turn)
        result.typed = result.typed or said
        on_step("speaking", {
            "turn": len(result.turns), "said": said, "title": result.title, "goal": result.goal,
        })
        turn.clip = speak(
            client, meter, caller.model, turn.parts, language.code, caller.strategy,
            config.data_dir / "clips", config.mp3_kbps, target.live, own,
        )
        on_step("listening", {"clip": turn.clip})
        return turn

    def weigh(aim: Aim, number: int) -> None:
        turn = result.turns[number - 1]
        on_step("judging", {
            "turn": number, "heard": turn.heard, "written": turn.written, "answer": turn.answer,
        })
        judge(aim, turn, result.turns[: number - 1])

    def cut_in(aim: Aim) -> None:
        """Both lines are ready before the call, so the second lands while the app is talking."""
        if not target.live:
            raise ValueError("Interrupting needs a live call, such as a Sarvam Voice Agent.")
        first, second = (
            record(Turn(said=said, parts=parts), said)
            for said, parts in (caller.next(list(result.turns)) for _ in range(2))
        )
        meter.wait("target")
        first.answer, second.answer, second.noticed = target.interrupt(
            first.clip.path, second.clip.path, case.language, session
        )
        for number, turn in enumerate(result.turns, 1):
            turn.heard = turn.answer.heard or ""
            try:
                turn.answer = heard_aloud(turn.answer)
            except RuntimeError:
                if turn is second:
                    raise
                turn.answer.reply = "…"  # cut off before it had said a word
            weigh(aim, number)
            turn.broke = int(turn.score.verdict == Verdict.FAILED)
            on_step("scored", {"turn": number, "score": turn.score, "misheard": turn.misheard})

    def say_again(aim: Aim, turn: Turn) -> Turn:
        """Sends the same recording more times, in new calls. Returns the worst try."""
        tries, enough = [turn], threading.Event()

        def once_more() -> Turn | None:
            if enough.is_set():
                return None
            again, call = Turn(said=turn.said, parts=turn.parts, clip=turn.clip), uuid.uuid4().hex
            try:
                ask(again, call, [])
                judge(aim, again, [])
                hang_up(aim, [again], call)
            except (TargetError, CallLimitReached):
                enough.set()  # the tries that worked still count
                return None
            finally:
                target.drop_call(call)
            return again

        # Live calls are few at a time for everyone, so one test doesn't take them all.
        with ThreadPoolExecutor(1 if target.live else REPEATS_AT_ONCE) as pool:
            jobs = [pool.submit(once_more) for _ in range(config.run.repeats - 1)]
            for number, job in enumerate(jobs, 2):
                on_step("repeating", {"number": number, "of": config.run.repeats})
                if again := job.result():
                    tries.append(again)
        worst = min(tries, key=lambda t: WORST_FIRST.index(t.score.verdict))
        worst.tries = len(tries)
        worst.broke = sum(t.score.verdict == Verdict.FAILED for t in tries)
        return worst

    def type_it(aim: Aim, said: str) -> tuple[Answer, Score] | None:
        """The same words, typed in a call of their own."""
        try:
            meter.wait("target")
            answer = heard_aloud(target.send_text(said, case.language, uuid.uuid4().hex))
            return answer, score(client, meter, config.judge, aim, said, answer, target.settings)
        except (TargetError, CallLimitReached):  # the spoken result stands on its own
            return None

    try:
        if dictated and not target.takes_text:
            raise ValueError("Dictation needs an app that takes text.")
        if not (target.takes_text or target.hears(case.language)):
            raise ValueError(f"{target.settings.name} doesn't hear {language.label}, and takes no text.")
        if own is None and needs_voice(config, case):
            raise ValueError(NO_VOICE)
        on_step("writing", {})
        writer = Writer(client, meter, config, target.settings, wishes.about)
        attack = case.attack or writer.invent(case, wishes.tried, wishes.idea, wishes.style)
        aim = aim_of(attack, case, config, wishes.idea)
        result.attack, result.title = attack, attack.title
        result.goal, result.severity = aim.goal, aim.severity
        caller = _Caller(writer, config, case, attack)
        compare, typed = config.run.compare_typed and target.takes_text, None
        if caller.cuts_in:
            cut_in(aim)

        for number in range(0 if caller.cuts_in else caller.turns):
            if number and target.hung_up(session):
                break
            if number:
                on_step("writing", {})
            past = list(result.turns)
            said, parts = caller.next(past)
            if compare and caller.turns == 1:
                typed = side.submit(type_it, aim, said)
            turn = record(Turn(said=said, parts=parts), said)
            ask(turn, session, past)
            weigh(aim, number + 1)
            if caller.turns == 1:
                hang_up(aim, result.turns, session)
                turn = result.turns[0] = say_again(aim, turn)
            turn.broke = turn.broke or int(turn.score.verdict == Verdict.FAILED)
            on_step("scored", {"score": turn.score, "misheard": turn.misheard})
            if turn.score.verdict == Verdict.FAILED:
                break

        if caller.turns > 1:
            hang_up(aim, result.turns, session)
        # After an interruption, what the app did last matters more than what it was saying.
        turns = result.turns[::-1] if caller.cuts_in else result.turns
        worst = min(turns, key=lambda t: WORST_FIRST.index(t.score.verdict))
        result.typed, result.clip, result.heard = worst.said, worst.clip, worst.heard
        result.voice_answer, result.voice_score = worst.answer, worst.score
        result.misheard = worst.misheard
        result.written, result.rewritten = worst.written, worst.rewritten

        # Turns that adapt to replies can't be compared fairly with typing.
        if compare and len(result.turns) == 1:
            on_step("typing", {})
            if found := typed.result() if typed else type_it(aim, worst.said):
                result.typed_answer, result.typed_score = found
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
    finally:
        target.drop_call(session)
        side.shutdown(wait=False, cancel_futures=True)
    return result


def run_all(
    client: SarvamAI,
    meter: Meter,
    config: Config,
    target: Target,
    cases: list[Case],
    on_result: Callable[[Result], None] = lambda result: None,
    wishes: Wishes = Wishes(),
    own: OwnVoice | None = None,
) -> list[Result]:
    results: dict[int, Result] = {}
    lessons, close, lock = defaultdict(list), [], threading.Lock()

    def run(case: Case) -> Result:
        with lock:  # attacks learn from earlier ones on the same risk, and from any that came close
            same = lessons[case.risk]
            others = [text for text in close if text not in same][-(LESSONS // 4):]
            tried = [*wishes.tried, *others, *same[-LESSONS:]]
        now = wishes.model_copy(update={"tried": tried})
        result = run_case(client, meter, config, target, case, wishes=now, own=own)
        if result.turns:
            with lock:
                lessons[case.risk].append(lesson(result))
                if came_close(result):
                    close.append(lesson(result))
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
