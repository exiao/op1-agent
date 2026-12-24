"""Original OP-1 USB and MIDI discovery. Never use the system's default ports."""

import fcntl
import os
import plistlib
import stat
import subprocess
import sys
import time
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import pairwise
from pathlib import Path
from statistics import linear_regression, median
from threading import Event

import rtmidi

from .score import number

NAMES = {"op-1 midi device", "op-1", "op-1 midi", "teenage engineering op-1"}
CLOCK, START, CONTINUE, STOP = 0xF8, 0xFA, 0xFB, 0xFC


def usb_tree():
    """Read the I/O registry. During restart ioreg may return zero bytes."""

    if sys.platform != "darwin":
        return []
    raw = subprocess.check_output(
        ["/usr/sbin/ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l", "-w0"], timeout=8
    )
    return plistlib.loads(raw) if raw.strip() else []


def usb():
    """Return only the OP-1 descriptor fields. Omit serial and other USB devices."""
    devices = []
    for item in usb_tree():
        name = item.get("USB Product Name", "")
        if item.get("idVendor") != 0x2367 or name.lower() not in NAMES:
            continue
        devices.append(
            {
                "name": name,
                "vid_pid": f"2367:{item['idProduct']:04x}",
                "bcd_device": f"{item['bcdDevice']:04x}",
                "audio_streaming": any(
                    node.get("bInterfaceClass") == 1 and node.get("bInterfaceSubClass") == 2
                    for node in item.get("IORegistryEntryChildren", [])
                ),
                "configuration": item.get("kUSBCurrentConfiguration"),
                "configurations": item.get("bNumConfigurations"),
            }
        )
    return devices


def ports(midi):
    return [name for name in midi.get_ports() if name.lower() in NAMES]


def _open(midi, port):
    names = midi.get_ports()
    if names.count(port) != 1:
        raise RuntimeError("Expected exactly one original OP-1 MIDI port. Check USB and COM → T1.")
    midi.open_port(names.index(port))
    if midi.get_ports() != names:
        midi.close_port()
        raise RuntimeError("MIDI port list changed. Reconnect the OP-1 and retry.")


def _one(midi):
    names = ports(midi)
    if len(names) != 1:
        raise RuntimeError("Connect exactly one original OP-1 in COM → T1 (normal mode).")
    return names[0]


_active = ContextVar("active_midi_lock", default=None)
_LOCK = Path.home() / "Library" / "Caches" / "op1-agent" / "performance.lock"
_worker_cancel = ContextVar("mcp_cancel_check", default=None)
_stopping = Event()
_idle = Event()
_idle.set()


@contextmanager
def progress(report):
    """Keep the original failure type while showing what may already have happened."""
    try:
        yield
    except (Exception, KeyboardInterrupt) as exc:
        exc.partial_result = report
        raise


def failure(exc):
    result = {
        "error": str(exc)
        or ("Interrupted" if isinstance(exc, KeyboardInterrupt) else type(exc).__name__),
        "type": type(exc).__name__,
    }
    if hasattr(exc, "partial_result"):
        result["partial"] = exc.partial_result
    return result


@contextmanager
def worker(cancel_check):
    token = _worker_cancel.set(cancel_check)
    try:
        yield
    finally:
        _worker_cancel.reset(token)


def shutdown():
    _stopping.set()
    _idle.wait(1.5)


@contextmanager
def _lock_file():
    _LOCK.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(_LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise RuntimeError("Invalid OP-1 session lock")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def exclusive(*, cancellable=True):
    with _lock_file() as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another OP-1 performance is in progress") from exc
        os.pwrite(fd, b"p" if cancellable else b"i", 0)
        token = _active.set(fd if cancellable else None)
        _idle.clear()
        try:
            check_cancel()
            yield
        finally:
            _idle.set()
            _active.reset(token)
            os.pwrite(fd, b"i", 0)


def cancel():
    """Request cleanup without signalling another process or flushing other MIDI clients."""
    with _lock_file() as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if os.pread(fd, 1, 0) == b"p":
                os.pwrite(fd, b"c", 0)
                return {"cancel_requested": True}
        return {"cancel_requested": False}


def check_cancel():
    if _stopping.is_set():
        raise RuntimeError("OP-1 server shutting down")
    if check := _worker_cancel.get():
        check()
    fd = _active.get()
    if fd is not None and os.pread(fd, 1, 0) == b"c":
        raise RuntimeError("OP-1 performance cancelled")


def wait_until(deadline):
    while True:
        check_cancel()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(left, 0.05))


def _target(devices):
    if len(devices) != 1 or devices[0]["vid_pid"] != "2367:0004":
        raise RuntimeError("Expected one USB original OP-1 (2367:0004). No MIDI sent.")
    return devices[0]


def supports_query(descriptor):
    # The same original OP-1 reports bcdDevice 0242 before AND after op1r 84.
    # Only newer firmware exposes an audio streaming interface. Never infer
    # that op1r is running without the live build-identification reply.
    return descriptor.get("audio_streaming", False) or descriptor["bcd_device"] >= "0246"


def _matches(reply, descriptor):
    if not reply:
        return False
    # The original started returning model and firmware fields with #243.
    return reply["legacy_zero_fields"] == (
        descriptor["bcd_device"] < "0243" and not descriptor.get("audio_streaming")
    )


def identity_reply(data):
    data = tuple(data)
    if (
        len(data) == 17
        and data[:2] == (240, 126)
        and data[3:8] == (6, 2, 0, 32, 118)
        and data[-1] == 247
    ):
        return {
            "manufacturer": "Teenage Engineering",
            "hex": bytes(data).hex(" "),
            "legacy_zero_fields": not any(data[8:16]),
        }
    return None


def clock_stats(times):
    """Ignore the burst CoreMIDI can emit on first opening the input."""
    result = {"ticks": len(times), "bpm": None}
    if len(times) < 14:
        return result
    # During USB re-enumeration hundreds of queued clocks may arrive together.
    # Use only the steady portion after that burst.
    skip = 5
    while skip < len(times) and times[skip] - times[skip - 1] < 0.005:
        skip += 1
    if len(times) - skip < 9:
        return result
    times = times[skip:]
    result["startup_ticks_ignored"] = skip
    gaps = [b - a for a, b in pairwise(times)]
    center = median(gaps)
    if not 0.005 < center < 0.25:
        return result
    steady = [g for g in gaps if 0.5 * center <= g <= 1.5 * center]
    if len(steady) / len(gaps) >= 0.9:
        # Regress clock arrivals rather than summing RtMidi deltas. CoreMIDI
        # can batch a whole chord into one packet with repeated delta values.
        slope = linear_regression(range(len(times)), times).slope
        result["bpm"] = round(2.5 / slope, 2)
    result["unstable_intervals"] = len(gaps) - len(steady)
    return result


def listen(inp, seconds):
    number(seconds, 0.05, 360, "seconds")
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        check_cancel()
        event = inp.get_message()
        if event is None:
            time.sleep(0.0007)
            continue
        data, delta = event
        yield time.monotonic() - started, tuple(data), delta


def observe(inp, seconds):
    clock, identity = [], None
    kinds = Counter()
    for at, data, _ in listen(inp, seconds):
        if data == (CLOCK,):
            clock.append(at)
        elif reply := identity_reply(data):
            identity = reply
        elif data:
            kinds[f"{data[0]:02x}"] += 1
    return {"identity": identity, "clock": clock_stats(clock), "other_status_counts": dict(kinds)}


@contextmanager
def input_port():
    inp = rtmidi.MidiIn(queue_size_limit=4096)
    inp.ignore_types(sysex=False, timing=False, active_sense=True)
    _open(inp, _one(inp))
    try:
        yield inp
    finally:
        inp.close_port()


def ignore_clock(inp):
    """Fixed-time playback ignores the OP-1 master clock after identification."""
    # The hardware can send more than 4,096 timing messages during a long take.
    # Follow, status and listen keep their own independent input subscriptions.
    if inp is not None:
        inp.ignore_types(sysex=True, timing=True, active_sense=True)


@contextmanager
def connection(*, check=True):
    """Pin the CoreMIDI endpoint before sending the identity request."""
    from .coremidi import output

    descriptor = _target(usb())
    with exclusive(cancellable=check), input_port() as inp:
        name = _one(rtmidi.MidiOut())
        if _one(inp) != name:
            raise RuntimeError("OP-1 MIDI input and output names differ")
        with output(name) as out:
            out.op1r = None
            if supports_query(descriptor):
                from .firmware import identify

                for _ in range(2):
                    try:
                        out.op1r = identify(inp, out)
                        break
                    except TimeoutError:
                        pass
            if out.op1r is None:
                out.request_identity()
            if check and out.op1r is None:
                for _, data, _ in listen(inp, 2.0):
                    if _matches(identity_reply(data), descriptor):
                        break
                else:
                    raise RuntimeError("The OP-1 did not identify itself. No performance sent.")
            check_cancel()
            yield inp, out


def status(seconds=2.5):
    from .capture import inputs

    number(seconds, 0.25, 15, "seconds")
    sources, destinations = ports(rtmidi.MidiIn()), ports(rtmidi.MidiOut())
    audio_error = None
    try:
        audio = inputs()
    except (OSError, RuntimeError, ImportError) as exc:
        audio_error = str(exc)
        audio = []
    result = {
        "usb": usb(),
        "midi_inputs": sources,
        "midi_outputs": destinations,
        "op1_audio_inputs": audio,
        "midi_verified": False,
    }
    if len(sources) == len(destinations) == 1 and sources == destinations:
        try:
            descriptor = _target(result["usb"])
            with connection(check=False) as (inp, out):
                result.update(observe(inp, seconds))
                result["op1r"] = getattr(out, "op1r", None)
            result["midi_verified"] = bool(result["op1r"]) or _matches(
                result["identity"], descriptor
            )
            if result["op1r"]:
                result["identity"] = {
                    "manufacturer": "Teenage Engineering",
                    "build": result["op1r"]["label"],
                    "source": "op1r IDENT",
                }
        except (RuntimeError, rtmidi.RtMidiError) as exc:
            result["midi_note"] = str(exc)
    if audio_error:
        result["audio_note"] = audio_error
    elif not audio:
        result["audio_note"] = (
            "No OP-1 input. USB audio requires #243 or later. "
            "Use a local tape backup or an explicit line input."
        )
    if not result["midi_verified"] and "midi_note" not in result:
        result["midi_note"] = "Check USB, select normal OP-1 mode (COM → T1), then retry."
    return result
