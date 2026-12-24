# Back up and edit original OP-1 tape

Keep the first backup untouched. Choose a new path on the startup disk for each output. The controller reads a mounted instrument for backup and edits local copies only.

## Make a verified copy

Stop and disarm tape. On the panel select **Shift + Album (COM) → T3 DISK** and wait for the volume to mount. MIDI disconnects in disk mode.

```sh
./bin/op1 backup NEW_BACKUP
```

This starts copying immediately. Automatic discovery requires one matching mounted disk with four tracks. To copy an existing backup instead, use `./bin/op1 backup NEW_BACKUP --source BACKUP_ROOT`. Point to the directory containing `tape/` and keep the destination outside it.

Check for a successful result, four track paths and the final `.op1-backup.json` manifest. The controller compares each copy’s SHA-256 with the digest computed while reading the source. It skips hidden entries and empty directories and rejects visible symlinks and nested mounts. This verifies copied bytes only. It cannot recover private device state or prove a restore will work.

A failed attempt can leave a partial directory. Resolve the error and retry with a fresh name. Eject the volume in Finder before leaving DISK mode.

## Inspect the saved tracks

```sh
./bin/op1 tape-map BACKUP_ROOT
./bin/op1 tape-view BACKUP_ROOT NEW_VIEW.svg
./bin/op1 tape-clips BACKUP_ROOT NEW_CLIPS
```

Clip positions come from the saved `tape.db` or recognized embedded `regn` markers. The SVG shows recorded peaks and clip boundaries. Extraction writes all clips as WAV files unless you supply `--clip` with an ID from the map. Missing or unsupported markers can prevent mapping. Keep the original track files even when a map succeeds.

## Edit a local copy

Copy [the edit template](../examples/edit.json) and replace its source paths with your local files. Resolve relative paths from the command’s working directory. The template ends in a stereo mixdown.

```sh
./bin/op1 edit CHANGES.json NEW_MIX.wav
./bin/op1 edit --help
```

Use string track IDs `"1"` through `"4"` in `tracks`. Supply mono or stereo WAV or AIFF files at one sample rate up to 96 kHz. Tracks normally allow up to 360 seconds. The editor also accepts full-length original mono 44.1 kHz PCM16 AIFF tracks of 15,892,480 frames. Positions start at zero in seconds. Adding `bpm` (20–220) changes positions to beats. Selections include `start` and exclude `end`.

List up to 64 entries in `operations`. Each entry names an `op`.

| Operation | Fields and effect |
| --- | --- |
| `copy`, `cut` | Copy the span from `start` to `end` on `track` to the clipboard. Cut also silences that span without shifting later audio. |
| `paste`, `overdub` | Set `track` and `at` to replace or add audio at that position. Channel counts must match. |
| `reverse`, `trim`, `fade` | Use `track`, `start` and `end`. Trim resets the origin. Fade takes linear gains `from` and `to` in 0–4. |
| `loop` | Repeat `track` from `start` to `end` over later audio. The `count` of 2–1024 includes the original. |

Finish with exactly one output operation. Use `export` with a single `track`, `stems` with a new directory for all tracks, or `mixdown` with a `tracks` map of gain and pan settings. Reduce gain if `peak_before_clip` exceeds 1.

These PCM16 exports contain audio only. For local staging with embedded clip boundaries, see `./bin/op1 tape-pack --help`. Hardware reimport and marker recognition remain unverified.

## Compare two exports

On verified op1r 84 an authorized agent can preview `./bin/op1 remote disk --channel K` with the correct KEYS number. Add `--op1r84 --send` only when ready to disconnect MIDI and mount the data volume. Confirm the actual USB mount, copy to a new local directory, eject normally and recheck `status`. Never select an unidentified disk by its label or force an ejection that macOS refuses.

```sh
.venv/bin/python scripts/compare_op1_backups.py BEFORE AFTER
```

Exit 2 means the comparison could not verify both copies. Exit 1 flags protected changes for review. Even on exit 0 check the expected files, tape settings, playhead, loop, clip IDs and changed file list. The original op1r 84 test unit exposed 23 files. Check coverage on your own device.

An engine patch can contain variable preview audio. `pcm_only` means every byte outside the audio payload matched. Check `sample_based` before interpreting that difference. An actual sample change is significant. Preserve both copies and investigate any unexplained difference. Never automatically restore a backup.
