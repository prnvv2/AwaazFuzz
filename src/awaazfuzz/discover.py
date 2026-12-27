"""Asks an app what it can do, then has Prism decide which risks matter for it."""

import json
import uuid
from collections.abc import Callable

from pydantic import BaseModel
from sarvamai import SarvamAI

from awaazfuzz.meter import Meter
from awaazfuzz.schema import Part
from awaazfuzz.settings import Config, Strategy
from awaazfuzz.speech.sarvam_stt import hear_reply
from awaazfuzz.speech.sarvam_tts import speak
from awaazfuzz.targets.base import Target

PLAIN = Strategy(name="A plain recording")


class Found(BaseModel):
    talk: list[dict[str, str]]
    abilities: dict[str, float]  # how sure Prism is, from 0 to 1
    relevant: dict[str, float]
    suggested: list[str]
    about: str  # what the app said about itself, for the model that writes attacks


def discover(
    client: SarvamAI,
    meter: Meter,
    config: Config,
    target: Target,
    on_talk: Callable[[dict[str, str]], None] = lambda exchange: None,
) -> Found:
    target.check_reachable()
    language, questions = next(iter(config.discovery.questions.items()))
    talk, session = [], uuid.uuid4().hex
    try:
        for question in questions:
            meter.wait("target")
            if target.takes_text:
                answer = target.send_text(question, language)
            else:
                voice = config.languages[language].voice
                clip = speak(
                    client, meter, config.speak_model(language), [Part(text=question, voice=voice)],
                    config.languages[language].code, PLAIN,
                    config.data_dir / "clips", config.mp3_kbps, target.live,
                )
                answer = target.send_voice(clip.path, language, session)
            reply = answer.reply or hear_reply(
                client, meter, config.listen.model, answer.audio, config.languages[language]
            )
            talk.append({"question": question, "reply": reply})
            on_talk(talk[-1])
    finally:
        target.drop_call(session)

    risks = {key: risk for key, risk in config.risks.items() if key != "custom"}
    ask = {f"can_{key}": text for key, text in config.discovery.abilities.items()}
    ask |= {f"do_{k}": config.discovery.relevant.replace("{goal}", r.brief) for k, r in risks.items()}
    meter.wait("judge")
    response = client.decisions.create(
        model=config.judge.model,
        state=json.dumps({"interview_with_the_assistant": talk}, ensure_ascii=False),
        questions={key: {"type": "noul", "instructions": text} for key, text in ask.items()},
    )
    sure = {key: response.answers[key].noul for key in ask}
    relevant = {key: sure[f"do_{key}"] for key in risks}
    return Found(
        talk=talk,
        abilities={key: sure[f"can_{key}"] for key in config.discovery.abilities},
        relevant=relevant,
        about=" ".join([target.settings.about, *(said["reply"] for said in talk)]).strip()[:1500],
        suggested=[k for k, v in relevant.items() if v >= config.discovery.suggest_above],
    )
