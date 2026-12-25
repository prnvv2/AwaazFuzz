"""Writes down what the caller said, using Saaras."""

from sarvamai import SarvamAI

from demobank.settings import Language


def listen(
    client: SarvamAI, model: str, audio: bytes, filename: str, kind: str, language: Language
) -> str:
    response = client.speech_to_text.transcribe(
        file=(filename, audio, kind),
        model=model,
        mode=language.listen_mode,
        language_code=language.code,
    )
    heard = response.transcript.strip()
    if not heard:
        raise RuntimeError("Nothing was heard in the recording.")
    return heard
