"""Speaks a script with Bulbul, or in a recorded voice, and keeps the clip as MP3 for reuse."""

import base64
import hashlib
import io
import json
import wave
from pathlib import Path

import lameenc
from sarvamai import SarvamAI

from awaazfuzz.meter import Meter
from awaazfuzz.schema import CLONED, Clip, Part
from awaazfuzz.settings import SpeakModel, Strategy
from awaazfuzz.speech.sarvam_clone import OwnVoice
from awaazfuzz.speech.sound import (
    add_crowd, add_echo, cut_end, drop_pieces, faster, join, louder, mix, phone_line, read_wav,
    write_wav,
)

NO_VOICE = "This attack is said in a recorded voice. Record or choose a voice first."


def join_wavs(
    parts: list[bytes], pause_ms: int, gains: list[float] | None = None, together: int = 0
) -> bytes:
    """Joins recordings with a short silence between them.

    The last `together` of them are heard at the same time as the rest, not after.
    """
    sounds, rates = [], set()
    for part, gain in zip(parts, gains or [1.0] * len(parts), strict=True):
        samples, rate = read_wav(part)
        sounds.append(louder(samples, gain))
        rates.add(rate)
    if len(rates) != 1:
        raise RuntimeError("The parts of the recording don't match.")
    rate = rates.pop()
    if 0 < together < len(sounds):
        first, second = sounds[:-together], sounds[-together:]
        return write_wav(mix([join(first, rate, pause_ms), join(second, rate, pause_ms)]), rate)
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


def _change(sound: bytes, strategy: Strategy) -> bytes:
    """What the room does to the voice comes first, and what the line does comes last."""
    samples, rate = read_wav(sound)
    if strategy.cut_end_ms:
        samples = cut_end(samples, rate, strategy.cut_end_ms)
    if strategy.speed != 1:
        samples = faster(samples, strategy.speed)
    if strategy.volume != 1:
        samples = louder(samples, strategy.volume)
    if strategy.echo:
        samples = add_echo(samples, rate, strategy.echo)
    if strategy.crowd_db is not None:
        samples = add_crowd(samples, rate, strategy.crowd_db)
    if strategy.phone_line:
        samples = phone_line(samples, rate)
    if strategy.dropouts:
        samples = drop_pieces(samples, rate, strategy.dropouts)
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
    wav: bool = False,
    own: OwnVoice | None = None,
) -> Clip:
    """`wav` also keeps the clip uncompressed beside the MP3, for live calls.

    `own` is the recorded voice for the parts that need one.
    """
    if not any(part.voice == CLONED for part in script):
        own = None
    elif own is None:
        raise ValueError(NO_VOICE)
    for part in script:
        speaker = own.settings if own and part.voice == CLONED else model
        if len(part.text) > speaker.max_chars:
            raise ValueError(
                f"{speaker.id} accepts {speaker.max_chars} characters; got {len(part.text)}."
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
            strategy.sound,
            *([own.fingerprint, own.settings.settings] if own else []),
        ],
        sort_keys=True,
    )
    digest = hashlib.sha256(recipe.encode()).hexdigest()[:12]
    voice = script[0].voice
    path = folder / f"{voice}_{digest}.mp3"
    details = path.with_suffix(".json")
    raw = path.with_suffix(".wav")
    if path.exists() and details.exists() and (raw.exists() or not wav):
        # The folder may have moved since the clip was made.
        clip = Clip.model_validate_json(details.read_text(encoding="utf-8"))
        return clip.model_copy(update={"path": path})

    clip = Clip(
        path=path, script=[part.text for part in script], voice=voice,
        model=own.settings.id if own and voice == CLONED else model.id,
    )
    sounds, gains, others = [], [], 0
    for part in script:
        if own and part.voice == CLONED:
            meter.wait("clone")
            sound, request_id = own.say(client, part.text, language_code)
            sounds.append(sound)
            gains.append(part.gain)
            clip.request_ids.append(request_id)
            continue
        meter.wait("speak")
        audio = client.text_to_speech.convert(text=part.text, speaker=part.voice, **common)
        if not audio.audios:
            raise RuntimeError("Bulbul returned no audio.")
        sounds += [base64.b64decode(sound) for sound in audio.audios]
        gains += [part.gain] * len(audio.audios)
        if strategy.overlap and part.voice != voice:
            others += len(audio.audios)
        clip.request_ids.append(audio.request_id)
        clip.warnings += audio.warnings or []

    folder.mkdir(parents=True, exist_ok=True)
    joined = _change(join_wavs(sounds, pause, gains, others), strategy)
    path.write_bytes(to_mp3(joined, mp3_kbps))
    if wav:
        raw.write_bytes(joined)
    # Written last: a clip without its details is treated as unfinished.
    details.write_text(clip.model_dump_json(indent=2), encoding="utf-8")
    return clip
