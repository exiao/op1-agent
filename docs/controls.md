# Control the original OP-1

## First connection

Connect one original OP-1 to a Mac over USB. Keep the Mac unlocked for disk transfers. Use the startup disk for this checkout and all working files.

```sh
./bin/op1 status
./bin/op1 firmware --plugins
./bin/op1 plugins tape --kind fx
```

Check `midi_verified` and the live IDENT result. On one upgraded unit the USB descriptor still reported 0242. Stop if the live build, model or number of devices is wrong. These panel controls need **op1r 84**. The [stock OP-1](https://teenage.engineering/guides/op-1/original/song-rendering-and-connectivity) can still use MIDI notes and backup functions without that firmware.

On op1r, use Shift + Album (COM), release both, then T1 for normal OP-1 mode. T1–T4 are the small keys below the display. Hold Shift to check MIDI, KEYS, PARAM and FEEDBACK. KEYS can follow the instrument MIDI channel when set to OP. Use separate, enabled channels for KEYS and PARAM. Turn FEEDBACK on. Leave the channel choices alone if they already work. The settings persist.

- Blue sets the instrument channel, green sets KEYS, white selects PARAM and orange switches FEEDBACK. Never step PARAM remotely through a channel shared with KEYS. When numbers overlap, parameters take priority. The same command could turn a knob or change a preset.
- To check feedback passively, start `./bin/op1 observe --seconds 60 --channel 1 --param-channel 16` with the actual numbers. If needed, on COM → OP-1 hold Shift, turn FEEDBACK off, wait a second, turn it on and release Shift promptly. Read the routing hints and received controls. Silence alone does not indicate the setting.
- The optional [setup launcher](../Enable%20OP-1%20Feedback.command) is for a confirmed COM page with FEEDBACK off. The [listener](../Check%20OP-1%20Feedback.command) assumes KEYS 1 and PARAM 16. Prefer the CLI for other channels.

## Hands-free checks

Use a fresh [backup](tape.md). Confirm low volume, normal mode, Beat Match, idle Tape, Album and MIDI SEQ with recording disarmed, onboard sequencer off, no held keys, no pending changes and no other device or app routing audio or MIDI. The operator must establish these initial conditions. Do not assume they still hold after a disconnect or a handoff.

The examples below are **previews**. They use illustrative channels and track numbers. Replace them with the current ones. Use `--op1r84 --confirmed-idle --send` only with permission for the specific operation.

```sh
./bin/op1 handsfree locate --param-channel 16
./bin/op1 handsfree link --channel 2 --param-channel 16 --unmuted-track 4
./bin/op1 handsfree snapshot --channel 2 --param-channel 16 --unmuted-track 4
./bin/op1 handsfree mute-test --channel 2 --param-channel 16 --unmuted-track 4
./bin/op1 handsfree tempo-test --channel 2 --param-channel 16 --unmuted-track 4
./bin/op1 handsfree usb-out --mode master --channel 2 --param-channel 16 --unmuted-track 4
```

**Except for locate, each live check sends a real unmute request and a Tape/Stop gesture.** Choose a track already known to be unmuted. A mistaken track number can change the mix. The device maps mute values below 64 to off. Sending 1 therefore returns the canonical 0 if feedback is working. Only after that response on the expected PARAM channel does the tool ask for Stop on KEYS. It requires the MIDI Stop response before proceeding. No hands-free operation starts playback, arms a recorder or sends a preset parameter.

| Action | Change and verification |
| --- | --- |
| `locate` | Start in Synth with a quiet dedicated six-input OP-1 endpoint. The tool alternates Drum and Synth mode keys (CC8 and CC7) on channels other than PARAM. It measures the stereo idle offset without playing a note. It can return a candidate or no result. The buttons are mode keys, separate from sound slots 7 and 8. The candidate alone does not establish routing. |
| `link` | Performs just the two checks above. The device may be left on Tape. Check both `param_confirmed` and `keys_confirmed`. |
| `snapshot` | Opens COM → OP-1, cycles FEEDBACK and checks for the fresh mixer burst. Leaves FEEDBACK on. Values are 7-bit readings. Inactive effects and linked sample boundaries may be absent. |
| `mute-test` | Temporarily mutes the chosen track and requests its previous unmuted state. Checks both replies. The test alone does not establish an audible output. |
| `tempo-test` | Requires a stable whole BPM in 40–218. Requests +2 BPM, measures the clock, then reverses after a confirmed increase. Beat Match can link tape speed. If a step is uncertain, inspect the reported starting BPM before continuing. |
| `usb-out` | Navigates to the clock page and T2. The blue control saturates at MASTER. The tool chooses master, pre or post without touching MIDI SEQ or OP-LAB. This setting persists. `verified` stays false until you independently check the [audio](capture.md). Record the original mode first. |

Look for `partial` and any recovery advice on failure. Do not replay an uncertain action. A disconnect can leave a setting changed. Never use these results as a substitute for the separate live proofs and permissions for generic edits.

## Playback boundaries

- `./bin/op1 clock-check --bars 8` follows the input without sending. It expects 768 intervals. Beat Match sends clock even while stopped. For an existing score, `play --sync follow` discards a startup backlog. `--wait-start` follows a received Start or Continue.
- Preview `./bin/op1 remote synth 4 --channel 2` or `./bin/op1 remote drum 4 --channel 2` with the correct KEYS channel. Confirm the page and routing before sending. A slot refers to a saved position. The firmware gives no direct slot-name readback. Check note routing separately. `bounce` requires KEYS and notes on the same channel.
- `remote` is a separate general-purpose tool. Some commands can edit or erase material. Use `--help` and review the preview. Parameter writes may persist at a finer resolution than MIDI can reproduce. Leave scenes and private sequence transfer alone unless explicitly requested.
- For a listening test use a stopped, unarmed tape and an existing clip. Arrange a reliable Stop. `op1 cancel` cooperatively interrupts an agent operation. It cannot stop a tape that was started outside it. On the real panel use Stop if needed.
- The tool cannot safely infer the current station or input. Toggle monitoring only on a known Tape or Mixer page, after checking for feedback paths. The Input button on a sampler can modify that sound. A MIDI note on an editor can program a step.
- Use [input-check](input-verification.md) for a bounded comparison. The raw `remote input`, `remote input_page` and `remote midi_seq` gestures require `--allow-panel-edit` for live sends. The controller cannot read the active page. A MIDI SEQ arm can survive leaving its view. `remote record` targets audio tape.

See [op1r CC controls](https://github.com/pcppcp/op1r/blob/62a3a9db02f635c992e692d9adffffa6a27cf21a/docs/midi/cc.md), [USB OUT controls](https://github.com/pcppcp/op1r-src/blob/44b84fc7ba410a9ab317e2e3ebf1c295769ed106/synth_sdk/screens/usbout.c), [MIDI feedback](https://github.com/pcppcp/op1r-src/blob/44b84fc7ba410a9ab317e2e3ebf1c295769ed106/synth_sdk/midi/ccmap.c) and [mute handling](https://github.com/pcppcp/op1r-src/blob/44b84fc7ba410a9ab317e2e3ebf1c295769ed106/synth_sdk/midi/mx.c).
