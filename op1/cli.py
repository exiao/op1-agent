"""Command line entry point. Successful commands produce JSON on stdout."""

import argparse
import json
import signal
import sys
from pathlib import Path

import rtmidi

from . import (
    automation,
    capture,
    clockmatch,
    device,
    disk,
    factory,
    feedback,
    fm,
    handsfree,
    input_check,
    listen,
    mseq,
    patch,
    patterns,
    perform,
    plugins,
    reel,
    remote,
    render,
    sampling,
    screen,
    tape,
    tapemap,
    tapeview,
    usb_audio,
    voicing,
)
from .files import read_json, write_json
from .score import Score, compile_score, export_midi, number


def _parser():
    parser = argparse.ArgumentParser(
        prog="op1",
        allow_abbrev=False,
        description=(
            "Original OP-1. MIDI performance commands preview unless --send is given. "
            "The OP-1 plays one panel-selected sound per pass."
        ),
    )
    subs = parser.add_subparsers(dest="cmd", required=True)

    def command(name, help_text, *, midi=False):
        p = subs.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        if midi:
            p.add_argument("--channel", type=int, default=1, help="MIDI channel, 1–16")
            p.add_argument(
                "--send", action="store_true", help="Perform on the OP-1. Default is preview only."
            )
        return p

    def kind(p):
        p.add_argument("--kind", choices=("synth", "drum"), required=True)

    def bpm(p):
        p.add_argument("--bpm", type=float)

    def audio(p):
        p.add_argument("--device", help="Exact external line-in name or original OP-1 input")

    def score(p):
        p.add_argument("score", help="Score JSON file, or - for standard input")

    def out(p):
        p.add_argument("output", type=Path, help="New local destination")

    p = command("status", "Check USB, MIDI identity, incoming tempo and OP-1 audio availability")
    p.add_argument("--seconds", type=float, default=2.5)
    p = command("clock-check", "Follow incoming OP-1 clock only. No MIDI output or tape motion.")
    p.add_argument("--bars", type=int, default=2, help="Count 1–16 bars of four beats")
    p = command(
        "handsfree",
        "Bounded op1r 84 panel tests. Preview by default. Except locate, sends a real "
        "unmute and Stop to verify routing. Never sends Play, Record or a preset edit.",
    )
    p.add_argument("action", choices=handsfree.ACTIONS)
    p.add_argument("--param-channel", required=True, type=int, help="Current separate PARAM CH")
    p.add_argument("--channel", type=int, help="Effective KEYS CH. Omit for locate.")
    p.add_argument(
        "--unmuted-track",
        type=int,
        choices=range(1, 5),
        help="Known unmuted mixer track. A wrong number may change your mix.",
    )
    p.add_argument("--mode", choices=handsfree.ROUTES, help="Persistent USB OUT choice for usb-out")
    p.add_argument(
        "--confirmed-idle",
        action="store_true",
        help="Normal mode, all recorders stopped and unarmed, sequencers off, "
        "Beat Match, no pending edits or other control, level safe",
    )
    p.add_argument("--op1r84", action="store_true", help="Confirm op1r 84 and configured feedback")
    p.add_argument("--send", action="store_true", help="Run the requested hardware check")
    p = command(
        "listen", "Measure incoming MIDI, optionally recording a keyboard or sequencer performance"
    )
    p.add_argument("--seconds", type=float, default=5)
    p.add_argument("--out", type=Path, help="Save channel messages as a new .mid")
    bpm(p)
    p.add_argument(
        "--include-cc",
        action="store_true",
        help="Keep extra CCs, including potentially destructive panel commands. Never replay blindly.",
    )
    for cmd, label in (
        ("note", "Play the selected synth"),
        ("pad", "Hit drum pad 1–24"),
        ("trigger", "Try a held note with a panel-enabled sequencer (experimental)"),
    ):
        p = command(cmd, label, midi=True)
        p.add_argument("key", help="1–24" if cmd == "pad" else "Note name or MIDI number (C4 = 60)")
        p.add_argument("--velocity", type=int, default=54)
        p.add_argument("--seconds", type=float, default=1.5 if cmd == "trigger" else 0.2)
    p = command(
        "tempo", "Send 24 MIDI clocks per quarter for a bounded interval. Use SYNC mode.", midi=True
    )
    p.add_argument("bpm", type=float)
    p.add_argument("--bars", type=int, default=4)
    p.add_argument(
        "--transport",
        action="store_true",
        help="Include tape Start and Stop. Check record arm first.",
    )
    p = command("control", "Tape transport, seek in sixteenths, or MIDI LFO CC", midi=True)
    p.add_argument(
        "action", choices=["start", "stop", "continue", "seek", "cc1", "cc2", "cc3", "cc4"]
    )
    p.add_argument("value", nargs="?", type=int)
    p.add_argument(
        "--allow-transport", action="store_true", help="Allow deliberate tape start or seek"
    )
    p = command("firmware", "Check the active op1r version without writing anything")
    p.add_argument(
        "--plugins", action="store_true", help="Read installed plug-in names and sizes too"
    )
    p = command("plugins", "Search op1r 84 by sound, name or control. Read only.")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--kind", choices=plugins.KINDS)
    p.add_argument(
        "--live", action="store_true", help="Compare listed names and sizes with this OP-1"
    )
    p = command("sounds", "List factory slot defaults and local preview sounds")
    p.add_argument("--all", action="store_true", help="Include hardware-only presets")
    p = command("sequence", "Recover an editable factory sequencer pattern on the host")
    p.add_argument("engine", choices=("pattern", "finger", "endless"))
    kind(p)
    p.add_argument("--bpm", type=float, default=76)
    p.add_argument("--bars", type=int, default=4)
    p.add_argument("--key", type=int, default=1, help="Finger pattern 1–14")
    p.add_argument("--sound")
    p.add_argument("--out", type=Path)
    p = command("from-midi", "Convert a MIDI file's note track to editable score JSON")
    p.add_argument("source", type=Path)
    kind(p)
    bpm(p)
    p.add_argument("--index", type=int, default=1, help="1-based index among tracks with notes")
    p.add_argument("--sound")
    p.add_argument("--out", type=Path)
    p = command("plan", "Validate a score and list the hardware passes")
    score(p)
    p = command("play", "Play one part of a score on the current panel sound", midi=True)
    score(p)
    p.add_argument("--track", help="Part name, required for a multi-part score")
    p.add_argument(
        "--sync",
        choices=("local", "send", "follow"),
        default="local",
        help="Local timing, send USB clock, or follow OP-1 clock",
    )
    p.add_argument(
        "--transport",
        action="store_true",
        help="Also start/stop tape in send mode. Check record arm.",
    )
    p.add_argument(
        "--wait-start",
        action="store_true",
        help="In follow mode wait for panel transport, up to 30 s",
    )
    p.add_argument("--take", type=Path, help="Record an audio take to a new .wav while playing")
    audio(p)
    p = command(
        "bounce",
        "Record op1r 84 slots over USB. Before --send, stop and disarm tape and disable the sequencer.",
        midi=True,
    )
    score(p)
    out(p)
    p.add_argument("--op1r84", action="store_true", help="Confirm the installed panel profile")
    p.add_argument(
        "--align-ms", type=float, default=83, help="Trim this much preroll from each take"
    )
    p.add_argument("--tail", type=float, default=1.0, help="Release after the last bar in seconds")
    p = command("export", "Write a multitrack Standard MIDI File")
    score(p)
    out(p)
    p = command("render", "Render OP-1 sample stems, stereo mix, score and MIDI into a new folder")
    score(p)
    out(p)
    p.add_argument(
        "--full-tape", action="store_true", help="Pad each mono AIFF stem to six minutes"
    )
    p = command("backup", "Read and verify the OP-1 disk into a new local directory")
    out(p)
    p.add_argument(
        "--source", type=Path, help="Disk root or local OP-1 backup. Auto-detect by default."
    )
    p = command("edit", "Cut, copy, paste, loop or mix local takes via edit JSON")
    p.add_argument("spec", help="Edit JSON file, or - for standard input")
    out(p)
    p = command("record", "Record a monitored OP-1 audio input into a new local WAV")
    out(p)
    p.add_argument("--seconds", required=True, type=float)
    audio(p)
    p = command(
        "radio", "Make a sample patch from a local tape excerpt or pre-tuned, monitored FM input"
    )
    out(p)
    kind(p)
    p.add_argument("--slices", type=int, default=1)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", type=Path, help="Local tape or recording")
    source.add_argument(
        "--live", action="store_true", help="Capture monitored audio. Tune FM on the OP-1 first."
    )
    audio(p)
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--seconds", type=float, required=True)
    p = command("patch", "Convert a local recording to OP-1 AIFF with sampler metadata")
    p.add_argument("source", type=Path)
    out(p)
    kind(p)
    p.add_argument("--slices", type=int, default=1)
    p = command("preset", "Prepare a local hardware preset from the stock bank")
    p.add_argument("name", help="Factory name from op1 sounds --all")
    out(p)
    kind(p)
    p.add_argument("--fx", help="Choose an effect with factory settings or off")
    p.add_argument("--lfo", help="Choose an LFO with factory settings or off")
    p.add_argument("--octave", type=int, help="Synth octave, -4 to 4")
    p = command("inspect", "Read original OP-1 patch metadata and slice ranges")
    p.add_argument("source", type=Path)
    p = command("remote", "Optional op1r 84 panel controls. Unsupported on stock OP-1.", midi=True)
    p.add_argument(
        "action",
        choices=sorted(
            set(remote.KEYS)
            | set(remote.TAPE)
            | set(remote.ENCODERS)
            | set(remote.PARAMS)
            | set(remote.PAGES)
            | {"track", "record", "copy", "com_op1", "disk"}
        ),
    )
    p.add_argument(
        "value",
        type=int,
        nargs="?",
        help="Slot, track, encoder movement, parameter value, or record seconds",
    )
    p.add_argument("--index", type=int)
    p.add_argument("--allow-transport", action="store_true")
    p.add_argument(
        "--confirmed-channel",
        action="store_true",
        help="Confirm PARAM CH and KEYS then re-enable FEEDBACK during the 30s wait",
    )
    p.add_argument("--param-channel", type=int)
    p.add_argument("--op1r84", action="store_true", help="Attest op1r 84 is already installed")
    p.add_argument(
        "--allow-tape-edit", action="store_true", help="Explicitly allow a physical tape edit"
    )
    p.add_argument(
        "--allow-panel-edit",
        action="store_true",
        help="Authorize encoders, input controls or the MIDI SEQ view after checking the page and recorders",
    )
    p.add_argument(
        "--allow-sound-edit",
        action="store_true",
        help="Allow changes to sound settings, which can persist",
    )
    p.add_argument(
        "--allow-mix-edit", action="store_true", help="Allow mixer or tape input level changes"
    )
    p = command(
        "feedback-enable",
        "Preview one Shift + orange turn on an already open COM OP-1 page. No channel changes. Only op1r 84.",
    )
    p.add_argument(
        "--channel",
        type=int,
        required=True,
        help="Current KEYS channel, 1–16 (resolve OP on the panel)",
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--param-channel", type=int, help="Existing PARAM channel, distinct from KEYS"
    )
    mode.add_argument(
        "--param-off",
        action="store_true",
        help="PARAM is OFF on the display. Verification needs a physical Help tap.",
    )
    p.add_argument("--op1r84", action="store_true")
    p.add_argument(
        "--confirmed-com",
        action="store_true",
        help="Operator checked COM > OP-1 with FEEDBACK off, specified routing, controls released, transports stopped, all recorders unarmed, no other MIDI client.",
    )
    p.add_argument(
        "--send",
        action="store_true",
        help="Allow the persistent FEEDBACK change. Never run blindly.",
    )
    p = command(
        "observe",
        "Read op1r 84 key, parameter and transport events without playing or changing settings",
    )
    p.add_argument("--seconds", type=float, default=5)
    p.add_argument("--channel", type=int, default=1, help="KEYS channel")
    p.add_argument(
        "--param-channel",
        type=int,
        default=16,
        help="Set PARAM CH and FEEDBACK first. Channel hints do not change decoding.",
    )
    p.add_argument(
        "--until-paired", action="store_true", help="Finish when a fresh channel pair is witnessed"
    )
    io = p.add_mutually_exclusive_group()
    io.add_argument(
        "--out", type=Path, help="Write incoming musical and feedback events as JSON lines"
    )
    io.add_argument("--source", type=Path, help="Decode a previously captured log offline")
    p = command("pattern", "Expand Euclid or Dots lanes to a playable score on the Mac")
    p.add_argument("spec")
    p.add_argument("--out", type=Path)
    p = command("mseq-build", "Prepare a local four-track op1r MSEQ file from a score. No upload.")
    score(p)
    out(p)
    p = command("mseq-read", "Inspect a copied MSEQ song. BPM is for display or MIDI only.")
    p.add_argument("source", type=Path)
    p.add_argument("--bpm", type=float, default=120)
    p.add_argument("--midi", type=Path)
    p = command("screen", "Run macOS Vision OCR on a supplied screen photo. No camera or USB.")
    p.add_argument("source", type=Path)
    p.add_argument("--crop", help="x,y,width,height in upright pixels")
    p = command(
        "tape-map",
        "Locate clips and gaps in a local original OP-1 backup from tape.db or embedded regn markers",
    )
    p.add_argument("source", type=Path)
    p = command("tape-view", "Draw peaks and saved clips from a local tape copy in a new SVG")
    p.add_argument("source", type=Path)
    out(p)
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--seconds", type=float)
    p = command(
        "tape-clips", "Extract lossless WAV clips by id from a local backup. Defaults to all clips."
    )
    p.add_argument("source", type=Path)
    out(p)
    p.add_argument("--clip", type=int)
    p = command("multitrack", "Capture USB main and 4 tape feeds together. Does not start tape.")
    out(p)
    p.add_argument("--seconds", required=True, type=float)
    p.add_argument("--source", type=Path, help="Instead split a six-channel WAV offline")
    p = command("fm-find", "Rank nonoverlapping passages in a local radio recording or take")
    p.add_argument("source", type=Path)
    p.add_argument("--seconds", type=float, default=3)
    p.add_argument("--count", type=int, default=5)
    p = command(
        "fm-scan",
        "Preview or sweep relative FM stops after confirming monitoring on the FM input page.",
        midi=True,
    )
    out(p)
    p.add_argument("--seconds", type=float, default=2)
    p.add_argument("--steps", type=int, default=5)
    p.add_argument("--detents", type=int, default=1)
    p.add_argument("--op1r84", action="store_true")
    p.add_argument("--confirmed-fm", action="store_true")
    p = command("voice", "Describe editable local patch fields and raw ranges")
    p.add_argument("source", type=Path)
    p = command("vary", "Apply JSON edits to a new local patch file. Never writes to the hardware.")
    p.add_argument("source", type=Path)
    p.add_argument("edits", help="JSON object in a file, or - for stdin")
    out(p)
    p = command(
        "automate",
        "Run bounded op1r 84 parameter lanes. May change saved sounds or mix. No transport or slot changes.",
        midi=True,
    )
    p.add_argument("spec")
    p.add_argument("--param-channel", type=int, default=16)
    p.add_argument(
        "--confirmed-channel",
        action="store_true",
        help="Confirm separate channel is set to the requested PARAM CH",
    )
    p.add_argument("--op1r84", action="store_true")
    p.add_argument("--allow-sound-edit", action="store_true")
    p.add_argument("--allow-mix-edit", action="store_true")
    p.add_argument("--take", type=Path, help="Optional capture to new local WAV")
    p = command(
        "slots", "Read saved slot names and active effects from a local backup, not the live panel"
    )
    p.add_argument("source", type=Path)
    p = command(
        "camera",
        "List camera names or preview by exact name. --capture explicitly requests one photo for local screen OCR.",
    )
    p.add_argument("--name")
    p.add_argument("--capture", action="store_true")
    p.add_argument("--crop", help="x,y,width,height from top left")
    p.add_argument("--out", type=Path, help="Optional new cropped JPEG")
    p = command(
        "input-report",
        "Compare three saved input-check JSON results offline. No device access.",
    )
    p.add_argument("initial", type=Path)
    p.add_argument("usb", type=Path)
    p.add_argument("restored", type=Path)
    p.add_argument(
        "--observed-fm",
        action="store_true",
        help="The initial source was independently seen on the OP-1 as FM",
    )
    p = command(
        "input-check",
        "Compare the monitor before, during and after a paired Input toggle on Tape. May briefly monitor the mic or radio. Uses a local excerpt at -42 dB. Preview by default.",
    )
    p.add_argument("source", type=Path)
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--seconds", type=float, default=1.1)
    p.add_argument("--channel", required=True, type=int, help="Current KEYS channel")
    p.add_argument(
        "--param-channel", required=True, type=int, help="Current separate PARAM channel"
    )
    p.add_argument("--unmuted-track", required=True, type=int, choices=range(1, 5))
    p.add_argument(
        "--confirmed-idle",
        action="store_true",
        help="Safe level, recorders unarmed, no sequencer, pending edits, other routing or held keys",
    )
    p.add_argument(
        "--allow-monitor",
        action="store_true",
        help="Authorize brief monitoring of the existing input, which could include a live microphone",
    )
    p.add_argument("--op1r84", action="store_true")
    p.add_argument("--send", action="store_true")
    p = command(
        "usb-play",
        "Preview a file for the OP-1 USB stereo output. Device must monitor USB with no feedback loop.",
    )
    p.add_argument("source", type=Path)
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--seconds", type=float)
    p.add_argument("--level-db", type=float, default=-24)
    p.add_argument(
        "--check-return",
        action="store_true",
        help="Compare a 0.5 to 2 second excerpt at -30 dB or quieter with USB master L/R, in memory only",
    )
    p.add_argument(
        "--confirmed-usb",
        action="store_true",
        help="Confirm the USB route, safe volume, idle recorders, no feedback path and permission for the selected check, including in-memory monitoring for --check-return",
    )
    p.add_argument("--op1r84", action="store_true")
    p.add_argument("--send", action="store_true")
    p = command(
        "tempo-match",
        "Move the blue encoder on the confirmed TEMPO page in Beat Match. Observe the clock after every step.",
        midi=True,
    )
    p.add_argument("bpm", type=int)
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--confirmed-tempo", action="store_true")
    p.add_argument("--op1r84", action="store_true")
    p = command("harvest", "Build a local sampler kit from ranked nonoverlapping cuts. 12 s total.")
    p.add_argument("source", type=Path)
    out(p)
    timing = p.add_mutually_exclusive_group()
    timing.add_argument("--seconds", type=float, help="Cell size, default 0.5")
    timing.add_argument(
        "--bpm", type=float, help="Choose whole quarter-note cells from a beat-aligned source"
    )
    p.add_argument("--count", type=int, default=12)
    p = command(
        "mseq-feed",
        "Supervised note transfer to an armed MIDI SEQ track. The first note can START TAPE. Press physical STOP after.",
        midi=True,
    )
    p.set_defaults(channel=2)
    score(p)
    p.add_argument("--track")
    p.add_argument("--op1r84", action="store_true")
    p.add_argument("--confirmed-sequencer", action="store_true")
    p.add_argument("--allow-transport", action="store_true")
    p = command(
        "tape-pack",
        "Stage four local six-minute mono AIFCs with embedded clips from a JSON specification. No device writes.",
    )
    p.add_argument("spec")
    out(p)
    p.add_argument(
        "--base", type=Path, help="Local original backup to copy and extend without modifying"
    )
    p.add_argument(
        "--at", type=float, help="Insertion time in seconds in a verified silent, clip-free area"
    )
    command("cancel", "Cancel a running agent MIDI performance and release its notes")
    command("mcp", "Run the local stdio MCP server")
    return parser


def _spec(path):
    return json.load(sys.stdin) if path == "-" else read_json(Path(path))


def _score_file(spec, out):
    if not out:
        return spec
    write_json(out, spec)
    return {"score": str(out), **compile_score(spec).plan()}


def run(a):
    cmd = a.cmd
    if cmd == "cancel":
        return device.cancel()
    if cmd == "status":
        return device.status(a.seconds)
    if cmd == "clock-check":
        return perform.clock_check(a.bars)
    if cmd == "handsfree":
        return handsfree.check(
            a.action,
            param_channel=a.param_channel,
            channel=a.channel,
            unmuted_track=a.unmuted_track,
            mode=a.mode,
            send=a.send,
            op1r84=a.op1r84,
            confirmed_idle=a.confirmed_idle,
        )
    if cmd == "slots":
        return voicing.slots(a.source)
    if cmd == "harvest":
        return fm.harvest(a.source, a.output, seconds=a.seconds, count=a.count, bpm=a.bpm)
    if cmd == "mseq-feed":
        return mseq.feed(
            _spec(a.score),
            track=a.track,
            channel=a.channel,
            op1r84=a.op1r84,
            confirmed_sequencer=a.confirmed_sequencer,
            allow_transport=a.allow_transport,
            send=a.send,
        )
    if cmd == "camera":
        return screen.camera(a.name, crop=a.crop, capture=a.capture, output=a.out)
    if cmd == "input-report":
        from .input_report import compare

        return compare(a.initial, a.usb, a.restored, observed_fm=a.observed_fm)
    if cmd == "input-check":
        return input_check.check(
            a.source,
            channel=a.channel,
            param_channel=a.param_channel,
            unmuted_track=a.unmuted_track,
            start=a.start,
            seconds=a.seconds,
            send=a.send,
            op1r84=a.op1r84,
            confirmed_idle=a.confirmed_idle,
            allow_monitor=a.allow_monitor,
        )
    if cmd == "usb-play":
        return usb_audio.play(
            a.source,
            start=a.start,
            seconds=a.seconds,
            level_db=a.level_db,
            check_return=a.check_return,
            send=a.send,
            op1r84=a.op1r84,
            confirmed_usb=a.confirmed_usb,
        )
    if cmd == "tempo-match":
        return clockmatch.match(
            a.bpm,
            limit=a.limit,
            channel=a.channel,
            send=a.send,
            op1r84=a.op1r84,
            confirmed_tempo=a.confirmed_tempo,
        )
    if cmd == "automate":
        return automation.automate(
            _spec(a.spec),
            channel=a.channel,
            param_channel=a.param_channel,
            confirmed_channel=a.confirmed_channel,
            op1r84=a.op1r84,
            send=a.send,
            allow_sound_edit=a.allow_sound_edit,
            allow_mix_edit=a.allow_mix_edit,
            take=a.take,
        )
    if cmd == "feedback-enable":
        return feedback.enable(
            channel=a.channel,
            param_channel=a.param_channel,
            param_off=a.param_off,
            send=a.send,
            op1r84=a.op1r84,
            confirmed_com=a.confirmed_com,
        )
    if cmd == "observe":
        return feedback.observe(
            a.seconds,
            until_paired=a.until_paired,
            channel=a.channel,
            param_channel=a.param_channel,
            source=a.source,
            output=a.out,
        )
    if cmd == "pattern":
        return _score_file(patterns.generate(_spec(a.spec)), a.out)
    if cmd == "mseq-build":
        return mseq.build(_spec(a.score), a.output)
    if cmd == "mseq-read":
        return mseq.inspect(a.source, bpm=a.bpm, midi=a.midi)
    if cmd == "screen":
        return screen.read(a.source, crop=a.crop)
    if cmd == "tape-pack":
        return reel.build(_spec(a.spec), a.output, base=a.base, at=a.at)
    if cmd == "tape-view":
        return tapeview.draw(a.source, a.output, start=a.start, seconds=a.seconds)
    if cmd == "tape-map":
        return tapemap.describe(a.source)
    if cmd == "tape-clips":
        return tapemap.extract(a.source, a.output, clip=a.clip)
    if cmd == "multitrack":
        return capture.multitrack(a.output, a.seconds, source=a.source)
    if cmd == "fm-find":
        return fm.analyze(a.source, seconds=a.seconds, count=a.count)
    if cmd == "fm-scan":
        return fm.scan(
            a.output,
            seconds=a.seconds,
            steps=a.steps,
            detents=a.detents,
            channel=a.channel,
            send=a.send,
            op1r84=a.op1r84,
            confirmed_fm=a.confirmed_fm,
        )
    if cmd == "voice":
        return voicing.describe(a.source)
    if cmd == "vary":
        return voicing.vary(a.source, a.output, _spec(a.edits))
    if cmd == "listen":
        return listen.capture(a.seconds, path=a.out, bpm=a.bpm, include_cc=a.include_cc)
    if cmd in ("note", "pad", "trigger"):
        key = int(a.key) if a.key.isdecimal() else a.key
        return perform.hit(
            {"note": "synth", "pad": "drum", "trigger": "trigger"}[cmd],
            key,
            channel=a.channel,
            velocity=a.velocity,
            seconds=a.seconds,
            send=a.send,
        )
    if cmd == "tempo":
        return tempo(a.bpm, a.bars, a.transport, a.send)
    if cmd == "control":
        return perform.control(
            a.action,
            channel=a.channel,
            value=a.value,
            send=a.send,
            allow_transport=a.allow_transport,
        )
    if cmd == "firmware":
        from .firmware import probe

        return probe(a.plugins)
    if cmd == "plugins":
        return plugins.catalog(a.query, kind=a.kind, live=a.live)
    if cmd == "sounds":
        return factory.catalog(a.all)
    if cmd == "sequence":
        return _score_file(
            factory.sequence(a.engine, a.kind, bpm=a.bpm, bars=a.bars, key=a.key, sound=a.sound),
            a.out,
        )
    if cmd == "from-midi":
        return _score_file(
            listen.from_midi(a.source, a.kind, index=a.index, bpm=a.bpm, sound=a.sound), a.out
        )
    if cmd == "plan":
        return compile_score(_spec(a.score)).plan()
    if cmd == "play":
        return perform.play(
            compile_score(_spec(a.score)),
            a.track,
            channel=a.channel,
            sync=a.sync,
            transport=a.transport,
            wait_start=a.wait_start,
            send=a.send,
            take=a.take,
            audio_input=a.device,
            on_ready=lambda: print(
                "Ready for OP-1 Play or Continue. Waiting up to 30 seconds.",
                file=sys.stderr,
                flush=True,
            ),
        )
    if cmd == "bounce":
        from .bounce import bounce

        return bounce(
            _spec(a.score),
            a.output,
            send=a.send,
            op1r84=a.op1r84,
            channel=a.channel,
            align_ms=a.align_ms,
            tail=a.tail,
        )
    if cmd == "export":
        return export_midi(compile_score(_spec(a.score)), a.output)
    if cmd == "render":
        return render.render(_spec(a.score), a.output, full_tape=a.full_tape)
    if cmd == "backup":
        return disk.backup(a.output, a.source)
    if cmd == "edit":
        return tape.edit(_spec(a.spec), a.output)
    if cmd == "record":
        return capture.record(a.output, a.seconds, device=a.device)
    if cmd == "radio":
        return sampling.sample(
            a.output,
            a.kind,
            a.seconds,
            source=a.source,
            start=a.start,
            slices=a.slices,
            live=a.live,
            device=a.device,
        )
    if cmd == "patch":
        return patch.build(a.source, a.output, a.kind, a.slices)
    if cmd == "preset":
        return patch.instrument(a.name, a.output, a.kind, fx=a.fx, lfo=a.lfo, octave=a.octave)
    if cmd == "inspect":
        return patch.inspect(a.source)
    if cmd == "remote":
        return remote.remote(
            a.action,
            value=a.value,
            index=a.index,
            channel=a.channel,
            param_channel=a.param_channel,
            send=a.send,
            op1r84=a.op1r84,
            allow_tape_edit=a.allow_tape_edit,
            allow_sound_edit=a.allow_sound_edit,
            allow_mix_edit=a.allow_mix_edit,
            allow_panel_edit=a.allow_panel_edit,
            allow_transport=a.allow_transport,
            confirmed_channel=a.confirmed_channel,
        )
    raise ValueError(f"Unknown command: {cmd}")


def tempo(bpm, bars=4, transport=False, send=False):
    number(bpm, 20, 220, "bpm")
    number(bars, 1, 256, "bars", True)
    score = Score(bpm, bars, [])
    if score.seconds > 360:
        raise ValueError("Clock run exceeds six minutes")
    return perform.play(score, sync="send", transport=transport, send=send, clock_only=True)


def _interrupt(*_):
    raise KeyboardInterrupt


def main():
    args = _parser().parse_args()
    if args.cmd == "mcp":
        from .server import server

        def stop_server(*_):
            device.shutdown()
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, stop_server)
        signal.signal(signal.SIGINT, stop_server)
        try:
            server.run(transport="stdio")
        except KeyboardInterrupt:
            return 130
        finally:
            device.shutdown()
        return 0
    signal.signal(signal.SIGTERM, _interrupt)
    if args.cmd in ("feedback-enable", "handsfree", "input-check") and hasattr(signal, "SIGHUP"):
        # Release a held Shift when the setup terminal closes.
        signal.signal(signal.SIGHUP, _interrupt)
    try:
        result = run(args)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except KeyboardInterrupt as exc:
        print(json.dumps(device.failure(exc)), file=sys.stderr)
        return 130
    except (ValueError, OSError, RuntimeError, TypeError, EOFError, rtmidi.RtMidiError) as exc:
        print(json.dumps(device.failure(exc)), file=sys.stderr)
        return 1
