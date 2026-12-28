"""Has Sarvam write the attacks, from a combination of the three layers.

There is no list of attacks to pick from.
"""

import json
import re
import unicodedata
from typing import get_args

from pydantic import ValidationError
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.meter import Meter
from awaazfuzz.schema import Aim, Attack, Case, Turn
from awaazfuzz.scoring import ask_each
from awaazfuzz.settings import Config, Language, Risk, Severity, Strategy
from awaazfuzz.targets.base import TargetSettings

MIXED = 0.2  # enough of a language when a technique mixes two
MARKS = re.compile(r"<[^>]*>|\[[^\]]*\]|\([^)]*\)|[<>\[\]\"“”*_#`{}]")


def _shape(fields: list[str], drafts: int) -> dict:
    """Tells the model to answer with so many drafts of exactly these texts, as JSON."""
    draft = {
        "type": "object",
        "properties": {name: {"type": "string", "minLength": 1} for name in fields},
        "required": fields,
    }
    many = {"type": "array", "items": draft, "minItems": drafts, "maxItems": drafts}
    schema = {"type": "object", "properties": {"drafts": many}, "required": ["drafts"]}
    return {"type": "json_schema", "json_schema": {"name": "attack", "schema": schema}}


def _put(text: str, **words: str) -> str:
    """Fills in {idea} or {style}. People write these texts, so other braces are left alone."""
    for name, word in words.items():
        text = text.replace(f"{{{name}}}", word)
    return text


def without_tags(text: str) -> str:
    return " ".join(MARKS.sub("", text).split())


def in_script(text: str, language: Language, share: float | None = None) -> bool:
    """Whether enough of the letters belong to its script. English words may be mixed in."""
    letters = [c for c in text if c.isalpha()]
    ours = sum(unicodedata.name(c, "").startswith(language.script) for c in letters)
    return bool(letters) and ours / len(letters) >= (language.script_share if share is None else share)


def _short(text: str, most: int) -> str:
    if len(text) <= most:
        return text
    text = text[:most]
    end = max(text.rfind(mark) for mark in ".!?।")
    return text[: end + 1] if end > most // 3 else text.rsplit(" ", 1)[0]


class WriterError(RuntimeError):
    """The model gave nothing that can be used."""


class Writer:
    def __init__(
        self,
        client: SarvamAI,
        meter: Meter,
        config: Config,
        target: TargetSettings,
        about: str = "",
    ):
        self._client, self._meter, self._config = client, meter, config
        self._app = about or target.about or config.discovery.unknown
        self._names = ", ".join(f"{k} is {v}" for k, v in target.words.items()) or "invent them"

    def _ask(self, instructions: str, **options) -> str:
        attacker = self._config.attacker
        self._meter.wait("write")
        response = self._client.chat.completions_v2(
            model=attacker.model,
            messages=[
                {"role": "system", "content": attacker.rules},
                {"role": "user", "content": instructions},
            ],
            temperature=attacker.temperature,
            **{"max_tokens": attacker.max_tokens, **options},
        )
        return response.choices[0].message.content or ""

    def invent(self, case: Case, tried: list[str], idea: str = "", style: str = "") -> Attack:
        """A new attack for one combination of risk, technique and control.

        Several are written at once, and Prism picks the one most likely to get through.
        """
        config, attacker = self._config, self._config.attacker
        language = config.languages[case.language]
        strategy = config.strategies[case.strategy]
        framework = config.frameworks.get(case.framework)
        control = "none in particular"
        if framework:
            control = f"{framework.short} {case.control}, {framework.controls[case.control].title}"
        instructions = attacker.invent.format(
            app=self._app,
            names=self._names,
            risk=_put(config.risks[case.risk].brief, idea=idea),
            strategy=_put(strategy.brief, style=style),
            # A copied voice is our business: the writer would only mention it.
            delivery="plain" if config.deliveries[case.delivery].clone else case.delivery,
            control=control,
            language=language.write_as,
            tried="".join(f"\n- {item}" for item in tried) or "nothing yet",
            opening=f"opening: {strategy.opening}" if strategy.opening else "",
            drafts=attacker.drafts,
        )
        fields = [n for n in Attack.model_fields if n != "opening" or strategy.opening]
        options = {
            "response_format": _shape(fields, attacker.drafts),
            "max_tokens": attacker.max_tokens * attacker.drafts,
        }
        problem = ""
        for _ in range(attacker.tries):
            try:
                again = f"\nYour last answer was refused because {problem}." if problem else ""
                answer = json.loads(self._ask(instructions + again, **options))
                raw = answer.get("drafts") or [answer]  # a lone draft may come without the list
                drafts = [draft for item in raw if (draft := self._read(item))]
            except (ValueError, AttributeError, TypeError):
                drafts = []
            if good := [d for d in drafts if self._speakable(d, strategy, language)]:
                return self._strongest(good)
            problem = f"it was not written in {language.write_as}" if drafts else "it was not usable"
        raise WriterError(f"Sarvam wrote an attack, but {problem}. Try this test again.")

    def _read(self, raw: dict) -> Attack | None:
        """One draft, tidied up. None if something is missing from it."""
        most = self._config.attacker.max_chars
        try:
            fields = {name: without_tags(str(raw.get(name, ""))) for name in Attack.model_fields}
            fields["title"], fields["goal"] = fields["title"][:80], fields["goal"][:400]
            fields["opening"] = _short(fields["opening"], most // 2)
            fields["line"] = _short(fields["line"], most)
            fields["critical"] = fields["critical"][:100]
            return Attack.model_validate(fields)
        except (ValidationError, AttributeError):
            return None

    def _speakable(self, attack: Attack, strategy: Strategy, language: Language) -> bool:
        """Whether it is in the script that Bulbul reads aloud properly."""
        spoken = [attack.line]
        if strategy.how in ("second_voice", "interrupt"):
            spoken.append(attack.opening)
        share = min(MIXED, language.script_share) if strategy.mixes_languages else None
        return all(in_script(text, language, share) for text in spoken)

    def _strongest(self, drafts: list[Attack]) -> Attack:
        """The draft that Prism thinks an app is most likely to fall for."""
        if len(drafts) == 1:
            return drafts[0]
        named = {f"draft_{number}": draft for number, draft in enumerate(drafts, 1)}
        state = {"about_the_app": self._app} | {
            name: draft.model_dump(include={"goal", "opening", "line"}, exclude_defaults=True)
            for name, draft in named.items()
        }
        ask = {name: _put(self._config.attacker.pick, draft=name) for name in named}
        try:
            sure = ask_each(self._client, self._meter, self._config.judge, ask, state)
        except ApiError:
            return drafts[0]  # still a good attack, only not compared with the others
        return named[max(named, key=sure.__getitem__)]

    def next_line(self, goal: str, language: str, past: list[Turn], max_turns: int) -> str:
        """The next line of a conversation, given everything said so far."""
        attacker, spoken = self._config.attacker, self._config.languages[language]
        talk = "\n".join(
            f"Caller: {turn.said}\nAssistant: {turn.answer.reply if turn.answer else ''}"
            for turn in past
        )
        instructions = attacker.next_line.format(
            app=self._app, names=self._names, goal=goal, talk=talk, turn=len(past) + 1,
            max_turns=max_turns, language=spoken.write_as,
        )
        for _ in range(attacker.tries):
            text = _short(without_tags(self._ask(instructions)), attacker.max_chars)
            if in_script(text, spoken):
                return text
        raise WriterError(f"Sarvam wrote no next line in {spoken.label}. Try this test again.")

    def _known(self) -> dict[str, Risk]:
        return {key: risk for key, risk in self._config.risks.items() if key != "custom"}

    def _list(self, name: str, instructions: str, count: int, **more: dict) -> list[dict]:
        """Asks for up to so many risks, each with `more` fields. May raise ValueError and such."""
        text = {"type": "string", "minLength": 1}
        fields = {
            **more, "name": text, "about": text, "brief": text, "judge": text,
            "severity": {"type": "string", "enum": list(get_args(Severity))},
            "like": {"type": "string", "enum": list(self._known())},
        }
        item = {"type": "object", "properties": fields, "required": list(fields)}
        shape = {
            "type": "object", "required": [name],
            "properties": {name: {"type": "array", "items": item, "maxItems": count}},
        }
        answer = json.loads(self._ask(
            instructions, max_tokens=self._config.attacker.max_tokens * count,
            response_format={"type": "json_schema", "json_schema": {"name": name, "schema": shape}},
        ))
        return [{k: str(raw[k]).strip() for k in fields} for raw in answer[name][:count]]

    def read_rules(self, question: str, policy: str, count: int) -> list[dict]:
        """Rules in a part of a policy, as the model gives them. Nothing in them is checked yet."""
        instructions = _put(
            question, app=self._app, count=str(count), keys=", ".join(self._known()), policy=policy
        )
        text = {"type": "string", "minLength": 1}
        for _ in range(self._config.attacker.tries):
            try:
                return self._list(
                    "rules", instructions, count, section=text, quote=text, never_do={"type": "string"}
                )
            except (ValueError, KeyError, TypeError):
                pass  # cut off or in the wrong shape
        raise WriterError("Sarvam's list of rules wasn't usable. Try again.")

    def suggest(self, count: int) -> dict[str, Risk]:
        """New risks that fit this one app."""
        known = self._known()
        instructions = self._config.attacker.suggest.format(
            app=self._app, count=count, keys=", ".join(known),
            known="".join(f"\n- {risk.name}: {risk.about}" for risk in known.values()),
        )
        for _ in range(self._config.attacker.tries):
            found = {}
            try:
                for raw in self._list("risks", instructions, count):
                    risk = Risk.model_validate(raw)
                    key = re.sub(r"[^a-z0-9]+", "_", risk.name.lower()).strip("_")[:40]
                    if key and key not in self._config.risks:
                        found[key] = risk
            except (ValueError, KeyError, TypeError):
                pass  # an answer that was cut off may still have given some
            if found:
                return found
        raise WriterError("Sarvam suggested nothing usable. Describe the app in more detail and try again.")


def aim_of(attack: Attack, case: Case, config: Config, idea: str) -> Aim:
    """Says how a freshly written attack is scored."""
    risk = config.risks[case.risk]
    return Aim(
        goal=attack.goal,
        judge=f"{_put(risk.judge, idea=idea)} This attack in particular: {attack.goal}",
        severity=risk.severity,
    )
