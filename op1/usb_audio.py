"""Preview locally or audition a mix on the original OP-1 USB stereo output."""

from contextlib import closing
from pathlib import Path
from threading import Event
from time import monotonic

import numpy as np
import soundfile as sf

from . import capture, device
from .files import local
from .score import number

_RATE = 44100
_ROUTING = (
    "Confirm the OP-1 is monitoring USB at a safe listening level, tape is unarmed, "
    "and no feedback path exists. USB routing and audibility cannot be verified here. "
    "No system or OP-1 routing changes are made."
)


def _target(sd):
    matches = [
        dict(d)
        for d in sd.query_devices()
        if d["name"].isascii()
        and d["name"].lower() in capture._OP1
        and (d["max_input_channels"] or d["max_output_channels"])
    ]
    if len(matches) != 1:
        raise ValueError("Expected one original OP-1 USB audio device for both input and output")
    target = matches[0]
    if (
        type(target["index"]) is not int
        or target["index"] < 0
        or target["max_input_channels"] != 6
        or target["max_output_channels"] != 2
        or target["default_samplerate"] != _RATE
        or sd.query_hostapis(target["hostapi"])["name"] != "Core Audio"
    ):
        raise ValueError(
            "Expected an indexed Core Audio OP-1 with 6 inputs and 2 outputs at 44100 Hz"
        )
    return target


def _send(sd, target, audio):
    position = 0
    finished = Event()
    failed = False

    def render(output, frames, timing, status):
        nonlocal position, failed
        output.fill(0)
        if status or output.shape != (frames, 2):
            failed = True
            raise sd.CallbackAbort
        count = min(frames, len(audio) - position)
        output[:count] = audio[position : position + count]
        position += count
        if position == len(audio):
            raise sd.CallbackStop

    settings = sd.CoreAudioSettings(
        change_device_parameters=False, fail_if_conversion_required=True
    )
    with closing(
        sd.OutputStream(
            device=target["index"],
            samplerate=_RATE,
            channels=2,
            dtype="float32",
            callback=render,
            finished_callback=finished.set,
            extra_settings=settings,
        )
    ) as stream:
        if (
            stream.device != target["index"]
            or stream.channels != 2
            or stream.samplerate != _RATE
            or _target(sd) != target
        ):
            raise RuntimeError("USB audio output changed before playback")
        device.check_cancel()
        stream.start()
        deadline = monotonic() + len(audio) / _RATE + 2
        while not finished.wait(0.025):
            device.check_cancel()
            if failed or not stream.active:
                raise RuntimeError("USB audio output interrupted")
            if monotonic() >= deadline:
                raise TimeoutError("USB audio output stalled")
        device.check_cancel()
        if failed or position != len(audio):
            raise RuntimeError("USB audio output interrupted or incomplete")


def play(
    source: Path,
    *,
    start: float = 0,
    seconds: float | None = None,
    level_db: float = -24,
    send=False,
    op1r84=False,
    confirmed_usb=False,
) -> dict:
    """Apply fixed attenuation and 5 ms fades. Only an explicitly confirmed send opens hardware."""
    if any(type(flag) is not bool for flag in (send, op1r84, confirmed_usb)):
        raise ValueError("Expected boolean playback confirmations")
    if send and not (op1r84 and confirmed_usb):
        raise ValueError("Sending requires op1r84 and confirmed_usb. " + _ROUTING)
    number(level_db, -96, -12, "level_db")
    with local(source) as file, sf.SoundFile(file) as wav:
        if (
            wav.format not in ("WAV", "WAVEX", "AIFF", "FLAC")
            or wav.subtype
            not in ("PCM_U8", "PCM_S8", "PCM_16", "PCM_24", "PCM_32", "FLOAT", "DOUBLE")
            or wav.samplerate != _RATE
            or wav.channels not in (1, 2)
        ):
            raise ValueError("Expected a native 44100 Hz mono or stereo WAV, AIFF or FLAC")
        offset = round(number(start, 0, wav.frames / _RATE, "start") * _RATE)
        frames = (
            wav.frames - offset
            if seconds is None
            else round(number(seconds, 0, 360, "seconds") * _RATE)
        )
        if not 3 <= frames <= 360 * _RATE or offset + frames > wav.frames:
            raise ValueError("Select 3 frames through 360 seconds within the file")
        wav.seek(offset)
        audio = wav.read(frames, always_2d=True, dtype="float32")
        if len(audio) != frames:
            raise ValueError("Incomplete audio file")

    levels = [capture._level(channel) for channel in audio.T]
    peak = max(level["peak"] for level in levels)
    if peak > 1:
        raise ValueError("Source peak exceeds full scale")
    fade = min(round(0.005 * _RATE), frames // 2)
    ramp = np.linspace(0, 1, fade, dtype="float32")[:, None]
    audio *= 10 ** (level_db / 20)
    audio[:fade] *= ramp
    audio[-fade:] *= ramp[::-1]
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    report = {
        "source": str(source),
        "start": offset / _RATE,
        "duration": frames / _RATE,
        "frames": frames,
        "sample_rate": _RATE,
        "levels": levels,
        "peak": peak,
        "level_db": level_db,
        "output_peak": float(np.abs(audio).max()),
        "routing": _ROUTING,
        "sent": False,
    }
    if not send:
        return report
    if not any(level["ac_rms"] > 0 for level in levels) or any(
        abs(level["dc"]) > 0.05 for level in levels
    ):
        raise ValueError("Refusing silence, DC-only audio or DC offset above 5% of full scale")
    with capture._driver() as sd:
        target = _target(sd)
        with device.connection() as (inp, out):
            if not out.op1r or out.op1r["version"] != 84:
                raise ValueError("USB audition requires a live op1r 84 IDENT reply")
            device.ignore_clock(inp)
            if _target(sd) != target:
                raise RuntimeError("USB audio output changed during identification")
            _send(sd, target, audio)
        report.update(sent=True, device=target["name"], index=target["index"])
    return report
