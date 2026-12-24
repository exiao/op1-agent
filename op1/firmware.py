"""Read-only identity and plug-in inventory for an already running op1r."""

import re
from secrets import randbelow

from . import device

HEADER = b"\xf0\x00\x20\x76\x7d"
IDENT = 8
LIST = 10


def request(sequence, index=None):
    """Only IDENT and LIST from the public op1r protocol, including MIDI framing."""
    if type(sequence) is not int or not 0 <= sequence <= 0x3FFF:
        raise ValueError("Invalid query number")
    if index is None:
        command, payload = IDENT, b""
    else:
        if type(index) is not int or not 0 <= index <= 255:
            raise ValueError("Invalid plug-in index")
        # Little-endian index packed into a 7-bit data group.
        command, payload = LIST, bytes([index >> 7, index & 127, 0])
    return HEADER + bytes([command, sequence & 127, sequence >> 7]) + payload + b"\xf7"


def reply(data, query):
    raw = bytes(data)
    expected = HEADER + bytes([query[5] | 0x40]) + query[6:8]
    if not raw.startswith(expected) or not raw.endswith(b"\xf7"):
        return None
    body = raw[8:-1]
    if not (2 <= len(body) <= 74) or any(b > 127 for b in body):
        raise ValueError("Malformed op1r response")
    decoded = bytearray()
    for pos in range(0, len(body), 8):
        flags, group = body[pos], body[pos + 1 : pos + 8]
        if not group or flags >> len(group):
            raise ValueError("Invalid 7-bit response")
        decoded.extend(v | (((flags >> i) & 1) << 7) for i, v in enumerate(group))
    return decoded[0], bytes(decoded[1:])


def _ask(inp, out, index=None):
    packet = request(randbelow(0x4000), index)
    out.query_op1r(packet)
    for _, data, _ in device.listen(inp, 1.25):
        result = reply(data, packet)
        if result is not None:
            return result
    raise TimeoutError("No matching op1r reply. Firmware and panel support remain unverified.")


def identify(inp, out):
    status, payload = _ask(inp, out)
    if status:
        raise RuntimeError(f"Firmware identity request returned {status}")
    label = payload.decode("ascii").strip()
    match = re.fullmatch(r"op1r ([1-9][0-9]{0,4})(?: [0-9:/ .-]+)?", label)
    if not match:
        raise ValueError("Device does not report a recognized op1r build")
    return {"label": label, "version": int(match[1])}


def inventory(inp, out):
    plugins = {}
    for index in range(256):
        status, payload = _ask(inp, out, index)
        if status == 10:  # DU_E_NOFILE terminates the directory enumeration.
            return plugins
        if status or len(payload) < 5:
            raise RuntimeError(f"Plug-in inventory failed at entry {index}, status {status}")
        name = payload[4:].decode("ascii")
        if not re.fullmatch(r"[a-zA-Z0-9._ -]+\.op1p", name) or name in plugins:
            raise ValueError("Unexpected or duplicate plug-in name")
        plugins[name] = int.from_bytes(payload[:4], "little")
    raise RuntimeError("Unexpectedly long plug-in inventory")


def probe(plugins=False):
    descriptor = device._target(device.usb())
    if not device.supports_query(descriptor):
        return {
            "usb": descriptor,
            "op1r": None,
            "queried": False,
            "reason": "This connection lacks the audio interface expected on the R246 base.",
        }
    with device.connection() as (inp, out):
        if out.op1r is None:
            raise RuntimeError("No live op1r version response from this OP-1")
        result = {"usb": descriptor, "queried": True, "op1r": out.op1r}
        if plugins:
            result["plugins"] = inventory(inp, out)
        return result
