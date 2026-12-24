# Validate a score

Run these commands from the repository root with your own JSON file and track name. These examples work offline. Use `-` in place of the score path to read JSON from standard input.

```sh
./bin/op1 plan SCORE.json
./bin/op1 play SCORE.json --track TRACK_NAME
./bin/op1 play --help
```

`plan` checks the score and lists the passes. It cannot confirm sample availability or what is loaded on the instrument. `play` previews one pass unless you add `--send`. A score with multiple tracks requires `--track`.

## JSON fields

Supply `bpm` (20–220), `bars` (1–256 whole bars) and a `tracks` array of one to four parts. The meter is 4/4 and the total duration cannot exceed six minutes. Each track needs a unique `name`, a `kind` of `synth` or `drum`, and at least one note, pad hit or control event.

| Track field | Meaning |
| --- | --- |
| `loop` | Length in beats, defaulting to the whole score. Repeats stop at the score end. |
| `notes` | Rows of `[startBeat, pitch, durationBeats, velocity]`. Beats start at zero. Velocity is optional and defaults to 90 within 1–127. |
| `pads` | Drum grid keyed by pad numbers as strings. Use 16 steps per bar of the loop. Spaces and vertical bars are ignored. |
| `swing` | 50–75, default 50. Delays alternate grid steps and leaves explicit notes unchanged. |
| `controls` | Rows of `[beat, name, value]`. Use `cc1` through `cc4` with 0–127 or `pitch` with −8192 to 8191. |
| `gain`, `pan` | Mix gain from 0 to 4 and pan from −1 to 1. Defaults are 1 and 0. |

Synth pitches accept note names or MIDI numbers. Drum pitches use pad numbers 1–24. An array groups simultaneous pitches. End each note within the loop and release it by the next start of the same pitch. In a pad grid, `X` accents, `x` hits, `o` plays softly and `.` or `-` rests.

## Choose the output

- **MIDI** — `./bin/op1 export SCORE.json NEW.mid` writes a type 1 file with one channel per part. To import a single note track, use `./bin/op1 from-midi INPUT.mid --kind synth --out NEW.json`. The 1-based `--index` defaults to the first track containing notes. Multiple tempos require a fixed `--bpm`. Import drops controllers and program changes.
- **Local audio** — `./bin/op1 render SCORE.json NEW_FOLDER` writes a stereo mix, mono AIFF stems, score, MIDI and report. Set each track’s `sample` to a matching [sample patch](patch.md) relative to the working directory. For rendering, using `sound` or omitting both fields requires a separately imported factory bank. Never set both `sample` and `sound`. The renderer omits hardware effects and MIDI modulation.
- **Hardware** — `play` uses the current panel sound. A `slot` from 1–8 is a cue for the player. [Bounce](capture.md) selects slots automatically on op1r 84. Verify the panel before sending. Playback defaults to local timing on channel 1. With `--sync send`, adding `--transport` can start armed tape when sent.
