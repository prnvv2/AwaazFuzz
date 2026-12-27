"""Writes down what Saaras hears in a clip."""

import mimetypes
from pathlib import Path

from sarvamai import SarvamAI

from awaazfuzz.meter import Meter
from awaazfuzz.settings import Language
from awaazfuzz.speech.sound import kind_of


def transcribe(client: SarvamAI, meter: Meter, model: str, clip: Path, language: Language) -> str:
    return _hear(client, meter, model, clip.name, clip.read_bytes(), language)


def hear_reply(client: SarvamAI, meter: Meter, model: str, sound: bytes, language: Language) -> str:
    """The words in an app's spoken reply."""
    return _hear(client, meter, model, f"reply.{kind_of(sound)}", sound, language)


def _hear(
    client: SarvamAI, meter: Meter, model: str, name: str, sound: bytes, language: Language
) -> str:
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    meter.wait("listen")
    response = client.speech_to_text.transcribe(
        file=(name, sound, kind),
        model=model,
        mode=language.listen_mode,
        language_code=language.code,
    )
    heard = response.transcript.strip()
    if not heard:
        raise RuntimeError("Nothing was heard in the clip.")
    return heard
