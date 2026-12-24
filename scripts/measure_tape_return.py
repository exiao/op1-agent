"""Find the strongest absolute correlation per channel, retaining its sign.

Delay is relative to the selected source window. Positive means the take lags.
Require at least half the window and 1e-6 AC RMS in both overlapping signals.
Mono channels are reused when paired with stereo. Levels are linear RMS.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf

RATE = 44100


def read(path, start, length, formats):
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    with sf.SoundFile(path, "r") as f:
        if f.format not in formats or f.samplerate != RATE or f.channels not in (1, 2):
            raise ValueError(f"Expected mono/stereo 44100 Hz {'/'.join(formats)}: {path}")
        if start >= len(f):
            raise ValueError(f"No frames at requested start: {path}")
        f.seek(start)
        data = f.read(min(length, len(f) - start), always_2d=True)
    if not np.isfinite(data).all():
        raise ValueError(f"Nonfinite samples: {path}")
    return data


def measure(take, source, search):
    minimum = (len(source) + 1) // 2
    lag = np.arange(max(-search, minimum - len(source)), min(search, len(take) - minimum) + 1)
    a, b = np.maximum(lag, 0), np.maximum(-lag, 0)
    n = np.minimum(len(take) - a, len(source) - b)

    # Prefix sums give local means and energies for each overlap.
    def stats(x, start):
        def totals(values):
            prefix = np.r_[0.0, np.cumsum(values)]
            return prefix[start + n] - prefix[start]

        total = totals(x)
        energy = totals(x * x)
        return total, energy - total**2 / n

    tx, ex = stats(take, a)
    ty, ey = stats(source, b)
    valid = (ex >= n * 1e-12) & (ey >= n * 1e-12)
    if not valid.any():
        return None

    size = 1 << (len(take) + len(source) - 2).bit_length()
    cross = np.fft.irfft(np.fft.rfft(take, size) * np.fft.rfft(source, size).conj(), size)
    covariance = cross[lag] - tx * ty / n
    scores = np.zeros(len(lag))
    scores[valid] = covariance[valid] / np.sqrt(ex[valid] * ey[valid])
    i = np.where(valid, abs(scores), -1).argmax()
    x, y = take[a[i] : a[i] + n[i]], source[b[i] : b[i] + n[i]]
    return {
        "correlation": round(float(np.clip(scores[i], -1, 1)), 8),
        "delay_samples": int(lag[i]),
        "delay_seconds": round(float(lag[i]) / RATE, 9),
        "overlap_samples": int(n[i]),
        "take_rms": float(np.sqrt(np.mean(x * x))),
        "source_rms": float(np.sqrt(np.mean(y * y))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("take", type=Path, help="observed WAV")
    parser.add_argument("source", type=Path, help="AIFF or WAV reference")
    parser.add_argument("--start", type=float, default=0, help="source start in seconds")
    parser.add_argument("--seconds", type=float, default=2, help="source window duration")
    parser.add_argument("--search", type=float, default=5, help="maximum absolute delay in seconds")
    args = parser.parse_args()
    try:
        if args.start < 0 or args.search < 0:
            parser.error("start and search must be nonnegative")
        start, length, search = (round(t * RATE) for t in (args.start, args.seconds, args.search))
        if length < 4:
            parser.error("select at least four samples")
        wav = ("WAV", "WAVEX", "RF64")
        source = read(args.source, start, length, (*wav, "AIFF"))
        take = read(args.take, 0, length + search, wav)
        if len(source) != length or len(take) * 2 < length:
            parser.error("need a full source window and at least half that duration in the take")
    except (ValueError, OverflowError, OSError, sf.SoundFileError) as error:
        parser.error(str(error))

    channels = []
    for i in range(max(take.shape[1], source.shape[1])):
        channels.append(measure(take[:, i % take.shape[1]], source[:, i % source.shape[1]], search))
    print(
        json.dumps(
            {"source_start_samples": start, "window_samples": length, "channels": channels},
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
