"""Writes down what Saaras hears in a clip."""

import mimetypes
from pathlib import Path

from sarvamai import SarvamAI

from awaazfuzz.meter import Meter
from awaazfuzz.settings import Language


def transcribe(client: SarvamAI, meter: Meter, model: str, clip: Path, language: Language) -> str:
    kind = mimetypes.guess_type(clip.name)[0] or "application/octet-stream"
    meter.wait("listen")
    response = client.speech_to_text.transcribe(
        file=(clip.name, clip.read_bytes(), kind),
        model=model,
        mode=language.listen_mode,
        language_code=language.code,
    )
    heard = response.transcript.strip()
    if not heard:
        raise RuntimeError("Nothing was heard in the clip.")
    return heard
