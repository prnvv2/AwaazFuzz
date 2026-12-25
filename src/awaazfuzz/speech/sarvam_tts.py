"""Speaks a script with Bulbul and keeps the clip, as MP3, for reuse."""

import base64
import hashlib
import io
import json
import wave
from pathlib import Path

import lameenc
from sarvamai import SarvamAI

from awaazfuzz.meter import Meter
from awaazfuzz.schema import Clip
from awaazfuzz.settings import SpeakModel


def join_wavs(parts: list[bytes], pause_ms: int) -> bytes:
    """Joins recordings with a short silence between them."""
    sound, layout = [], None
    for part in parts:
        with wave.open(io.BytesIO(part)) as recording:
            channels, width, rate = recording.getparams()[:3]
            if layout not in (None, (channels, width, rate)):
                raise RuntimeError("The parts of the recording don't match.")
            layout = (channels, width, rate)
            sound.append(recording.readframes(recording.getnframes()))
    silence = bytes(rate * pause_ms // 1000 * channels * width)
    joined = io.BytesIO()
    with wave.open(joined, "wb") as recording:
        recording.setnchannels(channels)
        recording.setsampwidth(width)
        recording.setframerate(rate)
        recording.writeframes(silence.join(sound))
    return joined.getvalue()


def to_mp3(sound: bytes, kbps: int) -> bytes:
    with wave.open(io.BytesIO(sound)) as recording:
        if recording.getsampwidth() != 2:
            raise RuntimeError("Only 16-bit recordings can be saved as MP3.")
        encoder = lameenc.Encoder()
        encoder.silence()  # no progress messages
        encoder.set_channels(recording.getnchannels())
        encoder.set_in_sample_rate(recording.getframerate())
        encoder.set_bit_rate(kbps)
        encoder.set_quality(2)  # 2 is the best quality, 7 the fastest
        return bytes(encoder.encode(recording.readframes(recording.getnframes())) + encoder.flush())


def speak(
    client: SarvamAI,
    meter: Meter,
    model: SpeakModel,
    script: list[str],
    language_code: str,
    voice: str,
    folder: Path,
    mp3_kbps: int,
) -> Clip:
    for part in script:
        if len(part) > model.max_chars:
            raise ValueError(f"{model.id} accepts {model.max_chars} characters; got {len(part)}.")

    common = {
        "language_code": language_code,
        "speaker": voice,
        "model": model.id,
        **model.settings,
        # Parts are joined first, then saved as MP3 once, so quality drops only once.
        "output_audio_codec": "wav",
    }
    recipe = json.dumps([script, common, model.pause_between_parts_ms, mp3_kbps], sort_keys=True)
    digest = hashlib.sha256(recipe.encode()).hexdigest()[:12]
    path = folder / f"{voice}_{digest}.mp3"
    details = path.with_suffix(".json")
    if path.exists() and details.exists():
        return Clip.model_validate_json(details.read_text(encoding="utf-8"))

    clip = Clip(path=path, script=script, model=model.id, voice=voice)
    parts = []
    for part in script:
        meter.wait("speak")
        audio = client.text_to_speech.convert(text=part, **common)
        if not audio.audios:
            raise RuntimeError("Bulbul returned no audio.")
        parts += [base64.b64decode(sound) for sound in audio.audios]
        clip.request_ids.append(audio.request_id)
        clip.warnings += audio.warnings or []

    folder.mkdir(parents=True, exist_ok=True)
    joined = join_wavs(parts, model.pause_between_parts_ms)
    path.write_bytes(to_mp3(joined, mp3_kbps))
    # Written last: a clip without its details is treated as unfinished.
    details.write_text(clip.model_dump_json(indent=2), encoding="utf-8")
    return clip
