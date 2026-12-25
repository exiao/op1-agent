---
name: op1
description: Operate an original Teenage Engineering OP-1 on macOS. Use for OP-1 and op1r MIDI, playback, sound selection, sequencers, clock, USB feedback, recording, multitrack capture, sampling, tape and verified backups.
---

# Work with the original OP-1

Use the connected original instrument when the task calls for hardware. Identify the [project root](../../README.md) from this skill’s resolved directory, two levels up. Run `./bin/op1` from the root or the installed `~/.local/bin/op1`. Results are JSON. Use a fresh location under `sessions/` for each take. Keep the original files and backups.

## Start safely

1. For local work skip device discovery. For a connected instrument use `op1 status`, then `op1 firmware --plugins`. A USB revision alone cannot identify the running build. The Field has different controls. Only a current op1r 84 reply enables this panel profile.
2. For live changes establish safe volume, normal mode, stopped and unarmed Tape, Album and MIDI SEQ, no held keys, no pending edits, and no other routing. Disable the onboard sequencer before direct playing. Confirm current KEYS and PARAM are separate. A clock, a quiet take or a saved log cannot prove the recorder state.
3. Review [control and setup](../../docs/controls.md) and the [hardware evidence](../../docs/verified.md). Use the smallest authorized operation. Preview MIDI actions before sending. `record`, live `multitrack`, `radio --live` and photo capture can access hardware immediately. Never open a camera or a mic without explicit consent.
4. Protect existing data. Make a [verified backup](../../docs/tape.md) before a change that might affect it. Do not write to a mounted device, load presets, change firmware, record to tape or edit the original tape without a specific request. Stop on ambiguous feedback, partial sends or failed releases. Read the partial report before any recovery.

## Work without repeated panel prompts

For **USB input or FM**, use the [input verification guide](../../docs/input-verification.md). Preview `op1 usb-play FILE --seconds 1 --level-db -42 --check-return` for one comparison with no switch changes. For an authorized paired monitor check see `op1 input-check --help`. This CLI-only operation verifies a known unmute and Tape/Stop, then may briefly open a live microphone. It never selects the source. Require consent for monitoring and a confirmed idle setup. Stop on unexpected activity or ambiguous restoration.

Report the audio result, any skipped pass and the limits separately. A rise in level alone identifies neither FM nor USB. USB OUT chooses which channels the computer receives. CC118 controls tape level. For preservation work, avoid changing input settings without an observed starting value, using Copy as a preview or enabling MIDI SEQ. Even loading it can change its private song.

For saved comparisons use `op1 input-report INITIAL.json USB.json FINAL.json`. Add `--observed-fm` only for a visually confirmed starting FM selection. On the [measured unit](../../docs/input-verification.md#hardware-results) one reverse turn left USB selected. Check the waveform after each change. Never reuse that turn count as a fixed recipe or claim an exact frequency from the level alone.

Use `op1 handsfree --help` for the bounded operations. After the initial setup, handle page changes and tests yourself with current authorization. Do not ask the user to repeat a confirmed step. Use the live clock, parameter replies and audio for confirmation.

- If the panel route may have moved and PARAM is known, start on Synth and preview `op1 handsfree locate --param-channel N`. Live locate switches only between Synth and Drum and measures idle USB levels. It may find no candidate. Never treat the candidate as proof that notes use the same channel.
- Use `op1 handsfree link --channel K --param-channel N --unmuted-track T` only when the track is already known to be unmuted. Live link sends an actual unmute and Stop. Each hands-free operation rechecks the route independently. Only add `--confirmed-idle --op1r84 --send` when the conditions and the specific action are authorized.
- `snapshot` refreshes parameter feedback. `tempo-test` temporarily raises and restores a steady whole-number tempo. `mute-test` temporarily mutes and restores the known track. `usb-out` changes a persistent setting. Record the previous setting and restore it after a test. Verify playback using an existing source and the relevant USB channels. A successful send cannot establish the displayed page.
- Keep generic encoders, parameter edits, a native MIDI SEQ feed and monitoring changes behind their own checks. Do not use a guessed encoder turn to find an input or station. Avoid Input on a sampler and notes on a sequencer editor. They can replace data.

## Play and capture

- Consult the [original guide map](references/original-guide.md) for the page, sound engine, instrument key and sequencer behavior. T1–T4 are the keys under the display, separate from the eight sound buttons. A snapshot of a slot bank does not prove the live selection.
- For user-provided music use [score validation](../../docs/score.md). Compare the requested part, timing, pitch range, velocity and note releases against the source. Distinguish a host sequence from programming a hardware sequencer. For a direct pass use one instrument at a time. Audition quietly if authorized.
- `op1 clock-check --bars 8` listens only. In Beat Match expect 96 clock intervals per 4/4 bar. On tape the device can send Start at zero or a sixteenth-note position and Continue elsewhere. Stop between jumps. Shift + arrows during playback can move a loop.
- For [audio capture](../../docs/capture.md), select the unique OP-1 endpoint. Inspect original takes, peaks, clipping, overflow, DC offsets, transients, timing and tails. Confirm separate feeds with real active material. Retain raw audio alongside any local edits. For [sampling](../../docs/patch.md), use the owner’s material and keep new files local. The [factory bank](../../docs/factory.md) is optional.
- When delivering, separate device evidence, local work and unknowns. Link the usable files and say what was restored. If a test could change an unobservable setting or overwrite the user’s work, leave it out and explain that limit.
