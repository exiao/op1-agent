"""Synthetic USB levels and a virtual clock. No native ports or audio streams."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from op1 import capture, device, locator

SEND = {"param_channel": 4, "send": True, "op1r84": True, "confirmed_idle": True}


@pytest.fixture
def rig(monkeypatch):
    target = {
        "index": 7,
        "name": "OP-1",
        "max_input_channels": 6,
        "max_output_channels": 2,
        "default_samplerate": 44100,
        "hostapi": 0,
    }
    sd = SimpleNamespace(
        default=SimpleNamespace(device=[0, 1]),
        query_devices=lambda: [target],
        query_hostapis=lambda _: {"name": "Core Audio"},
    )
    state = SimpleNamespace(
        time=0,
        packets=[],
        target=target,
        sd=sd,
        offset={6: (0.004, 0.003)},
        level=(0, 0),
        overflow=False,
        foreign=None,
        cancel=False,
        spike=None,
    )

    def send(packet):
        state.packets.append(packet)
        status, cc, value = packet
        if value:
            state.level = state.offset.get(status - 175, (0, 0)) if cc == 8 else (0, 0)

    def advance(seconds):
        if hasattr(state, "audio"):
            first = round(state.time * 44100)
            last = round((state.time + seconds) * 44100)
            state.audio[first:last, :2] = state.level
        state.time += seconds

    def listen(inp, seconds):
        device.check_cancel()
        if state.packets and state.foreign:
            yield 0, state.foreign, 0
        advance(seconds)
        if hasattr(state, "audio") and state.spike:
            column, value = state.spike
            state.audio[8000, column] = value
        yield 0, (248,), 0

    def take(driver, source, rate, audio, scan):
        assert driver is sd and source == target and rate == 44100
        state.time = 0
        state.audio = audio
        audio.fill(0)
        scan()
        return state.overflow

    def check():
        if state.cancel and state.packets:
            raise RuntimeError("cancelled")

    state.out = SimpleNamespace(op1r={"version": 84}, send_message=send)
    state.connect = Mock(return_value=nullcontext((object(), state.out)))
    monkeypatch.setattr(device, "connection", state.connect)
    monkeypatch.setattr(device, "listen", listen)
    monkeypatch.setattr(device, "check_cancel", check)
    monkeypatch.setattr(capture, "_driver", lambda: nullcontext(sd))
    monkeypatch.setattr(capture, "_take", take)
    monkeypatch.setattr(locator, "monotonic", lambda: state.time)
    monkeypatch.setattr(locator, "sleep", advance)
    return state


def test_preview_and_gates_never_connect(rig):
    result = locator.locate(param_channel=4)
    assert result["status"] == "preview" and not result["sent"]
    assert 4 not in result["channels"] and result["keys_channel_candidate"] is None
    for bad in [
        {"param_channel": True},
        {"param_channel": 17},
        {"param_channel": 0},
        {"send": 1},
        {"op1r84": False},
        {"confirmed_idle": False},
        {"confirmed_idle": 1},
    ]:
        with pytest.raises(ValueError):
            locator.locate(**(SEND | bad))
    rig.connect.assert_not_called()


def test_only_disjoint_mode_taps_on_non_param_channels(rig):
    result = json.loads(json.dumps(locator.locate(**SEND)))
    assert result["sent"] and result["status"] == "candidate"
    assert result["keys_channel_candidate"] == 6
    assert rig.packets == [
        (175 + ch, cc, value)
        for ch in range(1, 17)
        if ch != 4
        for cc in (8, 7)
        for value in (127, 0)
    ]


@pytest.mark.parametrize("reply", [None, {"version": 83}, {"version": 85}, {"version": "84"}])
def test_live_build_required(rig, reply):
    rig.out.op1r = reply
    with pytest.raises(ValueError, match="84"):
        locator.locate(**SEND)
    assert not rig.packets


def test_default_route_and_wrong_layout_refused(rig):
    rig.sd.default.device[1] = 7
    with pytest.raises(ValueError, match="default"):
        locator.locate(**SEND)
    rig.sd.default.device[1] = 1
    rig.target["max_input_channels"] = 2
    with pytest.raises(ValueError, match="6 inputs"):
        locator.locate(**SEND)
    assert not rig.packets


@pytest.mark.parametrize("failure", ["cancel", "foreign"])
def test_restores_synth_before_aborting(rig, failure):
    if failure == "cancel":
        rig.cancel = True
    else:
        rig.foreign = (176, 12, 64)
    with pytest.raises(RuntimeError, match="cancelled|Unexpected MIDI"):
        locator.locate(**SEND)
    assert rig.packets == [(176, 8, 127), (176, 8, 0), (176, 7, 127), (176, 7, 0)]


@pytest.mark.parametrize(
    "offset",
    [
        {},
        {4: (0.004, 0.004)},
        {1: (0.003, 0)},
        {2: (0, 0.004)},
        {1: (0.004, 0.004), 16: (0.003, 0.003)},
        {1: (0.004, 0.004), 2: (0.001, 0.001)},
    ],
)
def test_inconclusive_without_unique_stereo_step(rig, offset):
    rig.offset = offset
    result = locator.locate(**SEND)
    assert result["status"] == "inconclusive" and result["keys_channel_candidate"] is None


@pytest.mark.parametrize("side", [0, 1])
def test_return_must_be_close_to_original_on_each_side(side):
    audio = np.zeros((2 * 44100, 6), dtype="float32")
    audio[22050:44100, :2] = 0.004
    audio[44100:, side] = 0.001
    assert locator._detect(audio, [(7, 0.5, 1)]) is None
    audio[44100:, side] = 0.00015
    assert locator._detect(audio, [(7, 0.5, 1)]) == 7


@pytest.mark.parametrize("column,value", [(0, 0.03), (1, np.nan), (5, 0.001), (0, 0.001)])
def test_activity_before_scan_sends_nothing(rig, column, value):
    rig.spike = (column, value)
    with pytest.raises(RuntimeError, match="USB"):
        locator.locate(**SEND)
    assert not rig.packets


def test_overflow_invalidates_candidate(rig):
    rig.overflow = True
    with pytest.raises(RuntimeError, match="overflow"):
        locator.locate(**SEND)


def test_failed_release_never_overlaps_another_key(rig):
    send = rig.out.send_message

    def fail_release(packet):
        send(packet)
        if packet[2] == 0:
            raise OSError("release failed")

    rig.out.send_message = fail_release
    with pytest.raises(OSError, match="release failed") as exc:
        locator.locate(**SEND)
    assert exc.value.partial_result["sent"]
    assert rig.packets == [(176, 8, 127), (176, 8, 0)]


def test_low_level_oscillation_cannot_supply_a_stable_plateau():
    audio = np.zeros((2 * 44100, 6), dtype="float32")
    audio[22050:44100, :2] = 0.004
    audio[22050:44100:2, 1] += 0.0005
    with pytest.raises(RuntimeError, match="Unstable"):
        locator._detect(audio, [(7, 0.5, 1)])
