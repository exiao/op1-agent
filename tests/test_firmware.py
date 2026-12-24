"""Safety and protocol tests, without opening a hardware port."""

from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from op1 import coremidi, device, firmware, remote


def test_pre246_never_uses_custom_manufacturer_queries(monkeypatch):
    monkeypatch.setattr(device, "usb", lambda: [{"vid_pid": "2367:0004", "bcd_device": "0242"}])
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("must not send")))
    assert firmware.probe(plugins=True)["queried"] is False


def test_only_exact_ident_and_list_reach_native_port(monkeypatch):
    output = coremidi.TimedOutput(0, 0)
    emit = Mock()
    monkeypatch.setattr(output, "_emit", emit)
    output.query_op1r(firmware.request(513))
    assert list(emit.call_args.args[0]) == [0x30160020, 0x767D0801, 0x30310400, 0]
    output.query_op1r(firmware.request(513, 128))
    assert list(emit.call_args.args[0]) == [0x30160020, 0x767D0A01, 0x30340401, 0]
    for bad in [
        "f0 00 20 76 7d 05 01 04 f7",
        "f0 00 20 76 7d 09 01 04 01 00 00 f7",
        "f0 00 20 76 7d 0a 01 04 00 00 02 f7",
    ]:
        with pytest.raises(ValueError):
            output.query_op1r(bytes.fromhex(bad))
    assert emit.call_count == 2


def test_read_only_reply_is_bound_to_request_and_decodes_groups():
    query = firmware.request(513)
    data = bytes.fromhex("f0 00 20 76 7d 48 01 04 00 00 6f 70 31 72 20 38 00 34 f7")
    assert firmware.reply(data, query) == (0, b"op1r 84")
    assert firmware.reply(data, firmware.request(512)) is None
    assert firmware.reply(data, firmware.request(513, 1)) is None
    assert firmware.reply((248,), query) is None
    with pytest.raises(ValueError):
        firmware.reply(query[:5] + bytes([0x48, 1, 4, 0x7F, 0, 0xF7]), query)


def test_remote_does_not_trust_an_attestation_or_usb_revision(monkeypatch):
    out = Mock()

    @contextmanager
    def connection():
        yield object(), out

    monkeypatch.setattr(device, "connection", connection)
    monkeypatch.setattr(device, "usb", lambda: [{"vid_pid": "2367:0004", "bcd_device": "0246"}])
    monkeypatch.setattr(firmware, "identify", lambda *_: {"version": 83})
    with pytest.raises(ValueError, match="blocked"):
        remote.remote("tape", send=True, op1r84=True)
    out.send_message.assert_not_called()
    monkeypatch.setattr(firmware, "identify", lambda *_: {"version": 84, "label": "op1r 84"})
    monkeypatch.setattr(device, "wait_until", lambda _: None)
    result = remote.remote("disk", send=True, op1r84=True)
    assert result["firmware"] == "op1r 84"
    assert [call.args[0] for call in out.send_message.call_args_list] == [
        (176, 43, 127),
        (176, 49, 127),
        (176, 49, 0),
        (176, 43, 0),
        (176, 13, 127),
        (176, 13, 0),
    ]


def test_transient_usb_disconnect_is_an_empty_list(monkeypatch):
    from op1 import disk

    monkeypatch.setattr(device.subprocess, "check_output", lambda *_args, **_kwargs: b"")
    assert device.usb() == [] and disk.mounted() == []


def test_live_proof_matters_when_bcd_revision_stays_at_0242(monkeypatch):
    descriptor = {"bcd_device": "0242", "vid_pid": "2367:0004", "audio_streaming": True}
    monkeypatch.setattr(device, "usb", lambda: [descriptor])
    out = Mock()
    out.op1r = {"label": "op1r 84", "version": 84}

    @contextmanager
    def connected():
        yield object(), out

    monkeypatch.setattr(device, "connection", connected)
    assert firmware.probe()["op1r"]["version"] == 84
    out.op1r = None
    with pytest.raises(RuntimeError):
        firmware.probe()


def test_clock_with_reconnect_backlog_retains_normal_tempo():
    times = [0.4 + i * 0.000001 for i in range(600)] + [0.45 + 2.5 / 76 * i for i in range(76)]
    assert device.clock_stats(times)["bpm"] == 76
