# Capture audio from an original OP-1

**`play` and `bounce` preview by default.** `record`, `radio --live` and `multitrack` without a source open an input immediately. Use help to review options without recording.

```sh
./bin/op1 record --help
./bin/op1 multitrack --help
./bin/op1 bounce --help
```

For existing tape files, use a [disk backup](tape.md). A live take records the routed input and cannot preserve saved clip boundaries.

## Select the input

Earlier hardware checks confirmed main L/R capture on an original OP-1 running op1r 84. USB audio availability varies with firmware. The controller’s automated capture tests use simulated devices. Check your own routing and levels before recording.

Automatic selection requires exactly one matching input with 1, 2 or 6 channels. Accepted names are `OP-1`, `Teenage Engineering OP-1`, `OP-1 Audio` and `OP-1 USB Audio`, ignoring case. A six-channel input supplies main L/R on channels 1–2 for ordinary takes.

For a dedicated mono or stereo line input, specify `--device` with its exact, case-sensitive name. Accepted labels are `USB Line In`, `USB Line Input`, `External Line In` and `External Line Input`. Check the wiring yourself. The recorder never falls back to the system default or enables monitoring.

## Record a single take

When ready to record, replace the output name with a new local WAV path in an existing directory. This command records immediately without starting tape.

```sh
./bin/op1 record NEW_TAKE.wav --seconds 8
```

The recorder writes PCM16 at the input’s nominal rate up to 96 kHz. Duration ranges from one frame to 360 seconds. Check `peak` and `rms` in the result. `empty` indicates digital silence, `low_signal` a peak below 0.001 and `clipping` a peak at or above 32767/32768. An `overflow` flag means lost samples. Ordinary takes retain the WAV for inspection.

## Preview a score pass or bounce

These commands send nothing and create no takes. Replace the names with your [score](score.md), track and new destinations.

```sh
./bin/op1 play SCORE.json --track TRACK_NAME --take NEW_TAKE.wav
./bin/op1 bounce SCORE.json NEW_FOLDER
```

Before sending, stop and disarm tape, disable the sequencer and check volume. Verify the selected sound for `play`. Adding `--send` performs the part and records the requested take. The score plus 250 ms must fit within six minutes. A timed take cannot use `--sync follow`.

Live bounce requires `--op1r84 --send`, a matching firmware identity reply and a six-channel 44.1 kHz OP-1 input. Set KEYS and notes to the chosen channel (default 1) and turn PARAM off or assign it elsewhere. Misrouted slot commands can edit sounds. The controller cannot read those panel settings.

Bounce skips zero-gain parts. Each active part needs notes or pad hits and a slot from 1–8. Bounce selects each slot in turn without sending clock or tape transport. The last slot remains selected. Check raw takes against aligned stems before relying on the default 83 ms trim and one-second tail. A completed run writes `bounce.json` last.

## Split six channels

For an offline split, supply a six-channel 44.1 kHz WAV whose frame count matches the requested duration exactly. This example expects an eight-second file.

```sh
./bin/op1 multitrack NEW_FOLDER --source INPUT.wav --seconds 8
```

Omitting `--source` starts live capture after op1r 84 identity and input checks. Choose MASTER + TRACKS PRE or MASTER + TRACKS POST for the four tape feeds. MASTER alone sends silence on the direct channels. See [USB OUT](controls.md). The command leaves transport alone and writes stereo `master.wav` plus mono `track1.wav` through `track4.wav`.
