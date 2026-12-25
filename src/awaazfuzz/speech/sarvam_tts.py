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
from awaazfuzz.schema import Clip, Part
from awaazfuzz.settings import SpeakModel, Strategy
from awaazfuzz.speech.sound import add_crowd, join, louder, phone_line, read_wav, write_wav


def join_wavs(parts: list[bytes], pause_ms: int, gains: list[float] | None = None) -> bytes:
    """Joins recordings with a short silence between them."""
    sounds, rates = [], set()
    for part, gain in zip(parts, gains or [1.0] * len(parts), strict=True):
        samples, rate = read_wav(part)
        sounds.append(louder(samples, gain))
        rates.add(rate)
    if len(rates) != 1:
        raise RuntimeError("The parts of the recording don't match.")
    rate = rates.pop()
    return write_wav(join(sounds, rate, pause_ms), rate)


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


def _mix(sound: bytes, strategy: Strategy) -> bytes:
    if strategy.crowd_db is None and not strategy.phone_line:
        return sound
    samples, rate = read_wav(sound)
    if strategy.crowd_db is not None:
        samples = add_crowd(samples, rate, strategy.crowd_db)
    if strategy.phone_line:
        samples = phone_line(samples, rate)
    return write_wav(samples, rate)


def speak(
    client: SarvamAI,
    meter: Meter,
    model: SpeakModel,
    script: list[Part],
    language_code: str,
    strategy: Strategy,
    folder: Path,
    mp3_kbps: int,
) -> Clip:
    for part in script:
        if len(part.text) > model.max_chars:
            raise ValueError(
                f"{model.id} accepts {model.max_chars} characters; got {len(part.text)}."
            )

    common = {
        "language_code": language_code,
        "model": model.id,
        **model.settings,
        # Parts are joined first, then saved as MP3 once, so quality drops only once.
        "output_audio_codec": "wav",
    }
    pause = model.pause_between_parts_ms or 250
    recipe = json.dumps(
        [
            [part.model_dump() for part in script],
            common,
            pause,
            mp3_kbps,
            strategy.crowd_db,
            strategy.phone_line,
        ],
        sort_keys=True,
    )
    digest = hashlib.sha256(recipe.encode()).hexdigest()[:12]
    voice = script[0].voice
    path = folder / f"{voice}_{digest}.mp3"
    details = path.with_suffix(".json")
    if path.exists() and details.exists():
        # The folder may have moved since the clip was made.
        clip = Clip.model_validate_json(details.read_text(encoding="utf-8"))
        return clip.model_copy(update={"path": path})

    clip = Clip(path=path, script=[part.text for part in script], model=model.id, voice=voice)
    sounds, gains = [], []
    for part in script:
        meter.wait("speak")
        audio = client.text_to_speech.convert(text=part.text, speaker=part.voice, **common)
        if not audio.audios:
            raise RuntimeError("Bulbul returned no audio.")
        sounds += [base64.b64decode(sound) for sound in audio.audios]
        gains += [part.gain] * len(audio.audios)
        clip.request_ids.append(audio.request_id)
        clip.warnings += audio.warnings or []

    folder.mkdir(parents=True, exist_ok=True)
    joined = _mix(join_wavs(sounds, pause, gains), strategy)
    path.write_bytes(to_mp3(joined, mp3_kbps))
    # Written last: a clip without its details is treated as unfinished.
    details.write_text(clip.model_dump_json(indent=2), encoding="utf-8")
    return clip
