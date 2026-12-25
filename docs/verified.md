# Hardware verification

Tested on one original OP-1 running op1r 84 on OS #246 with macOS, CoreMIDI and a six-channel 44.1 kHz USB input. Results are observations from that unit. Use the [current checks](controls.md) on your own instrument.

| Test | What came back |
| --- | --- |
| USB identity | The build identified itself as op1r 84. The catalog matched all 61 installed file names and sizes. Contents and active selections were not identified. |
| Discovery | Synth and Drum mode changed the idle stereo offset on one MIDI channel. A separate unmute correction verified PARAM. A MIDI Stop reply verified KEYS. Only one of the two tested note channels produced an audible return. |
| Sound recall | The same quiet key produced distinct responses on Synth and Drum. Switching each bank between two saved slots and back returned all 16 changed synth parameters and three drum parameters to baseline. |
| Multitrack | Master L/R appeared on USB 1–2. In PRE, USB 3–6 matched the corresponding four saved tape tracks on active sections. Two tracks contained only short remnants outside clip markers. |
| Navigation | Play at zero returned MIDI Start. A stopped jump forward one bar then Play returned Song Position Pointer 16 and Continue. The backward jump returned to the opening. Two backward jumps from the end reached an active track near the end. |
| Loop | The existing loop repeated after exactly the number of sample frames in the tape database. No loop boundary was edited. |
| USB OUT | The CLI changed PRE, POST and MASTER without further panel taps. Compared with a manually selected reference, PRE and POST produced the expected distinct track levels. MASTER gave zeros on all direct feeds while stereo playback continued. |
| [FM monitoring](input-verification.md#hardware-results) | The operator identified FM on screen. Two Input taps bracketed a rise of 58 dB left and 59 dB right above the louder quiet reading. The effect repeated after returning from USB. |
| [USB input](input-example.json) | With USB selected and the monitor switched on, the excerpt returned with signed correlations of −0.982 left and −0.983 right, each delayed 12,798 frames. Both quiet controls were below 0.08 in absolute value. |
| Mute | During a bounded playback test the selected direct output reached digital zero. The original audio returned in sync with a control recording. The controller received 127 when muted and 0 after restoration. Standalone `mute-test` checks replies with tape stopped. |
| Tempo | The installed CLI measured 76.009 → 78.000 → 76.001 BPM. The two-step request followed a single-step trial with no measured change. |
| Backup | Before and after exports matched on both album sides, four tape files, all sample data and 16 saved preset configurations. Logical tape state matched. Some engine previews changed even on consecutive exports, and the SQLite file change counter advanced. |

## Limits

- A completed USB output buffer cannot establish the selected input. The panel labels were confirmed visually. Returning to the original input was checked by audio. The firmware provides no direct selector or station readback through the tested interfaces.
- The tests left radio tuning alone. They did not save a broadcast, use a camera, program a native sequencer or transfer the private MIDI SEQ song. Host-side sequencing and local files are separate from native recording.
- Tape and Album recording, clipboard edits, destructive loop operations, saved sound edits, scene recall, restoring a backup and flashing firmware were excluded. The [tape workflow](tape.md) works on local copies.
- The device can report clock while idle. It does not provide a reliable USB view of the screen, recorder arm, FM station, full preset state or all persistent settings. Do not rely on a cached setup or an absence of traffic.

The checkout deliberately excludes the source recordings, photos, raw device logs and backup files. The offline tests use synthetic fixtures. Hardware verification required a separate authorized session.
