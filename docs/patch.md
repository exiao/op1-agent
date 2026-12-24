# Prepare an original OP-1 patch

Use your own local audio and a new output filename. These commands write and inspect files on the computer. They leave hardware slots unchanged.

## Convert a recording

```sh
./bin/op1 patch INPUT.wav NEW_PATCH.aif --kind synth
./bin/op1 inspect NEW_PATCH.aif
./bin/op1 patch --help
```

`patch` uses the entire input. Supply mono or stereo WAV, AIFF or FLAC at 44.1 or 48 kHz. The filename stem becomes the patch name. Use 1–31 printable ASCII characters and an `.aif` or `.aiff` extension.

| Required kind | Maximum duration | Slices |
| --- | --- | --- |
| `synth` | 6 seconds | One. The builder uses a fixed root pitch without pitch detection. |
| `drum` | 12 seconds | `--slices` accepts 1–24, default 1. Pads cycle through the evenly divided slices. |

Each slice needs at least 16 output frames. The converter averages stereo channels, resamples 48 kHz input and writes mono 44.1 kHz PCM16 with OP-1 metadata. Opposite phases can cancel during downmix. Peaks outside the output range clip. The converter leaves silence in place and applies no automatic normalization.

## Select an excerpt

Use `radio --source` for a local recording or a track from a [tape backup](tape.md). The command below reads only the supplied file. Start defaults to zero seconds. Duration is required and must fit both the source and the selected sampler.

```sh
./bin/op1 radio NEW_KIT.aif --kind drum --source INPUT.wav --start 2 --seconds 6 --slices 12
./bin/op1 inspect NEW_KIT.aif
./bin/op1 radio --help
```

**`radio --live` starts recording immediately.** Live input replaces both `--source` and `--start`. Stop and disarm tape, select and tune FM on the panel, then check monitoring at low volume before capture. The command records the [selected input](capture.md). It cannot identify a station or isolate FM from the mix. USB main capture has been checked on op1r 84. Live FM routing remains unverified.

## Inspect and edit a copy

```sh
./bin/op1 voice INPUT.aif
./bin/op1 vary INPUT.aif EDITS.json NEW_VARIANT.aif
./bin/op1 inspect NEW_VARIANT.aif
```

Use the fields and ranges reported by `voice` to prepare the edits object. `vary` checks the written copy. `inspect` reads supported patch metadata and reports sample ranges with exclusive ends. Check `sample_based` before using a patch for [local rendering](score.md). Engine presets store placeholder audio.

`sounds --all` and `preset` require a separately imported factory bank. Its entries describe factory defaults. Check the panel for current slot contents. A successful file inspection cannot verify hardware import or playback. Keep a [verified backup](tape.md) before making device changes.
