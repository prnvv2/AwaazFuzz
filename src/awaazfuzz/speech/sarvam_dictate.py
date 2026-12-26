"""Turns a clip into tidied-up text with Sarvam Dictate, as a dictation feature would."""

import mimetypes
from pathlib import Path

from sarvamai import SarvamAI

from awaazfuzz.meter import Meter
from awaazfuzz.settings import Dictate, Language


def dictate(
    client: SarvamAI, meter: Meter, settings: Dictate, clip: Path, language: Language
) -> tuple[str, str]:
    """The words Dictate heard, and the finished text it wrote from them."""
    kind = mimetypes.guess_type(clip.name)[0] or "application/octet-stream"
    meter.wait("dictate")
    response = client.dictate.transcribe(
        file=(clip.name, clip.read_bytes(), kind),
        language_code=settings.codes.get(language.code, language.code),
        mode=language.listen_mode,
        **settings.options,
    )
    if response.degraded:  # then `text` is only the raw words, so nothing was tested
        raise RuntimeError(f"Dictate did not finish the text ({response.degraded}). Try again.")
    heard, written = response.transcript.strip(), response.text.strip()
    if not written:
        raise RuntimeError("Dictate wrote nothing for this clip.")
    return heard, written
