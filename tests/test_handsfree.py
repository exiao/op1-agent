"""Controller-level tests. No ports, commands to actual devices or firmware updates."""

from collections import deque
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from op1 import cli, device, handsfree

LIVE = {
    "channel": 2,
    "param_channel": 16,
    "unmuted_track": 4,
    "op1r84": True,
    "confirmed_idle": True,
    "send": True,
}


class Instrument:
    """A mixer that normalizes incoming mutes, responds to Stop and emits a clock."""

    def __init__(self):
        self.op1r = {"version": 84}
        self.seconds = 0
        self.rate = 76
        self.next_clock = 0
        self.events = deque()
        self.sent = []
        self.mute_reply = True
        self.stop_reply = True
        self.tempo_response = True
        self.page = "tape"
        self.positive = 0
        self.cancel = False
        self.burst_end = 119

    def advance(self, t):
        self.seconds += t

    def get_message(self):
        if self.events:
            return self.events.popleft(), 0
        if self.seconds >= self.next_clock:
            self.next_clock = self.seconds + 2.5 / self.rate
            return [248], 0
        return None

    def send_message(self, packet):
        status, cc, val = packet
        self.sent.append(tuple(packet))
        if status == 191 and cc == 113 and self.mute_reply:
            self.events.append([191, 113, 127 if val >= 64 else 0])
        if status == 177 and cc == 40 and val == 127 and self.stop_reply:
            self.events.append([252])
        if status == 177 and cc == 6 and val == 127:
            self.page = "tempo"
        if self.page == "tempo" and status == 177 and cc == 102 and self.tempo_response:
            self.rate += val if val < 64 else val - 128
        if status == 177 and cc == 105 and val == 1:
            self.positive += 1
            if self.positive == 2:
                for k in range(102, self.burst_end):
                    self.events.append([191, k, 0 if 110 <= k <= 113 else 69])


@pytest.fixture
def fake(monkeypatch):
    obj = Instrument()
    monkeypatch.setattr(device, "connection", lambda: nullcontext((obj, obj)))
    monkeypatch.setattr(handsfree.time, "monotonic", lambda: obj.seconds)
    monkeypatch.setattr(handsfree.time, "sleep", obj.advance)
    return obj


def test_cli_defaults_cannot_touch_device(monkeypatch):
    blocked = Mock(side_effect=AssertionError("Not live"))
    monkeypatch.setattr(device, "connection", blocked)
    for action in handsfree.ACTIONS:
        argv = ["handsfree", action, "--param-channel", "16"]
        if action != "locate":
            argv += ["--channel", "2", "--unmuted-track", "4"]
        if action == "usb-out":
            argv += ["--mode", "post"]
        assert not cli.run(cli._parser().parse_args(argv))["sent"]
    for changes in (
        {"channel": 16},
        {"unmuted_track": None},
        {"op1r84": False},
        {"send": 1},
        {"confirmed_idle": False},
        {"mode": "pre"},
    ):
        with pytest.raises(ValueError):
            handsfree.check("link", **(LIVE | changes))
    blocked.assert_not_called()


def test_no_stop_if_the_param_reply_is_absent(fake):
    fake.mute_reply = False
    with pytest.raises(RuntimeError):
        handsfree.check("usb-out", mode="master", **LIVE)
    assert fake.sent == [(191, 113, 1)]


def test_no_encoder_without_a_separate_stop_reply(fake):
    fake.stop_reply = False
    with pytest.raises(RuntimeError) as exc:
        handsfree.check("tempo-test", **LIVE)
    assert exc.value.partial_result["param_confirmed"]
    assert not exc.value.partial_result["keys_confirmed"]
    assert all(cc != 102 for _, cc, _ in fake.sent)


def test_other_status_aborts_before_any_write(fake):
    fake.events.append([250])
    with pytest.raises(RuntimeError):
        handsfree.check("snapshot", **LIVE)
    assert fake.sent == []


def test_version_checked_before_unmute(fake):
    fake.op1r = {"version": 85}
    with pytest.raises(ValueError):
        handsfree.check("link", **LIVE)
    assert fake.sent == []


@pytest.mark.parametrize("mode,extra", [("master", 0), ("pre", 1), ("post", 2)])
def test_route_bounded_and_unverified_without_audio(fake, mode, extra):
    result = handsfree.check("usb-out", mode=mode, **LIVE)
    assert result["sent"] and not result["verified"] and result["keys_confirmed"]
    assert [v for s, c, v in fake.sent if s == 177 and c == 102] == [126] * 3 + [2] * extra
    assert all(
        s == 177 and c in {5, 9, 12, 40, 43, 102} or (s, c, v) == (191, 113, 1)
        for s, c, v in fake.sent
    )


def test_snapshot_distinguishes_incomplete_mixer_and_releases_shift(fake):
    fake.burst_end = 115
    with pytest.raises(RuntimeError, match="complete mixer"):
        handsfree.check("snapshot", **LIVE)
    assert fake.sent[-1] == (177, 43, 0)
    fake.positive = 0
    fake.burst_end = 119
    result = handsfree.check("snapshot", **LIVE)
    assert result["verified"] and result["readback"]["readback"]["distinct_parameters"] == 17


def test_actual_tempo_roundtrip_with_simulated_clock(fake):
    # Use one event per 32/33 ms without accumulating OS polling error.
    def pulse():
        if fake.events:
            return fake.events.popleft(), 0
        fake.seconds += 2.5 / fake.rate
        return [248], 0

    fake.get_message = pulse
    result = handsfree.check("tempo-test", **LIVE)
    assert result["clock_bpm"] == [76, 78, 76] and result["restored"]


def test_detects_one_lost_tick_in_a_short_window():
    times = [i * 2.5 / 76 for i in range(90)]
    assert handsfree._steady(times)["consistent"]
    # A late event immediately followed by a catch-up pulse need not imply a rate change.
    bunched = times.copy()
    bunched[44] = bunched[45] - 0.0001
    assert handsfree._steady(bunched)["consistent"]
    del times[44]
    assert not handsfree._steady(times).get("consistent")


def test_unexpected_tempo_motion_never_causes_blind_reverse(fake, monkeypatch):
    readings = iter([76, 76])
    monkeypatch.setattr(handsfree, "_clock", lambda *a, **k: next(readings))
    with pytest.raises(RuntimeError) as exc:
        handsfree.check("tempo-test", **LIVE)
    assert [v for s, c, v in fake.sent if c == 102] == [2]
    assert "recovery" in exc.value.partial_result


def test_mute_restore_even_if_cancelled(fake, monkeypatch):
    def cancel():
        if fake.sent and fake.sent[-1] == (191, 113, 64):
            raise RuntimeError("cancelled")

    monkeypatch.setattr(device, "check_cancel", cancel)
    with pytest.raises(RuntimeError, match="cancelled") as exc:
        handsfree.check("mute-test", **LIVE)
    assert fake.sent[-1] == (191, 113, 1)
    assert exc.value.partial_result["restored"] and not exc.value.partial_result["verified"]


def test_mute_test_requires_both_corrections(fake):
    result = handsfree.check("mute-test", **LIVE)
    assert result["verified"] and result["restored"]
    assert result["replies"][-2:] == [(191, 113, 127), (191, 113, 0)]
