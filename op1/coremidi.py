"""Pin one CoreMIDI endpoint for identity, immediate output and timestamped playback."""

import ctypes as ct
import struct
from contextlib import contextmanager

Ptr, U32, U64 = ct.c_void_p, ct.c_uint32, ct.c_uint64


def _framework(name):
    return ct.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")


def _fn(lib, name, result, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = result, args
    return f


def _require(status):
    if status:
        raise OSError(f"CoreMIDI error {status}")


_midi = _framework("CoreMIDI")
_cf = _framework("CoreFoundation")
_host_time = _fn(_framework("CoreAudio"), "AudioConvertNanosToHostTime", U64, U64)
_create_string = _fn(_cf, "CFStringCreateWithCString", Ptr, Ptr, ct.c_char_p, U32)
_equal = _fn(_cf, "CFEqual", ct.c_bool, Ptr, Ptr)
_release = _fn(_cf, "CFRelease", None, Ptr)
_create = _fn(_midi, "MIDIClientCreate", ct.c_int32, Ptr, Ptr, Ptr, ct.POINTER(U32))
_dispose = _fn(_midi, "MIDIClientDispose", ct.c_int32, U32)
_port = _fn(_midi, "MIDIOutputPortCreate", ct.c_int32, U32, Ptr, ct.POINTER(U32))
_count = _fn(_midi, "MIDIGetNumberOfDestinations", ct.c_size_t)
_dest = _fn(_midi, "MIDIGetDestination", U32, ct.c_size_t)
_property = _fn(_midi, "MIDIObjectGetStringProperty", ct.c_int32, U32, Ptr, ct.POINTER(Ptr))
_display = Ptr.in_dll(_midi, "kMIDIPropertyDisplayName")
_init = _fn(_midi, "MIDIEventListInit", Ptr, Ptr, ct.c_int32)
_add = _fn(_midi, "MIDIEventListAdd", Ptr, Ptr, ct.c_size_t, Ptr, U64, ct.c_size_t, ct.POINTER(U32))
_send = _fn(_midi, "MIDISendEventList", ct.c_int32, U32, U32, Ptr)


def _destination(target):
    matches = []
    for index in range(_count()):
        endpoint = _dest(index)
        name = Ptr()
        if not _property(endpoint, _display, ct.byref(name)) and name:
            try:
                if _equal(name, target):
                    matches.append(endpoint)
            finally:
                _release(name)
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one matching CoreMIDI destination")
    return matches[0]


class TimedOutput:
    def __init__(self, port, endpoint):
        self.port, self.endpoint = port, endpoint
        self.data = (U32 * 512)()

    def send_at(self, packet, when=0):
        # MIDI 1.0 Universal MIDI Packets, group 0. No raw SysEx on this path.
        if not 1 <= len(packet) <= 3 or packet[0] == 0xF0:
            raise ValueError("Expected a short MIDI message")
        group = 0x10 if packet[0] >= 0xF0 else 0x20
        word = int.from_bytes(bytes((group, *packet)).ljust(4, b"\0"), "big")
        self._emit((U32 * 1)(word), when)

    def request_identity(self):
        # Complete SysEx7 in group zero, four data bytes 7E 7F 06 01.
        self._emit((U32 * 2)(0x30047E7F, 0x06010000), 0)

    def query_op1r(self, packet):
        """Send a fixed read-only version or inventory request as two SysEx7 packets."""
        from .firmware import request

        if len(packet) not in (9, 12):
            raise ValueError("Invalid op1r query")
        index = None if len(packet) == 9 else packet[9] + 128 * packet[8]
        if packet != request(packet[6] + 128 * packet[7], index):
            raise ValueError("Only op1r version and inventory queries are allowed")
        body = packet[1:-1]
        part1 = bytes((0x30, 0x16)) + body[:6]
        part2 = bytes((0x30, 0x30 | (len(body) - 6))) + body[6:].ljust(6, b"\0")
        self._emit((U32 * 4)(*struct.unpack(">4I", part1 + part2)), 0)

    def _emit(self, words, when):
        cursor = _init(self.data, 1)
        # CPython's macOS monotonic clock and MIDITimeStamp share mach_absolute_time.
        stamp = _host_time(round(when * 1e9)) if when else 0
        if not _add(self.data, ct.sizeof(self.data), cursor, stamp, len(words), words):
            raise RuntimeError("Could not encode MIDI packet")
        _require(_send(self.port, self.endpoint, self.data))

    def send_message(self, packet):
        self.send_at(packet)


@contextmanager
def output(name):
    label = _create_string(None, b"OP-1 agent", 0x08000100)
    target = _create_string(None, name.encode(), 0x08000100)
    client, port = U32(), U32()
    try:
        _require(_create(label, None, None, ct.byref(client)))
        _require(_port(client, label, ct.byref(port)))
        yield TimedOutput(port, _destination(target))
    finally:
        if client:
            _dispose(client)
        _release(label)
        _release(target)
