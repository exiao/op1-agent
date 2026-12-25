"""Optional op1r 84 profile. Stock OP-1 receives none of these panel gestures."""

import time

import rtmidi

from . import device, firmware
from .score import number

# Panel key IDs in physical order. CC = scanned key ID + 5. The first three
# sound buttons are not contiguous with 4–8 in the Live controller map.
SLOTS = (50, 51, 52, 21, 22, 23, 24, 25)
KEYS = {
    "synth": 7,
    "drum": 8,
    "tape": 9,
    "mixer": 10,
    "tempo": 6,
    "seq": 26,
    "play": 39,
    "stop": 40,
    "input": 48,
}
ENCODERS = {"blue": 102, "green": 103, "white": 104, "orange": 105}
PARAMS = {
    "engine": (12, 7),
    "envelope": (20, 4),
    "lfo": (24, 8),
    "fx": (40, 7),
    "drum_engine": (33, 4),
    "drum_target": (37, 1),
    "drum_fx": (48, 7),
    "drum_lfo": (56, 8),
    "drum_envelope": (78, 4),
    "master_fx": (70, 7),
    "volume": (102, 4),
    "pan": (106, 4),
    "mute": (110, 4),
    "aux": (114, 4),
    "tape_level": (118, 1),
    "crossfade": (119, 1),
    "scene": (85, 2),
}
TAPE = {
    "loop_in": (50,),
    "loop_out": (51,),
    "loop_toggle": (52,),
    "loop_take": (43, 52),
    "home": (40, 41),
    "end": (40, 42),
    "next_bar": (43, 42),
    "previous_bar": (43, 41),
    "split": (17,),
    "join": (43, 17),
    "lift": (15,),
    "drop": (16,),
}
WRITES = {
    "split",
    "join",
    "lift",
    "drop",
    "copy",
    "record",
    "loop_in",
    "loop_out",
    "loop_toggle",
    "loop_take",
}
MIXER = {"volume", "pan", "mute", "aux", "tape_level"}
SOUND = set(PARAMS) - MIXER
PAGES = {"clock": (43, 5), "seq_browser": (43, 26), "input_page": (43, 48), "midi_seq": (26, 9)}
_INPUT_CAUTION = (
    "Check Tape or Mixer first. On a sampler the input key can enter sample recording. "
    "USB feedback reports neither source nor monitoring. CC118 is tape level."
)
_CAUTIONS = {
    "input": _INPUT_CAUTION,
    "input_page": _INPUT_CAUTION,
    "midi_seq": (
        "SEQ + Tape requests the view only. An earlier MIDI arm may still be active. "
        "Enabling MIDI SEQ can write its private song even before recording."
    ),
    "copy": (
        "Copy sends Lift then Drop. Lift removes the source before Drop. "
        "An interrupted operation can leave an empty region."
    ),
    "record": "This records audio to Tape. Never use this command to arm MIDI SEQ.",
}


def required_flags(action):
    if action in {"scene", "crossfade"}:
        return ["allow_sound_edit", "allow_mix_edit"]
    if action in {"play", "home", "end", "next_bar", "previous_bar"}:
        return ["allow_transport"]
    if action in {"input", "input_page", "midi_seq"}:
        return ["allow_panel_edit"]
    if action in WRITES:
        return ["allow_tape_edit"]
    if action in MIXER:
        return ["allow_mix_edit"]
    if action in SOUND:
        return ["allow_sound_edit"]
    if action in ENCODERS:
        return ["allow_panel_edit"]
    return []


def authorize(actions, permissions):
    required = {f for a in actions for f in required_flags(a)}
    missing = sorted(f for f in required if permissions.get(f) is not True)
    if missing:
        raise ValueError(
            "Confirm the current page, routing, authorization and backup before changes. Required: "
            + " ".join("--" + f.replace("_", "-") for f in missing)
        )


def plan(action, *, value=None, index=None, channel=1, param_channel=None):
    ch = number(channel, 1, 16, "keys channel", True) - 1
    packets = []

    def cc(key, amount, delay=0.045, status=0xB0 + ch):
        packets.append(((status, key, amount), delay))

    def tap(*codes):
        for code in codes:
            cc(code, 127)
        for code in reversed(codes):
            cc(code, 0)

    if action not in PARAMS and (index is not None or param_channel is not None):
        raise ValueError("index and param_channel are for parameters only")
    if action in PARAMS:
        pc = number(param_channel, 1, 16, "explicit parameter channel", True) - 1
        if pc == ch:
            raise ValueError("Choose a parameter channel separate from the key channel")
        base, count = PARAMS[action]
        offset = number(index if index is not None else 1, 1, count, "parameter index", True) - 1
        cc(
            base + offset,
            number(value, 0, 23 if action == "drum_target" else 127, "value", True),
            status=0xB0 + pc,
        )
    elif action in ENCODERS:
        amount = number(value, -63, 63, "encoder detents", True)
        if not amount:
            raise ValueError("Choose a positive or negative encoder movement")
        cc(ENCODERS[action], amount & 127)
    elif action in ("synth", "drum"):
        tap(KEYS[action])
        if value is not None:
            tap(SLOTS[number(value, 1, 8, "slot", True) - 1])
    elif action == "track":
        tap(KEYS["tape"])
        tap(10 + number(value, 1, 4, "track", True))
    elif action == "record":
        seconds = number(value, 0.1, 360, "record length in seconds")
        tap(KEYS["tape"])
        cc(38, 127)
        cc(39, 127)
        cc(39, 0)
        cc(38, 0, max(0, seconds - 0.09))
        tap(40)
    elif value is not None:
        raise ValueError("This action takes no value")
    elif action in ("disk", "com_op1"):
        # The maintainer's tools/op1tape.py requests COM, waits for the page, then T3.
        for code, down in [
            (43, True),
            (49, True),
            (49, False),
            (43, False),
            (13 if action == "disk" else 11, True),
            (13 if action == "disk" else 11, False),
        ]:
            cc(code, 127 if down else 0, 2.08 if code == 43 and not down else 0.08)
    elif action in KEYS:
        tap(KEYS[action])
    elif action in PAGES:
        tap(*PAGES[action])
    elif action in TAPE or action == "copy":
        tap(KEYS["tape"])
        if action == "copy":
            tap(15)
            tap(16)
        else:
            tap(*TAPE[action])
    else:
        raise ValueError("Unknown action. See op1 remote --help.")
    return packets


def remote(
    action,
    *,
    value=None,
    index=None,
    channel=1,
    param_channel=None,
    send=False,
    op1r84=False,
    allow_tape_edit=False,
    allow_sound_edit=False,
    allow_mix_edit=False,
    allow_panel_edit=False,
    allow_transport=False,
    confirmed_channel=False,
):
    if type(send) is not bool or type(op1r84) is not bool:
        raise ValueError("send and op1r84 must be booleans")
    packets = plan(action, value=value, index=index, channel=channel, param_channel=param_channel)
    result = {
        "sent": False,
        "requires": "Community op1r 84, configured CC channels. Unsupported on stock.",
        "action": action,
        "edits_tape": action in WRITES,
        "required_permissions": required_flags(action),
        "effect_verified": False,
        "requires_live_param_feedback": action in PARAMS,
        "requires_physical_help_tap": action in ENCODERS,
        "routing_check": "Verify KEYS on the panel. PARAM must be off or on a distinct channel. A misrouted slot, Shift or transport key can change a sound.",
        "packets": [bytes(msg).hex(" ") for msg, _ in packets],
    }
    if action in _CAUTIONS:
        result["caution"] = _CAUTIONS[action]
    if not send:
        return result
    if not op1r84:
        raise ValueError("Only use --op1r84 after verifying that op1r 84 is installed on the OP-1")
    authorize(
        [action],
        {
            "allow_sound_edit": allow_sound_edit,
            "allow_panel_edit": allow_panel_edit,
            "allow_transport": allow_transport,
            "allow_mix_edit": allow_mix_edit,
            "allow_tape_edit": allow_tape_edit,
        },
    )
    if action in PARAMS and confirmed_channel is not True:
        raise ValueError(
            "Parameter changes require --confirmed-channel after checking PARAM CH and KEYS"
        )
    devices = device.usb()
    if len(devices) != 1 or not device.supports_query(devices[0]):
        raise ValueError(
            "Panel commands blocked. Requires a verified op1r 84 installation on #246."
        )
    with device.progress(result), device.connection() as (inp, out):
        build = out.op1r if isinstance(out.op1r, dict) else firmware.identify(inp, out)
        if build["version"] != 84:
            raise ValueError("Panel commands blocked. The running firmware is not op1r 84.")
        result["firmware"] = build["label"]
        if action in PARAMS:
            from .feedback import verify_channel

            result["channel_evidence"] = verify_channel(inp, param_channel, channel)
        if action in ENCODERS:
            from .feedback import verify_keys

            result["keys_evidence"] = verify_keys(inp, channel)
        if action == "record":
            device.ignore_clock(inp)
        result["gesture_attempted"] = True
        _gesture(out, packets, action, channel, progress=result)
    result["sent"] = True
    result.pop("recovery", None)
    return result


def _gesture(out, packets, action, channel, *, progress=None):
    held = []
    recording = False
    try:
        for msg, delay in packets:
            if action not in PARAMS and action not in ENCODERS and msg[2]:
                held.append(msg[:2])
            if progress is not None and action == "copy" and msg[1:] == (15, 127):
                progress["recovery"] = (
                    "Lift may have removed the source clip. Inspect the tape and clipboard "
                    "before moving the head or sending anything else. Do not retry blindly."
                )
            if action == "record" and msg[1:] == (39, 127):
                recording = True
            out.send_message(msg)
            if progress is not None:
                progress.update(sent=True, packets_sent=progress.get("packets_sent", 0) + 1)
            if progress is not None and action == "copy" and msg[1:] == (16, 0):
                progress["recovery"] = (
                    "Lift and Drop were sent. Check the source clip and tape position before continuing."
                )
            if msg[:2] in held and not msg[2]:
                held.remove(msg[:2])
            if msg[1:] == (40, 0):
                recording = False
            device.wait_until(time.monotonic() + delay)
    finally:
        cleanup = [(status, cc, 0) for status, cc in reversed(held)]
        if recording:
            status = 0xB0 + channel - 1
            cleanup.extend([(status, 40, 127), (status, 40, 0)])
        failures = []
        for msg in cleanup:
            try:
                out.send_message(msg)
                time.sleep(0.045)
            except (OSError, RuntimeError, rtmidi.RtMidiError) as exc:
                failures.append(str(exc))
        if failures:
            raise RuntimeError("Panel cleanup incomplete. Press Stop on the OP-1. " + failures[0])
