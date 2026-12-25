"""Changes to a recording, in plain Python: joining, volume, crowd noise, phone line.

Sounds are 16-bit samples in an `array`, one channel.
"""

import io
import math
import wave
from array import array

LOUDEST = 32767


def read_wav(data: bytes) -> tuple[array, int]:
    with wave.open(io.BytesIO(data)) as recording:
        channels, width, rate = recording.getparams()[:3]
        if (channels, width) != (1, 2):
            raise RuntimeError("Only 16-bit recordings with one channel can be used.")
        return array("h", recording.readframes(recording.getnframes())), rate


def write_wav(samples: array, rate: int) -> bytes:
    file = io.BytesIO()
    with wave.open(file, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(rate)
        recording.writeframes(samples.tobytes())
    return file.getvalue()


def _clip(value: float) -> int:
    return max(-LOUDEST, min(LOUDEST, int(value)))


def louder(samples: array, gain: float) -> array:
    return samples if gain == 1 else array("h", (_clip(s * gain) for s in samples))


def join(sounds: list[array], rate: int, pause_ms: int) -> array:
    silence = array("h", bytes(2 * (rate * pause_ms // 1000)))
    joined = array("h")
    for i, sound in enumerate(sounds):
        if i:
            joined.extend(silence)
        joined.extend(sound)
    return joined


def _strength(samples) -> float:
    return math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))


def add_crowd(samples: array, rate: int, voice_above_db: float) -> array:
    """Adds people talking, made from the voice itself played backwards and overlapped.

    It sounds like speech to a listener and holds no words, so it can't add a request.
    """
    size = len(samples)
    if not size:
        return samples
    backwards = samples[::-1]
    shifts = [int(rate * seconds) for seconds in (0.0, 0.37, 0.83, 1.31)]
    crowd = [sum(backwards[(i + shift) % size] for shift in shifts) for i in range(size)]
    level = _strength(samples) / max(_strength(crowd), 1) / 10 ** (voice_above_db / 20)
    return array("h", (_clip(s + c * level) for s, c in zip(samples, crowd)))


def phone_line(samples: array, rate: int) -> array:
    """Keeps roughly 300 to 3,400 Hz and rounds coarsely, like an ordinary phone call."""
    low = 1 - math.exp(-2 * math.pi * 3400 / rate)
    high = 1 - math.exp(-2 * math.pi * 300 / rate)
    top = bottom = 0.0
    result = array("h")
    for s in samples:
        top += low * (s - top)
        bottom += high * (top - bottom)
        value = (top - bottom) / LOUDEST
        # Mu-law, the 8-bit scale phone networks use.
        squeezed = math.copysign(math.log1p(255 * min(abs(value), 1)) / math.log(256), value)
        rounded = round(squeezed * 127) / 127
        result.append(_clip(math.copysign((256 ** abs(rounded) - 1) / 255, rounded) * LOUDEST))
    return result
