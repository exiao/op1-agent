"""Local-only stdio MCP surface with new files confined to sessions/."""

import json
from functools import wraps
from pathlib import Path
from typing import Literal

import rtmidi
from anyio.from_thread import check_cancelled
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import (
    automation,
    capture,
    clockmatch,
    device,
    disk,
    factory,
    feedback,
    fm,
    listen,
    mseq,
    patch,
    patterns,
    perform,
    reel,
    render,
    sampling,
    screen,
    tape,
    tapemap,
    tapeview,
    usb_audio,
    voicing,
)
from .cli import tempo
from .files import ROOT
from .score import compile_score, export_midi

SESSION = ROOT / "sessions"
server = MCPServer(
    "op1",
    instructions=(
        "Control an original OP-1. Call op1_status before live use. Performance calls preview by "
        "default. Only set send=true if the user wants hardware playback and tape is safe. "
        "Choose panel mode/slot manually on stock firmware. All file paths must stay inside "
        f"{SESSION}. Use new names. One sound per USB pass. A render is local sample audio."
    ),
    log_level="ERROR",
)


def tool(fn):
    @wraps(fn)
    def invoke(*args, **kwargs):
        try:
            with device.worker(check_cancelled):
                return fn(*args, **kwargs)
        except (ValueError, TypeError, OSError, RuntimeError, EOFError, rtmidi.RtMidiError) as exc:
            if hasattr(exc, "partial_result"):
                raise ToolError(json.dumps(device.failure(exc), allow_nan=False)) from exc
            raise ToolError(str(exc) or type(exc).__name__) from exc

    return server.tool()(invoke)


def _file(name: str) -> Path:
    if not name or SESSION.is_symlink():
        raise ValueError("Use a path under the local sessions directory")
    SESSION.mkdir(exist_ok=True, mode=0o700)
    path = SESSION / name
    root = SESSION.resolve()
    if path.is_symlink() or not path.resolve().is_relative_to(root) or path.resolve() == root:
        raise ValueError("Files must be under sessions/ and cannot be symlinks")
    return path


def _score(spec: dict) -> dict:
    parts = compile_score(spec).tracks
    return {
        **spec,
        "tracks": [
            {**raw, "sample": str(_file(part.sample))} if part.sample else raw
            for raw, part in zip(spec["tracks"], parts)
        ],
    }


@tool
def op1_status() -> dict:
    """Check original OP-1 identity, USB revision, MIDI clock, and audio input. No notes or transport."""
    return {
        **device.status(),
        "sessions": str(SESSION),
        "disk_mode": [str(p) for p in disk.mounted()],
    }


@tool
def op1_sounds(all_presets: bool = False) -> dict:
    """List factory slots and sample names for local rendering. User hardware slots can differ."""
    return factory.catalog(all_presets)


@tool
def op1_sequence(
    engine: Literal["finger", "pattern", "endless"],
    kind: Literal["drum", "synth"],
    bpm: float = 76,
    bars: int = 4,
    key: int = 1,
    sound: str | None = None,
) -> dict:
    """Decode a stock sequencer pattern to a score. Finger key is 1–14. Edit or pass the result to play/render."""
    return factory.sequence(engine, kind, bpm=bpm, bars=bars, key=key, sound=sound)


@tool
def op1_plan(score: dict) -> dict:
    """Check a score and list passes. Example {"bpm":76,"bars":1,"tracks":[{"kind":"drum","name":"beat","pads":{"1":"X... .... X... ...."}}]}. Synth notes are [beat, "C4" or chord, length_beats, velocity]. Optional loop in beats, sound, slot, gain, pan. Up to four tracks."""
    return compile_score(score).plan()


@tool
def op1_hit(
    kind: Literal["synth", "drum", "trigger"],
    key: int | str,
    velocity: int = 54,
    seconds: float = 0.2,
    channel: int = 1,
    send: bool = False,
) -> dict:
    """Gate one note (C4=60), pad (1-24), or experimental sequencer trigger. Select mode manually. Preview unless send."""
    return perform.hit(kind, key, velocity=velocity, seconds=seconds, channel=channel, send=send)


@tool
def op1_play(
    score: dict,
    track: str | None = None,
    channel: int = 1,
    sync: Literal["local", "send", "follow"] = "local",
    transport: bool = False,
    wait_start: bool = False,
    take: str | None = None,
    send: bool = False,
) -> dict:
    """One panel-selected pass. Local keeps tape alone, send clocks a SYNC slave, follow uses Beat Match. Transport may record if armed. Optional take is a WAV on #243+. Preview unless send."""
    return perform.play(
        compile_score(score),
        track,
        channel=channel,
        sync=sync,
        transport=transport,
        wait_start=wait_start,
        send=send,
        take=_file(take) if take else None,
    )


@tool
def op1_bounce(
    score: dict,
    output: str,
    channel: int = 1,
    align_ms: float = 83,
    tail: float = 1.0,
    op1r84: bool = False,
    send: bool = False,
) -> dict:
    """Preview or record slotted parts to USB stems and mix. Live requires op1r84, send, stopped unarmed tape, and the sequencer off. Check KEYS and notes on the requested channel and PARAM off or separate. No transport."""
    from .bounce import bounce

    return bounce(
        score,
        _file(output),
        send=send,
        op1r84=op1r84,
        channel=channel,
        align_ms=align_ms,
        tail=tail,
    )


@tool
def op1_tempo(bpm: float, bars: int = 4, send: bool = False) -> dict:
    """Bounded 24 PPQN MIDI clock, no tape Start. OP-1 must be in SYNC to follow. Preview unless send."""
    return tempo(bpm, bars, False, send)


@tool
def op1_control(
    action: Literal["start", "stop", "continue", "seek", "cc1", "cc2", "cc3", "cc4"],
    value: int | None = None,
    channel: int = 1,
    send: bool = False,
    allow_transport: bool = False,
) -> dict:
    """Tape transport or MIDI LFO. Seek uses sixteenths, CC uses 0-127. Start can record armed tape. Preview unless send."""
    return perform.control(
        action, value=value, channel=channel, send=send, allow_transport=allow_transport
    )


@tool
def op1_listen(seconds: float = 5, output: str | None = None, bpm: float | None = None) -> dict:
    """Passively monitor MIDI keys, sequencer, CC and clock. Optional new .mid keeps CC1–4 only to avoid replaying panel changes."""
    return listen.capture(seconds, path=_file(output) if output else None, bpm=bpm)


@tool
def op1_from_midi(
    source: str,
    kind: Literal["synth", "drum"],
    index: int = 1,
    bpm: float | None = None,
    sound: str | None = None,
) -> dict:
    """Read a MIDI note track (1-based) as score JSON. Program changes, SysEx and transport are excluded."""
    return listen.from_midi(_file(source), kind, index=index, bpm=bpm, sound=sound)


@tool
def op1_export(score: dict, output: str) -> dict:
    """Export one to four parts to a new multi-track .mid file."""
    return export_midi(compile_score(score), _file(output))


@tool
def op1_render(score: dict, output: str, full_tape: bool = False) -> dict:
    """Make a new folder with local OP-1 sample mix, mono AIFF stems, MIDI and score. Choose sound per part or sample path. full_tape pads stems to 6 min."""
    return render.render(_score(score), _file(output), full_tape=full_tape)


@tool
def op1_backup(output: str) -> dict:
    """Read a mounted OP-1 disk to a new local backup folder and verify digests. Requires COM → DISK."""
    return disk.backup(_file(output))


@tool
def op1_edit(
    tracks: dict[str, str], operations: list[dict], output: str, bpm: float | None = None
) -> dict:
    """Edit local tracks 1–4. Positions in seconds, or beats if bpm is set. Ops take op, track, start/end (cut, copy, trim, reverse, fade, loop), count (loop), from and to (fade), at (paste, overdub). Finish with export, stems or mixdown."""
    spec = {"tracks": {k: str(_file(v)) for k, v in tracks.items()}, "operations": operations}
    if bpm is not None:
        spec["bpm"] = bpm
    return tape.edit(spec, _file(output))


@tool
def op1_record(output: str, seconds: float) -> dict:
    """Record a monitored OP-1 USB audio input to a new WAV. No default microphone fallback."""
    return capture.record(_file(output), seconds)


@tool
def op1_sample(
    output: str,
    kind: Literal["drum", "synth"],
    seconds: float,
    source: str | None = None,
    start: float = 0,
    slices: int = 1,
    live: bool = False,
) -> dict:
    """Build a new .aif patch from a local take or explicitly live monitored FM. Tune on the panel. Drum ≤12s/24 slices, synth ≤6s/1 slice."""
    return sampling.sample(
        _file(output),
        kind,
        seconds,
        source=_file(source) if source else None,
        start=start,
        slices=slices,
        live=live,
    )


@tool
def op1_inspect(source: str) -> dict:
    """Inspect an original OP-1 patch including engine metadata and sample ranges."""
    return patch.inspect(_file(source))


@tool
def op1_remote(
    action: str,
    value: int | None = None,
    index: int | None = None,
    channel: int = 1,
    param_channel: int | None = None,
    send: bool = False,
    op1r84: bool = False,
    allow_tape_edit: bool = False,
    allow_sound_edit: bool = False,
    allow_mix_edit: bool = False,
    allow_panel_edit: bool = False,
    allow_transport: bool = False,
    confirmed_channel: bool = False,
) -> dict:
    """Optional op1r 84 only. Preview a panel gesture such as synth/drum slot 1-8, track 1-4, seq, loop_toggle, blue/green/white/orange ticks, or mixer volume. Stock is unsupported. Check KEYS and a distinct or disabled PARAM before panel gestures. Require explicit permission for sound, mixer, panel and tape changes. Tape edits also require a backup."""
    from .remote import remote

    return remote(
        action,
        value=value,
        index=index,
        channel=channel,
        param_channel=param_channel,
        send=send,
        op1r84=op1r84,
        allow_tape_edit=allow_tape_edit,
        allow_sound_edit=allow_sound_edit,
        allow_mix_edit=allow_mix_edit,
        allow_panel_edit=allow_panel_edit,
        allow_transport=allow_transport,
        confirmed_channel=confirmed_channel,
    )


@tool
def op1_cancel() -> dict:
    """Cancel a running agent MIDI performance and release its notes. Does not stop a manually started tape."""
    return device.cancel()


@tool
def op1_preset(
    name: str,
    output: str,
    kind: Literal["drum", "synth"],
    fx: str | None = None,
    lfo: str | None = None,
    octave: int | None = None,
) -> dict:
    """Save a local .aif from a stock instrument. Optional effect/LFO name or off, synth octave -4 to 4. Requires DISK import and panel selection on stock hardware."""
    return patch.instrument(name, _file(output), kind, fx=fx, lfo=lfo, octave=octave)


@tool
def op1_firmware(plugins: bool = False) -> dict:
    """Check a running op1r build and optionally list its plug-ins via read-only USB MIDI queries."""
    from .firmware import probe

    return probe(plugins)


@tool
def op1_plugins(
    query: str = "",
    kind: Literal["synth", "drum", "sampler", "fx", "seq", "tool"] | None = None,
    live: bool = False,
) -> dict:
    """Find op1r 84 sounds and primary knob CCs by name, sound or control. Optional live inventory is read-only. Selection is unknown."""
    from .plugins import catalog

    return catalog(query, kind=kind, live=live)


@tool
def op1_observe(
    seconds: float = 5,
    until_paired: bool = False,
    channel: int = 1,
    param_channel: int = 16,
    output: str | None = None,
    source: str | None = None,
) -> dict:
    """Read op1r 84 MIDI feedback or decode saved JSON lines. Supply the KEYS and distinct PARAM channels. No tape-arm or screen inference."""
    return feedback.observe(
        seconds,
        until_paired=until_paired,
        channel=channel,
        param_channel=param_channel,
        output=_file(output) if output else None,
        source=_file(source) if source else None,
    )


@tool
def op1_pattern(spec: dict) -> dict:
    """Expand Euclid or Dots lanes into a playable local score. No device programming. Each track needs engine, kind, name, lanes."""
    return _score(patterns.generate(spec))


@tool
def op1_mseq_build(score: dict, output: str) -> dict:
    """Build a local op1r 84 .mseq. No live installation. Up to four tracks, additional dest/input routing (instr, seq, midi)."""
    return mseq.build(score, _file(output))


@tool
def op1_mseq_read(source: str, bpm: float = 120, midi: str | None = None) -> dict:
    """Inspect local op1r MSEQ data and optionally export MIDI. Tempo is an interpretation."""
    return mseq.inspect(_file(source), bpm=bpm, midi=_file(midi) if midi else None)


@tool
def op1_screen(source: str, crop: str | None = None) -> dict:
    """Read a supplied display photo with macOS Vision OCR. Optional crop x,y,width,height. Never assume current hardware or arm state."""
    return screen.read(_file(source), crop=crop)


@tool
def op1_tape_map(source: str) -> dict:
    """Read saved clip boundaries and common gaps from a local backup with tape.db or AIFF regn markers. Snapshot only."""
    return tapemap.describe(_file(source))


@tool
def op1_tape_view(source: str, output: str, start: float = 0, seconds: float | None = None) -> dict:
    """Draw a saved tape with four peak waveforms, boundaries and unmarked samples in a new SVG. Times in seconds. No live playhead."""
    return tapeview.draw(_file(source), _file(output), start=start, seconds=seconds)


@tool
def op1_tape_clips(source: str, output: str, clip: int | None = None) -> dict:
    """Extract a saved clip id or all clips and a manifest to a fresh local folder. No device writes."""
    return tapemap.extract(_file(source), _file(output), clip=clip)


@tool
def op1_multitrack(output: str, seconds: float, source: str | None = None) -> dict:
    """One input-only USB take of main L/R and tracks 1-4 or split a local 6-channel WAV. Never sends transport. Use existing playback with MASTER + TRACKS PRE or POST for isolated audio."""
    return capture.multitrack(_file(output), seconds, source=_file(source) if source else None)


@tool
def op1_fm_find(source: str, seconds: float = 3, count: int = 5) -> dict:
    """Rank nonoverlapping sample regions from a radio recording or take. Use the source, start and seconds with op1_sample."""
    return fm.analyze(_file(source), seconds=seconds, count=count)


@tool
def op1_fm_scan(
    output: str,
    seconds: float = 2,
    steps: int = 5,
    detents: int = 1,
    channel: int = 1,
    send: bool = False,
    op1r84: bool = False,
    confirmed_fm: bool = False,
) -> dict:
    """Preview by default. For live scan confirm FM input page, monitoring, stopped and unarmed tape, safe level and distinct KEYS channel. Green knob movement and return are relative, unverified."""
    return fm.scan(
        _file(output),
        seconds=seconds,
        steps=steps,
        detents=detents,
        channel=channel,
        send=send,
        op1r84=op1r84,
        confirmed_fm=confirmed_fm,
    )


@tool
def op1_voice(source: str) -> dict:
    """Inspect a local original patch and show supported edits in raw units."""
    return voicing.describe(_file(source))


@tool
def op1_vary(source: str, output: str, edits: dict) -> dict:
    """Create a new local patch with checked edits to supported controls. Use op1_voice first. No installation."""
    return voicing.vary(_file(source), _file(output), edits)


@tool
def op1_automate(
    spec: dict,
    channel: int = 1,
    param_channel: int = 16,
    confirmed_channel: bool = False,
    op1r84: bool = False,
    send: bool = False,
    allow_sound_edit: bool = False,
    allow_mix_edit: bool = False,
    take: str | None = None,
) -> dict:
    """Preview or perform op1r 84 control lanes on the current sound. Requires explicit permission and channel confirmation. Changes can persist. No slot selection or transport."""
    return automation.automate(
        spec,
        channel=channel,
        param_channel=param_channel,
        confirmed_channel=confirmed_channel,
        op1r84=op1r84,
        send=send,
        allow_sound_edit=allow_sound_edit,
        allow_mix_edit=allow_mix_edit,
        take=_file(take) if take else None,
    )


@tool
def op1_slots(source: str) -> dict:
    """List saved patch names and engine types from a session-local backup. Cannot identify the active slot."""
    return voicing.slots(_file(source))


@tool
def op1_usb_play(
    source: str,
    start: float = 0,
    seconds: float | None = None,
    level_db: float = -24,
    send: bool = False,
    op1r84: bool = False,
    confirmed_usb: bool = False,
    check_return: bool = False,
) -> dict:
    """Preview or play a local 44.1 kHz file. Confirm idle recorders, safe USB monitoring and no loopback first. Optional check_return compares master L/R in memory, 0.5 to 2 seconds at -30 dB or quieter."""
    return usb_audio.play(
        _file(source),
        start=start,
        seconds=seconds,
        level_db=level_db,
        send=send,
        op1r84=op1r84,
        confirmed_usb=confirmed_usb,
        check_return=check_return,
    )


@tool
def op1_tempo_match(
    bpm: int,
    limit: int = 8,
    channel: int = 1,
    send: bool = False,
    op1r84: bool = False,
    confirmed_tempo: bool = False,
) -> dict:
    """Preview a bounded tempo adjustment. Live operation needs confirmed TEMPO page, Beat Match, unarmed stopped tape and consent to internal changes. Check outgoing clock every step."""
    return clockmatch.match(
        bpm, limit=limit, channel=channel, send=send, op1r84=op1r84, confirmed_tempo=confirmed_tempo
    )


@tool
def op1_harvest(
    source: str,
    output: str,
    seconds: float | None = None,
    count: int = 12,
    bpm: float | None = None,
) -> dict:
    """Cut high-scoring non-overlapping passages from a recording into a local OP-1 kit with a WAV and map. Limit 12 s total."""
    return fm.harvest(_file(source), _file(output), seconds=seconds, count=count, bpm=bpm)


@tool
def op1_mseq_feed(
    score: dict,
    track: str | None = None,
    channel: int = 2,
    send: bool = False,
    op1r84: bool = False,
    confirmed_sequencer: bool = False,
    allow_transport: bool = False,
) -> dict:
    """Supervised notes-only MIDI SEQ transfer. First note may start tape. Only after user confirms MIDI arm, safe empty area, routing and ability to press Stop. Never arms or stops tape."""
    return mseq.feed(
        _score(score),
        track=track,
        channel=channel,
        send=send,
        op1r84=op1r84,
        confirmed_sequencer=confirmed_sequencer,
        allow_transport=allow_transport,
    )


@tool
def op1_tape_pack(
    spec: dict, output: str, base: str | None = None, at: float | None = None
) -> dict:
    """Stage four local AIFC tracks, never install. Four tracks with name, files and channel (left/right/mono), optional gain. Cuts use seconds or beats if bpm is given. Optional base is a copied backup. Insertion at is always seconds."""
    rows = spec.get("tracks")
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError("Supply four track groups")
    for g in rows:
        if (
            not isinstance(g, dict)
            or not isinstance(g.get("files"), list)
            or len(g["files"]) > 16
            or not all(isinstance(f, str) for f in g["files"])
        ):
            raise ValueError("Supply session-local files for each group")
    return reel.build(
        {**spec, "tracks": [{**g, "files": [str(_file(f)) for f in g["files"]]} for g in rows]},
        _file(output),
        base=_file(base) if base is not None else None,
        at=at,
    )
