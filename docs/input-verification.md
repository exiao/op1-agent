# Verify an OP-1 audio input

The original OP-1 sends its master mix to the Mac on USB channels 1–2. Sending a clip the other way is a separate operation. The following checks compare the two directions without recording to Tape, saving input audio or changing the source selector. They work on macOS with the original OP-1 and op1r 84.

## Preview first

Use an existing 44.1 kHz mono or stereo file you have permission to play. Pick a distinctive passage with sound spread across the window. A sustained tone, one click, silence, or a stereo mix that cancels in mono is a poor test. Replace `clip.wav` and the example channels and track with your own. **Neither command below opens the instrument.**

```sh
./bin/op1 usb-play clip.wav --seconds 1 --level-db -42 --check-return
./bin/op1 input-check clip.wav --seconds 1 --channel 2 --param-channel 16 --unmuted-track 4
```

For a later excerpt set `--start` in seconds. Use 0.5–2 seconds. Both checks use a single duplex stream per pass. Only the specified excerpt goes to the output. Incoming samples are used in memory and never fed back or written to a file. Results contain levels, timing and comparison statistics. Keep local JSON reports private because they can include file paths and device settings.

## Check an instrument

First verify the [current setup](controls.md) and [backup](tape.md). Confirm low volume, no pending edits or held keys, normal mode, idle sequencers, Tape, Album and MIDI SEQ stopped and unarmed, and no other apps routing MIDI or audio. Keep the OP-1 off the Mac's default input and output routes. Check `./bin/op1 status` and `./bin/op1 firmware --plugins`. Neither clock nor a quiet meter can prove a recorder is disarmed.

| Operation | Live options to append after authorization | Effect |
| --- | --- | --- |
| `usb-play … --check-return` | `--op1r84 --confirmed-usb --send` | Leaves the panel and monitor switch alone. Compares one excerpt at −30 dB or quieter. Requires permission for a brief in-memory measurement. The MCP equivalent is `op1_usb_play` with `check_return=true`. |
| `input-check` | `--op1r84 --confirmed-idle --allow-monitor --send` | CLI only. Requires FEEDBACK, separate KEYS and PARAM, Beat Match and a known unmuted track. Sends a real unmute to that track, selects Tape and checks for Stop. Compares the initial state, one Input toggle and the return toggle. Leaves the panel on Tape. Uses −42 dB. |

**The paired check can briefly monitor a microphone or radio.** Obtain permission for that before running it. A wrong track number can change the mix. The check never presses Record, Lift, Drop, a sound key or an encoder. If the initial master is active it stops before toggling. If the middle pass is active it skips playback for that pass. After a successful first press, cleanup attempts the reverse toggle even on interruption. A dropped cable, failed key release or force-quit can leave the state unknown. Inspect `partial`, `recovery` and `monitor_taps_submitted` before doing anything else. Never repeat a toggle blindly.

## Interpret the result

- **`frames_submitted`** counts audio handed to the driver. **`measured`** means the checker also received the complete comparison window. A skipped pass has no correlation measurement.
- **`usb_monitor_contrast`** requires a strong waveform match that appears or disappears with monitoring, a weak or silent opposite state and a consistent final baseline. The paired command reserves `verified` for this outcome. A match in every pass cannot distinguish the monitor switch from other routing.
- **`level_contrast`** means both channels increased at least fourfold over both quiet readings and cleared the activity threshold. **`baseline_level_returned`** checks each final channel against its initial level within a factor of two. These are acoustic observations. The switch has no direct readback, so `monitor_restoration_verified` stays false.
- **FM** needs an independently observed FM selection and audio that follows monitoring. A noisy signal alone cannot identify the tuner. The [original input guide](https://teenage.engineering/guides/op-1/original/recording-external-sources) describes Shift + Mic for the source page, blue for the source and green for FM tuning. A first-use FM choice belongs to the operator. Avoid blind turns or probing Input on a sampler. USB OUT and CC118 do not select an external source.

The [waveform check](../op1/usb_return.py) uses full-window, mean-removed correlation at delays of 0–500 ms after submission. A strong stereo match requires absolute correlation of at least 0.8 on each side, lags within 44 samples, and agreement in separated parts of the excerpt. Both sides below 0.2 count as weak. Heavy processing, low gain, timing outside the window or a different source can all obscure a return.

## Hardware results

One original OP-1 on op1r 84 returned the following measurements. The numbers below are rounded. No recordings, backup data, local file names, device identifiers or private session logs are distributed.

| Test | Observation | What it establishes |
| --- | --- | --- |
| Control route | The expected normalized unmute reply and MIDI Stop arrived before the comparison. | The tested PARAM and KEYS routes responded. |
| Paired monitor test | Levels rose by 58 dB left and 59 dB right over the louder of the two quiet readings. They returned within 2 dB of the start. | The two taps changed the monitored signal and the baseline returned. |
| USB input | Each quiet pass submitted 48,510 frames of the same local clip. Peak absolute correlations were below 0.10. The active middle pass submitted zero frames. | No positive USB return in the quiet states. The active state was deliberately untested for waveform matching. |
| FM input | The active source had no label available over the tested interfaces. | FM selection and reception remain unconfirmed. |
| Earlier tape playback | The same excerpt matched three previously recorded OP-1 master takes at about 0.98 on both sides. | A positive comparison for the device-to-Mac direction only. |
| Stream completion | Core Audio went inactive about 92 ms before signaling completion with 4,096-frame blocks. | The checker waits for completion after a full buffer and rejects incomplete transfers. |

The [offline tests](../tests/test_usb_audio.py) exercise matching, unrelated sound, missed returns, changes of route, cancellation, interruption and monitor cleanup. They use simulated ports. Run `.venv/bin/python -m pytest -q tests/test_usb_audio.py` without an instrument.

### Optional host control inspection

With macOS Command Line Tools, `pkg-config` and `libusb`, inspect the standard USB Audio descriptors and Core Audio properties without selecting an input. The controller itself needs no extra packages for this test's audio path.

```sh
work=$(mktemp -d)
clang -std=c11 -Wall -Wextra -Werror -framework CoreAudio -framework CoreFoundation \
  $(pkg-config --cflags libusb-1.0) scripts/input_controls.c \
  -o "$work/input-controls" $(pkg-config --libs libusb-1.0)
"$work/input-controls"
```

On the tested unit all three configurations contained an AudioControl header and terminal descriptors, with no selector unit. Core Audio exposed no input data-source control. That limits what the Mac can read. It does not tell you which source is selected.
