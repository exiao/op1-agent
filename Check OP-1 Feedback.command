#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
mkdir -p sessions
take=$(mktemp -d "$PWD/sessions/feedback.XXXXXXXX")
cat <<'GUIDE'

OP-1 feedback check   ·   Read only

This check sends a version query and listens for controls. It never plays notes,
starts tape, opens a camera, or changes any settings itself.

Once you see Ready, open Shift + COM on the original OP-1 and select T1 (OP-1).
Hold Shift. Leave green KEYS CH at OP (if the MIDI channel is 1) or 1.
Set white PARAM CH to 16. Turn orange FEEDBACK off and then on.
Release Shift promptly. These MIDI settings stay on the instrument.
No sound or recording is required. The check closes after 90 seconds or a match.

GUIDE
"$PWD/bin/op1" observe --seconds "${1:-90}" --until-paired --channel 1 --param-channel 16 --out "$take/events.jsonl" >"$take/report.json"
"$PWD/.venv/bin/python" -I - "$take/report.json" <<'PY'
import json,sys
with open(sys.argv[1]) as f:r=json.load(f)
print('Received',len(r['last_parameters']),'distinct parameters.')
hints=r['routing_hints']
if hints['check_channels']:
    print('Check channel settings. Possible KEYS',hints['keys_candidates'],'and PARAM',hints['parameter_candidates'])
if hints['overlap']:
    print('Channel overlap detected. Keep KEYS and PARAM separate before any sends.')
readback=r['readback']
if r.get('channel_evidence'):
    print('Verified the feedback burst on PARAM 16 and Shift release on KEYS 1.')
elif not hints['check_channels'] and readback['last_mixer_burst_seconds'] is not None:
    print('Received all four pan and mute values on PARAM 16.')
    if readback['last_shift_release_seconds'] is not None:
        print('Shift release arrived on KEYS 1 outside the short timing window for edits.')
    else:
        print('No Shift release observed on KEYS 1.')
else:
    print('The expected burst and Shift release did not arrive together. Pairing is unconfirmed.')
print('Local report',sys.argv[1])
print('A later parameter write needs a fresh burst on that connection.')
PY
