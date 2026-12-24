"""Bounded, input-only takes from the original OP-1 or an explicit line input."""

from contextlib import ExitStack, closing, contextmanager, suppress
from pathlib import Path
from threading import Event
from time import monotonic

import numpy as np
import soundfile as sf

from .files import local, new_directory

_OP1 = {"op-1", "teenage engineering op-1", "op-1 audio", "op-1 usb audio"}
_LINE = {"usb line in", "usb line input", "external line in", "external line input"}


@contextmanager
def _driver():
    try:
        import sounddevice as sd
    except (ImportError, OSError) as exc:
        raise RuntimeError(f"Audio backend unavailable: {exc}") from exc
    try:
        yield sd
    except sd.PortAudioError as exc:
        raise RuntimeError(f"Audio device unavailable: {exc}") from exc


def _sources(allowed):
    with _driver() as sd:
        devices = sd.query_devices()
    for source in devices:
        name = source["name"]
        if not name.isascii() or name.lower() not in allowed:
            continue
        channels = source["max_input_channels"]
        if channels in (1, 2) or (channels == 6 and name.lower() in _OP1):
            yield source


def inputs() -> list[str]:
    """Return only candidate OG OP-1 input names, retaining duplicates."""
    return [source["name"] for source in _sources(_OP1)]


def _select(device):
    if device is None:
        matches = list(_sources(_OP1))
    elif isinstance(device, str):
        matches = [s for s in _sources(_OP1 | _LINE) if s["name"] == device]
    else:
        raise ValueError("Select an exact input name")
    if len(matches) != 1:
        raise ValueError(
            "Expected one exact OP-1 input (USB audio needs #243+) "
            "or one explicitly named external line input"
        )
    source = matches[0]
    if type(source["index"]) is not int or source["index"] < 0:
        raise ValueError("Missing explicit audio device index")
    return source


def _take(sd, source, rate, audio, perform):
    ready = Event()
    capturing = perform is None
    done = Event()
    position = 0
    overflow = False

    def receive(data, frames, time_info, status):
        nonlocal position, overflow
        # A mono array would broadcast into both channels of a stereo take.
        # Reject a changed input layout even during the pre-playback buffer.
        if data.shape != (frames, source["max_input_channels"]):
            done.set()
            ready.set()
            raise sd.CallbackStop
        if not capturing:
            if frames > 0 and not status.input_overflow:
                ready.set()
            return
        overflow |= bool(status.input_overflow)
        count = min(frames, len(audio) - position)
        audio[position : position + count] = data[:count, : audio.shape[1]]
        position += count
        if position == len(audio):
            done.set()
            raise sd.CallbackStop

    with closing(
        sd.InputStream(
            device=source["index"],
            samplerate=rate,
            channels=source["max_input_channels"],
            dtype="float32",
            callback=receive,
        )
    ) as stream:
        stream.start()
        if perform is not None and not ready.wait(2):
            raise TimeoutError("No audio frames arrived. Performance cancelled before playback.")
        deadline = monotonic() + len(audio) / rate + 2
        if perform is not None:
            if done.is_set():
                raise RuntimeError("Incomplete audio input. Performance cancelled before playback.")
            capturing = True
            perform()
        from .device import check_cancel

        while not done.wait(min(0.05, max(0, deadline - monotonic()))):
            check_cancel()
            if monotonic() >= deadline:
                raise TimeoutError("Audio input stalled before the take finished")
        check_cancel()
    if position != len(audio):
        raise RuntimeError("Incomplete audio input")
    return overflow


def record(
    destination: Path, seconds: float, *, perform=None, device: str | None = None, for_patch=False
) -> dict:
    """Reserve a new WAV, start capture, then optionally run a synchronous performance."""
    if destination.suffix.lower() != ".wav":
        raise ValueError("Expected a new local .wav destination")
    if type(seconds) not in (int, float) or not 0 < seconds <= 360:
        raise ValueError("Expected a positive duration up to 360 seconds")
    if perform is not None and not callable(perform):
        raise TypeError("Expected a synchronous performance callback")
    source = _select(device)
    rate = int(source["default_samplerate"])
    if for_patch and rate not in (44100, 48000):
        raise ValueError("Sample patches need a 44100 or 48000 Hz source")
    # op1r 84 puts main L/R first, followed by four separate tape tracks.
    channels = min(2, source["max_input_channels"])
    frames = round(seconds * rate)
    if not 1 <= rate <= 96000 or frames < 1:
        raise ValueError("Expected at least one frame at up to 96000 Hz")
    audio = np.empty((frames, channels), dtype="float32")
    with (
        local(destination, writing=True) as file,
        sf.SoundFile(file, "w", rate, channels, format="WAV", subtype="PCM_16") as output,
    ):
        # Device indices may change while the destination is being prepared.
        if _select(device) != source:
            raise ValueError("Audio input changed during preflight")
        with _driver() as sd:
            overflow = _take(sd, source, rate, audio, perform)
        if for_patch and overflow:
            # Abort inside the exclusive file context so only this failed WAV is discarded.
            raise RuntimeError("Incomplete audio input. Overflow during sample capture.")
        peak = float(np.abs(audio).max())
        if not np.isfinite(peak):
            raise ValueError("Nonfinite input samples")
        rms = float(np.sqrt(np.mean(np.square(audio), dtype=np.float64)))
        np.clip(audio, -1, 32767 / 32768, out=audio)
        output.write(audio)
    return {
        "path": str(destination),
        "device": source["name"],
        "format": "WAV",
        "subtype": "PCM_16",
        "sample_rate": rate,
        "channels": channels,
        "frames": frames,
        "duration": frames / rate,
        "peak": peak,
        "rms": rms,
        "clipping": peak >= 32767 / 32768,
        "empty": peak == 0,
        "low_signal": peak < 0.001,
        "overflow": overflow,
    }


_RATE = 44100
_CHANNELS = ("master_l", "master_r", "track1", "track2", "track3", "track4")


def _six_inputs(stack, source, frames):
    from . import device

    if source is not None:
        with local(source) as file, sf.SoundFile(file) as wav:
            if wav.format not in ("WAV", "WAVEX") or wav.channels != 6 or wav.samplerate != _RATE:
                raise ValueError("Expected a six-channel WAV at 44100 Hz")
            if wav.frames != frames:
                raise ValueError("WAV frame count must match the requested duration")
            audio = wav.read(frames, dtype="float32")
            if len(audio) != frames:
                raise ValueError("Incomplete WAV input")
            return audio, None

    selected = _select(None)
    if selected["max_input_channels"] != 6 or selected["default_samplerate"] != _RATE:
        raise ValueError("Expected one six-channel OP-1 USB input at 44100 Hz")
    inp, out = stack.enter_context(device.connection())
    if not out.op1r or out.op1r["version"] != 84:
        raise ValueError("Multitrack capture requires a live op1r 84 IDENT reply")
    device.ignore_clock(inp)
    audio = np.empty((frames, 6), dtype="float32")
    if _select(None) != selected:
        raise ValueError("Audio input changed during preflight")
    with _driver() as sd:
        if _take(sd, selected, _RATE, audio, None):
            raise RuntimeError("Audio input overflow. Discarded incomplete take.")
    return audio, selected["name"]


def _level(samples):
    peak = float(np.abs(samples).max())
    if not np.isfinite(peak):
        raise ValueError("Nonfinite input samples")
    dc = float(np.mean(samples, dtype=np.float64))
    ac = float(np.std(samples, dtype=np.float64))
    return {"peak": peak, "dc": dc, "ac_rms": ac, "usable_signal": ac >= 0.001}


def multitrack(output: Path, seconds: float, *, source: Path | None = None) -> dict:
    """Capture one USB pass into a new directory, or split an exact-duration local WAV."""
    from . import device

    if type(seconds) not in (int, float) or not 0 < seconds <= 360 or round(seconds * _RATE) < 1:
        raise ValueError("Expected at least one frame and up to 360 seconds")
    frames = round(seconds * _RATE)
    paths = {name: output / f"{name}.wav" for name in ("master", *_CHANNELS[2:])}
    new_directory(output)
    try:
        with ExitStack() as stack:
            # Keep all five exclusive files open for rollback through the last check.
            files = [stack.enter_context(local(path, writing=True)) for path in paths.values()]
            device.check_cancel()
            audio, name = _six_inputs(stack, source, frames)
            levels = {}
            for label, channel in zip(_CHANNELS, audio.T, strict=True):
                device.check_cancel()
                levels[label] = _level(channel)
            for file, samples in zip(files, (audio[:, :2], *audio.T[2:]), strict=True):
                device.check_cancel()
                sf.write(file, samples, _RATE, format="WAV", subtype="FLOAT")
                file.seek(0)
                info = sf.info(file)
                if info.frames != frames or info.channels != (2 if samples.ndim == 2 else 1):
                    raise RuntimeError("Incomplete multitrack WAV output")
            device.check_cancel()
    except BaseException:
        with suppress(OSError):
            output.rmdir()
        raise

    quiet = [label for label, level in levels.items() if not level["usable_signal"]]
    return {
        "output": str(output),
        "source": str(source) if source is not None else None,
        "device": name,
        "sample_rate": _RATE,
        "frames": frames,
        "duration": frames / _RATE,
        "files": {label: str(path) for label, path in paths.items()},
        "levels": levels,
        "warning": (
            f"Little or no AC signal on {', '.join(quiet)}. Check USB routing. "
            "Tape may be stopped, tracks empty, or the signal DC only."
            if quiet
            else None
        ),
    }
