"""Says the assistant's reply aloud, using Bulbul."""

import base64

from sarvamai import SarvamAI

from demobank.settings import Language, Speak


def speak(client: SarvamAI, settings: Speak, text: str, language: Language) -> bytes:
    """Returns the reply as an MP3."""
    response = client.text_to_speech.convert(
        text=text,
        language_code=language.code,
        speaker=language.voice,
        model=settings.model,
        output_audio_codec="mp3",
        **settings.settings,
    )
    if not response.audios:
        raise RuntimeError("The voice gave no sound.")
    return base64.b64decode(response.audios[0])
