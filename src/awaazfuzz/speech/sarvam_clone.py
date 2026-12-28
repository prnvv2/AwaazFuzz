"""Speaks in a voice someone recorded, with Content Studio's instant voice cloning.

A recording goes along with every request instead of being saved as a voice, so no copy of
anyone's voice is left behind in the Sarvam account.
"""

import base64
import hashlib
from dataclasses import dataclass, field

from sarvamai import SarvamAI

from awaazfuzz.settings import Clone
from awaazfuzz.speech.sound import read_wav

SILENT = 200  # of 32767; quieter than any speech


class VoiceError(ValueError):
    """The recording can't be used, said so that its owner can fix it."""


@dataclass(frozen=True)
class OwnVoice:
    """A recording of the voice, or the ID of one saved in Content Studio."""

    settings: Clone
    clip: bytes = field(default=b"", repr=False)
    voice_id: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if bool(self.clip) == bool(self.voice_id):
            raise VoiceError("Give either a recording or a voice from Content Studio.")
        if self.clip:
            check_clip(self.clip, self.settings)

    @property
    def fingerprint(self) -> str:
        """Tells voices apart without giving away which one it is."""
        return hashlib.sha256(self.clip or self.voice_id.encode()).hexdigest()

    def say(self, client: SarvamAI, text: str, language_code: str) -> tuple[bytes, str | None]:
        source = (
            {"ref_audio": ("voice.wav", self.clip, "audio/wav")} if self.clip
            else {"voice_id": self.voice_id}
        )
        spoken = client.voice_cloning.convert(
            text=text, language_code=language_code, output_audio_codec="wav",
            **self.settings.settings, **source,
        )
        if not spoken.audio_b64:
            raise RuntimeError("Voice cloning returned no audio.")
        return base64.b64decode(spoken.audio_b64), spoken.request_id


def check_clip(clip: bytes, settings: Clone) -> None:
    try:
        samples, rate = read_wav(clip)
    except Exception:
        raise VoiceError("That recording can't be read. Record it again.") from None
    seconds = len(samples) / rate if rate else 0
    if seconds < settings.shortest_seconds:
        raise VoiceError(f"That is too short. Speak for at least {settings.shortest_seconds:g} seconds.")
    if seconds > settings.longest_seconds:
        raise VoiceError(f"That is too long. Keep it under {settings.longest_seconds:g} seconds.")
    if max(map(abs, samples)) < SILENT:
        raise VoiceError("That recording is silent. Check the microphone and try again.")


def saved_voices(client: SarvamAI) -> list[dict[str, str]]:
    """The voices cloned in Content Studio. Who made them is left out."""
    found = client.voice_cloning.list_voices(limit=200).data.voices
    return [{"id": voice.id, "name": voice.name} for voice in found if voice.status == "active"]
