"""Safety tests with a simulated peer. No MIDI or audio ports are available."""

import contextlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from op1 import cli, device, feedback

SETUP = {"channel": 1, "param_channel": 16, "op1r84": True, "confirmed_com": True, "send": True}
PRESS, TURN, RELEASE = (176, 43, 127), (176, 105, 4), (176, 43, 0)
BANK = [(191, i, 64 if i < 110 else 127) for i in range(106, 114)]


@pytest.fixture(autouse=True)
def closed(monkeypatch):
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("No real ports")))
    monkeypatch.setattr(device, "usb", Mock(side_effect=AssertionError("No hardware discovery")))


@pytest.fixture
def peer(monkeypatch):
    p = SimpleNamespace(
        op1r={"version": 84}, clock=0.0, packets=[], stages=[[], [], BANK[:3], BANK[3:]]
    )

    def send(msg):
        p.packets.append(msg)

    def listen(inp, seconds):
        assert inp is p
        deadline = p.clock + seconds
        for event in p.stages.pop(0):
            if isinstance(event, BaseException):
                raise event
            if type(event) is float:
                p.clock += event
                if p.clock >= deadline:
                    return
                continue
            p.clock += 0.001
            yield p.clock, event, 0
        p.clock += seconds

    p.send_message = send
    monkeypatch.setattr(device, "connection", lambda: contextlib.nullcontext((p, p)))
    monkeypatch.setattr(device, "listen", listen)
    monkeypatch.setattr(feedback, "time", SimpleNamespace(monotonic=lambda: p.clock))
    return p


def test_no_bootstrap_on_guessed_routes_or_missing_confirmation():
    for override in [
        {"param_channel": None},
        {"param_channel": 1},
        {"param_off": True},
        {"param_channel": False},
        {"op1r84": False},
        {"channel": 0},
        {"channel": 17},
        {"confirmed_com": False},
        {"confirmed_com": "yes"},
        {"send": 1},
    ]:
        with pytest.raises(ValueError):
            feedback.enable(**(SETUP | override))
    assert not feedback.enable(channel=3, param_off=True)["sent"]
    assert not feedback.enable(channel=2, param_channel=14)["sent"]


@pytest.mark.parametrize(
    "extra",
    [
        [],
        ["--param-off", "--param-channel", "16"],
        ["--param-off", "--sen"],
        ["--param-off", "--confirmed-c"],
    ],
)
def test_cli_disallows_ambiguous_flags(extra):
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["feedback-enable", "--channel", "1", *extra])


def test_one_way_setup_does_not_authorize_writes(peer):
    result = feedback.enable(**SETUP)
    assert peer.packets == [PRESS, TURN, RELEASE]
    assert result["feedback_verified"] and result["parameter_burst"]
    assert result["observed"]["counts"] == {"parameter": 8}
    assert "channel_evidence" not in result and not result["physical_help"]
    assert "recovery" not in result and not result["changes_channel"]


@pytest.mark.parametrize(
    "window,items,packets",
    [
        (0, [(250,)], []),
        (0, BANK, []),
        (0, [(144, 60, 1)], []),
        (1, [(251,)], [PRESS, RELEASE]),
        (1, [KeyboardInterrupt()], [PRESS, RELEASE]),
        (2, [KeyboardInterrupt()], [PRESS, TURN, RELEASE]),
        (2, [(176, 106, 0)], [PRESS, TURN, RELEASE]),
        (3, [(176, 43, 0)], [PRESS, TURN, RELEASE]),
        (3, [RuntimeError("canceled")], [PRESS, TURN, RELEASE]),
    ],
)
def test_stop_or_release_without_retry(peer, window, items, packets):
    peer.stages[window] = items
    with pytest.raises((RuntimeError, KeyboardInterrupt)) as caught:
        feedback.enable(**SETUP)
    result = device.failure(caught.value)["partial"]
    assert not result["feedback_verified"] and peer.packets == packets
    if packets:
        assert result["shift_release_sent"] and result["recovery"]


@pytest.mark.parametrize(
    "packets", [[], [(248,)], BANK[:-1], BANK[:2] + [0.75] + BANK[2:], BANK[:-1] + [(191, 113, 12)]]
)
def test_no_guessed_success_from_missing_or_spread_values(peer, packets):
    peer.stages[2:] = [[], packets]
    with pytest.raises(RuntimeError, match="No complete") as error:
        feedback.enable(**SETUP)
    assert not error.value.partial_result["feedback_verified"]
    assert peer.packets == [PRESS, TURN, RELEASE]


@pytest.mark.parametrize("delay", [0.01, 49.0])
def test_keys_only_requires_independent_help_tap(peer, delay):
    peer.stages[2:] = [[], [delay, (176, 5, 127), (176, 5, 0)]]
    result = feedback.enable(**(SETUP | {"param_channel": None, "param_off": True}))
    assert peer.packets == [PRESS, TURN, RELEASE]
    assert result["feedback_verified"] and result["physical_help"] and not result["parameter_burst"]


def test_keys_only_needs_real_help_release(peer):
    peer.stages[2:] = [[], [(176, 5, 127), (177, 5, 0)]]
    with pytest.raises(RuntimeError, match="No fresh") as err:
        feedback.enable(**(SETUP | {"param_channel": None, "param_off": True}))
    partial = err.value.partial_result
    assert (
        partial["turn_sent"] and partial["shift_release_sent"] and not partial["feedback_verified"]
    )


def test_release_failure_is_not_verification(peer):
    send = peer.send_message

    def fail(msg):
        if msg == RELEASE:
            raise OSError("connection lost")
        send(msg)

    peer.send_message = fail
    with pytest.raises(OSError, match="connection lost") as err:
        feedback.enable(**SETUP)
    assert peer.packets == [PRESS, TURN]
    assert (
        not err.value.partial_result["shift_release_sent"]
        and "Shift" in err.value.partial_result["recovery"]
    )


def test_stock_firmware_never_receives_keys(peer):
    peer.op1r = None
    with pytest.raises(ValueError, match="op1r 84"):
        feedback.enable(**SETUP)
    assert not peer.packets
