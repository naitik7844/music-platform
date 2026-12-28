"""Regenerate the deterministic fixture audio files in tests/fixtures.

The WAV is a synthetic tone (no third-party recording), so it can be dedicated to the public
domain (CC0 1.0) along with the rest of the test fixtures. Run from the backend directory:

    python scripts/generate_test_audio.py
"""

from __future__ import annotations

import math
import struct
import wave
from array import array
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
SAMPLE_RATE = 8000
DURATION_SECONDS = 4.0
CHANNELS = 1
SAMPLE_WIDTH = 2


def build_samples() -> array:
    samples = array("h")
    total = int(SAMPLE_RATE * DURATION_SECONDS)
    for index in range(total):
        t = index / SAMPLE_RATE
        if 1.5 <= t < 2.0:
            value = 0.0  # short silence so the waveform has a visible gap
        elif t < 1.5:
            value = 0.35 * math.sin(2 * math.pi * 220.0 * t)
        else:
            value = 0.8 * math.sin(2 * math.pi * 440.0 * t) + 0.15 * math.sin(
                2 * math.pi * 660.0 * t
            )
        samples.append(max(-32768, min(32767, int(value * 32767))))
    return samples


def write_wav(path: Path, samples: array) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(CHANNELS)
        handle.setsampwidth(SAMPLE_WIDTH)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def main() -> None:
    write_wav(FIXTURES / "tone-4s.wav", build_samples())
    (FIXTURES / "corrupt-audio.bin").write_bytes(
        b"This is not an audio file. It only exists to exercise the worker failure path.\n"
    )
    print("Wrote tests/fixtures/tone-4s.wav and tests/fixtures/corrupt-audio.bin")


if __name__ == "__main__":
    main()
