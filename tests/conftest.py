"""Keep tests offline even if a preflight check regresses."""

import sys
from types import SimpleNamespace

import pytest

from op1 import device, disk, screen


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path_factory):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected hardware access")

    monkeypatch.setattr(device, "_LOCK", tmp_path_factory.getbasetemp() / "performance.lock")
    monkeypatch.setattr(device.rtmidi, "MidiIn", forbidden)
    monkeypatch.setattr(device.rtmidi, "MidiOut", forbidden)
    monkeypatch.setattr(device, "subprocess", SimpleNamespace(check_output=forbidden))
    monkeypatch.setattr(disk, "subprocess", SimpleNamespace(run=forbidden))
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    compile_helper = screen._compile

    def screen_only(helper, folder):
        if helper != "screen":
            pytest.fail("Unexpected camera helper")
        return compile_helper(helper, folder)

    monkeypatch.setattr(screen, "_compile", screen_only)
