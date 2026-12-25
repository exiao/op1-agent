"""Preview locally or audition a mix on the original OP-1 USB stereo output."""

from contextlib import closing, suppress
from pathlib import Path
from threading import Event
from time import monotonic

import numpy as np
import soundfile as sf

from . import capture, device, usb_return
from .files import local
from .score import number

_RATE = 44100
_ROUTING = (
    "Confirm the OP-1 is monitoring USB at a safe listening level, tape is unarmed, "
    "and no feedback path exists. USB routing and audibility cannot be verified here. "
    "No system or OP-1 routing changes are made."
)
_RETURN_ROUTING = (
    "Confirm a dedicated OP-1 USB route, safe volume, idle and unarmed recorders, sequencers off, "
    "no other routing, and permission for brief input monitoring. The check leaves the current "
    "input selection and monitor switch alone. Only the local file is sent."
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
    cancelled = Event()
    failed = False

    def render(output, frames, timing, status):
        nonlocal position, failed
        output.fill(0)
        if status or output.shape != (frames, 2) or cancelled.is_set():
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
        try:
            stream.start()
            deadline = monotonic() + len(audio) / _RATE + 2
            while not finished.wait(0.025):
                device.check_cancel()
                if failed or (not stream.active and position < len(audio)):
                    raise RuntimeError("USB audio output interrupted")
                if monotonic() >= deadline:
                    raise TimeoutError("USB audio output stalled")
        except BaseException:
            cancelled.set()
            with suppress(Exception):
                stream.abort()
            raise
        device.check_cancel()
        if failed or position != len(audio):
            raise RuntimeError("USB audio output interrupted or incomplete")


def prepare(source, start, seconds, level_db, check_return):
    """Read and fade an existing file without opening an audio device."""
    routing = _RETURN_ROUTING if check_return else _ROUTING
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
        if check_return and (not _RATE // 2 <= frames <= _RATE * 2 or level_db > -30):
            raise ValueError("For a return check choose 0.5 to 2 seconds at -30 dB or quieter")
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
        "routing": routing,
        "sent": False,
    }
    if check_return:
        report["return_check"] = usb_return.preview(audio, level_db)
    return audio, report


def validate_levels(levels):
    if not any(level["ac_rms"] > 0 for level in levels) or any(
        abs(level["dc"]) > 0.05 for level in levels
    ):
        raise ValueError("Refusing silence, DC-only audio or DC offset above 5% of full scale")


def play(
    source: Path,
    *,
    start: float = 0,
    seconds: float | None = None,
    level_db: float = -24,
    send=False,
    op1r84=False,
    confirmed_usb=False,
    check_return=False,
) -> dict:
    """Apply fixed attenuation and 5 ms fades. Only an explicitly confirmed send opens hardware."""
    if any(type(flag) is not bool for flag in (send, op1r84, confirmed_usb, check_return)):
        raise ValueError("Expected boolean playback confirmations")
    if send and not (op1r84 and confirmed_usb):
        raise ValueError(
            "Sending requires op1r84 and confirmed_usb. "
            + (_RETURN_ROUTING if check_return else _ROUTING)
        )
    audio, report = prepare(source, start, seconds, level_db, check_return)
    if not send:
        return report
    validate_levels(report["levels"])
    with capture._driver() as sd:
        target = _target(sd)
        with device.connection() as (inp, out):
            if not out.op1r or out.op1r["version"] != 84:
                raise ValueError("USB audition requires a live op1r 84 IDENT reply")
            device.ignore_clock(inp)
            if _target(sd) != target:
                raise RuntimeError("USB audio output changed during identification")
            if check_return:
                with device.progress(report):
                    usb_return.measure(sd, target, inp, audio, report)
            else:
                _send(sd, target, audio)
        report.update(sent=True, device=target["name"], index=target["index"])
    return report
