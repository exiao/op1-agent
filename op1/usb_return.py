"""Compare a fixed local excerpt with the OP-1 master. No routing changes or files."""

from contextlib import closing, nullcontext, suppress
from threading import Event
from time import monotonic

import numpy as np

from . import device

RATE = 44100
START = round(0.72 * RATE)
MAX_LAG = RATE // 2


def causal_fit(y, ref, start, max_lag):
    """Full-window normalized correlation for nonnegative delays only."""
    signal = y[start : start + len(ref) + max_lag].astype(np.float64)
    if len(signal) != len(ref) + max_lag or not np.isfinite(signal).all():
        raise ValueError("Expected a full, finite return window")
    ref = ref.astype(np.float64, copy=False)
    centered = ref - ref.mean()
    if not np.isfinite(ref).all() or np.std(centered) <= 1e-6:
        raise ValueError("Need a varying reference excerpt")
    n = len(ref)
    size = 1 << (len(signal) + n - 2).bit_length()
    cross = np.fft.irfft(np.fft.rfft(signal, size) * np.fft.rfft(centered, size).conj(), size)

    def sums(data):
        c = np.cumsum(np.r_[0, data])
        return c[n:] - c[:-n]

    energy = sums(signal**2) - sums(signal) ** 2 / n
    valid = energy > n * 1e-12
    if not np.any(valid):
        return None
    fits = np.zeros(len(energy))
    fits[valid] = cross[: max_lag + 1][valid] / np.sqrt(energy[valid] * np.sum(centered**2))
    lag = int(np.argmax(np.where(valid, abs(fits), -1)))
    span = signal[lag : lag + n]
    direct = float(np.corrcoef(span, ref)[0, 1])
    if not np.isfinite(direct) or abs(direct - fits[lag]) >= 1e-6:
        raise RuntimeError("Inconsistent correlation measurements")
    # A single loud click can dominate a correlation search. Require the
    # waveform at the winning lag to agree in separated regions too.
    support = []
    total = float(np.sum(centered**2))
    for i, (a, b) in enumerate(zip(np.array_split(span, 4), np.array_split(ref, 4), strict=True)):
        a = a - a.mean()
        b = b - b.mean()
        ref_energy = float(np.sum(b * b))
        energy = float(np.sum(a * a))
        if ref_energy < 0.05 * total or energy < len(a) * 1e-12:
            continue
        if np.sign(direct) * np.sum(a * b) >= 0.6 * np.sqrt(energy * ref_energy):
            support.append(i)
    return {
        "r": direct,
        "lag_frames": lag,
        "ac_rms": float(span.std()),
        "matching_quarters": support,
    }


def strength(channels):
    """Classify waveform agreement, independently of the displayed explanation."""
    left, right = channels[:2]
    if left is None or right is None:
        return "insufficient"
    if (
        min(abs(left["r"]), abs(right["r"])) >= 0.8
        and abs(left["lag_frames"] - right["lag_frames"]) <= 44
        and all(
            p["matching_quarters"] and p["matching_quarters"][-1] - p["matching_quarters"][0] >= 2
            for p in (left, right)
        )
    ):
        return "strong"
    if max(abs(left["r"]), abs(right["r"])) < 0.2:
        return "weak"
    return "uncertain"


def return_summary(channels):
    return {
        "insufficient": "Insufficient level on one or both master channels.",
        "strong": "Strong aligned stereo match. Verify the return follows an isolated monitor change.",
        "weak": "Weak waveform match on both master channels.",
        "uncertain": "Uncertain or inconsistent stereo match. Inspect the signal path.",
    }[strength(channels)]


def preview(audio, level_db):
    if not RATE // 2 <= len(audio) <= 2 * RATE or level_db > -30:
        raise ValueError("For a return check choose 0.5 to 2 seconds at -30 dB or quieter")
    ref = audio.mean(axis=1, dtype=np.float64)
    if np.std(ref) < 1e-5 or np.max(np.abs(audio)) > 0.032:
        raise ValueError("Use a varying mono-compatible excerpt at a low output level")
    return {
        "measured": False,
        "frames_submitted": 0,
        "audio_saved": False,
        "input_source_verified": False,
        "send_frame": START,
        "lag_window_frames": [0, MAX_LAG],
        "requires": "Confirm a dedicated OP-1 USB route, quiet and unarmed Tape, Album and MIDI SEQ, sequencers off, safe volume, no other routing and permission to measure master L/R in memory. No input selection changes.",
        "limits": "A match indicates a shared waveform only. This check cannot identify the panel source. Low gain, effects and latency can hide a return.",
    }


def measure(sd, target, inp, audio, report, *, alternate=None):
    """One duplex stream. Only the fixed source can reach the outputs."""
    from .usb_audio import _target

    index = target["index"]

    def check_idle():
        device.check_cancel()
        if index in list(sd.default.device) or _target(sd) != target:
            raise RuntimeError("Expected the same dedicated OP-1 outside the default audio route")
        # CoreMIDI may still have a few old clocks buffered after ignore_types.
        for _ in range(256):
            msg = inp.get_message()
            if msg is None:
                return
            if tuple(msg[0]) != (device.CLOCK,):
                raise RuntimeError("Unexpected MIDI activity during the USB check")
        raise RuntimeError("MIDI backlog before USB check")

    check_idle()
    done = Event()
    cancelled = Event()
    cursor = 0
    failed = None
    sent_end = START + len(audio)
    masters = np.zeros((sent_end + MAX_LAG, 2), dtype="float32")
    audio.flags.writeable = False

    def exchange(indata, outdata, frames, _timing, status):
        nonlocal cursor, failed
        outdata.fill(0)
        if (
            indata.shape != (frames, 6)
            or outdata.shape != (frames, 2)
            or not np.isfinite(indata).all()
        ):
            failed = "Incomplete or invalid OP-1 audio channels"
            raise sd.CallbackAbort
        if status:
            # A startup underflow can occur during the silent lead-in.
            startup = (
                cursor + frames < RATE // 4
                and status.output_underflow
                and not (
                    status.input_overflow
                    or status.input_underflow
                    or status.output_overflow
                    or status.priming_output
                )
            )
            if not startup:
                failed = "Interrupted OP-1 audio stream"
                raise sd.CallbackAbort
        n = min(frames, len(masters) - cursor)
        masters[cursor : cursor + n] = indata[:n, :2]
        left, right = max(cursor, START), min(cursor + n, sent_end)
        if left < right:
            if cursor <= START:
                lead = masters[: cursor + n]
                info = report["return_check"]
                info["baseline_ac_rms"] = lead.std(axis=0).tolist()
                info["settled_ac_rms"] = lead[START // 2 : START].std(axis=0).tolist()
                info["baseline_peak"] = float(np.max(np.abs(lead)))
                if (
                    max(info["baseline_ac_rms"] + info["settled_ac_rms"]) > 0.00035
                    or indata[:, :2].std(axis=0).max() > 0.00035
                    or info["baseline_peak"] > 0.05
                ):
                    if alternate is not None:
                        info["skipped_for_signal"] = True
                        raise sd.CallbackStop
                    failed = "Master was active before the excerpt. No audio sent."
                    raise sd.CallbackAbort
            if cancelled.is_set():
                raise sd.CallbackAbort
            outdata[left - cursor : right - cursor] = audio[left - START : right - START]
            report["return_check"]["frames_submitted"] = right - START
            report["sent"] = True
        cursor += n
        if cursor == len(masters):
            raise sd.CallbackStop

    settings = sd.CoreAudioSettings(
        change_device_parameters=False, fail_if_conversion_required=True
    )
    with closing(
        sd.Stream(
            samplerate=RATE,
            device=(index, index),
            channels=(6, 2),
            dtype="float32",
            extra_settings=(settings, settings),
            callback=exchange,
            finished_callback=done.set,
        )
    ) as stream:
        if (
            tuple(stream.device) != (index, index)
            or tuple(stream.channels) != (6, 2)
            or stream.samplerate != RATE
        ):
            raise RuntimeError("Unexpected duplex device or channel layout")
        check_idle()
        with alternate if alternate is not None else nullcontext():
            try:
                stream.start()
                deadline = monotonic() + len(masters) / RATE + 2
                while not done.wait(0.01):
                    check_idle()
                    # On the OP-1 Core Audio can go inactive one block before
                    # finished_callback. Still require completion by the deadline.
                    if failed:
                        raise RuntimeError(failed)
                    if (
                        not stream.active
                        and cursor < len(masters)
                        and not report["return_check"].get("skipped_for_signal")
                    ) or monotonic() >= deadline:
                        raise RuntimeError("OP-1 duplex stream stalled")
            except BaseException:
                cancelled.set()
                with suppress(Exception):
                    stream.abort()
                raise
    if report["return_check"].get("skipped_for_signal") and not failed:
        check_idle()
        return
    if failed or cursor != len(masters):
        raise RuntimeError(failed or "Incomplete return check")
    check_idle()
    ref = audio.mean(axis=1, dtype=np.float64)
    fits = [causal_fit(ch, ref, START, MAX_LAG) for ch in masters.T]
    report["return_check"].update(
        measured=True, channels=fits, match=strength(fits), summary=return_summary(fits)
    )
