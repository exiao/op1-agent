#!/bin/zsh
# Guided initial setup for one original OP-1. No channel changes or automatic retry.
set -eu
umask 077
cd "${0:A:h}"
cat <<'GUIDE'
OP-1  /  Enable MIDI feedback

Only continue on the original OP-1 running op1r 84. Stop tape and disarm
tape, Album and MIDI recording. Close MIDI forwarding and keep volume low.

Let pending edits finish first. Any key can save a recent sound change.
Open Shift + Album (COM), then T1 for OP-1. Hold Shift to read the settings.
Leave KEYS and PARAM alone. If KEYS says OP use the MIDI CH number.
If FEEDBACK is already on, close this window. No change is needed.

Release Shift. Stay on COM > OP-1 with all controls released.
The controller will send one Shift + orange turn over USB. FEEDBACK persists.
A wrong page or channel can edit a preset, move the tape head or start
sequencer slots. Press Return to cancel if unsure.

Type the displayed KEYS and PARAM channels, separated by a space.
For example, 1 16 means KEYS 1 and PARAM 16. Use 1 OFF if PARAM is off.
With PARAM off you must tap Help once after the turn for verification.
GUIDE

if [[ ! -t 0 ]]; then
  print -u2 'Open this file in Terminal for an interactive panel check.'
  exit 1
fi
read -r 'reply?Verified channels (Return cancels) > ' || exit 0
[[ -n "$reply" ]] || exit 0
pattern='^(0?[1-9]|1[0-6]) +(0?[1-9]|1[0-6]|OFF)$'
if [[ ! "${(U)reply}" =~ $pattern ]]; then
  print -u2 'Expected two channel numbers from 1 through 16, or the second set to OFF. Nothing sent.'
  exit 1
fi
keys_ch=$match[1]
param_ch=$match[2]
args=(--channel "$keys_ch")
if [[ "$param_ch" == OFF ]]; then
  args+=(--param-off)
else
  if (( 10#$keys_ch == 10#$param_ch )); then
    print -u2 'KEYS and PARAM overlap. Keep them separate. Nothing sent.'
    exit 1
  fi
  args+=(--param-channel "$param_ch")
fi
print 'Confirm COM > OP-1 is still open, FEEDBACK is off, controls are released,'
print 'all recording is disarmed, and no edits are pending.'
read -r 'ready?Type ENABLE to confirm, or press Return to cancel > ' || exit 0
[[ "$ready" == ENABLE ]] || exit 0
mkdir -p sessions
take=$(mktemp -d "$PWD/sessions/feedback.XXXXXXXX")
print "Saving the result under $take"
if ! "$PWD/bin/op1" feedback-enable "${args[@]}" --op1r84 --confirmed-com --send >"$take/report.json" 2> >(tee "$take/result.log" >&2); then
  print -u2 'Feedback is unverified. Check the panel and release Shift if needed. Do not retry blindly.'
  exit 1
fi
"$PWD/.venv/bin/python" -I - "$take/report.json" <<'PYTHON'
import json,sys
with open(sys.argv[1]) as f:
    r=json.load(f)
if not r["feedback_verified"]:
    sys.exit("Unverified. Check the OP-1 display.")
if r["parameter_burst"]:
    print("Verified MIDI feedback with",len(r["observed"]["last_parameters"]),"parameter readings on channel",r["param_channel_assumed"])
else:
    print("Verified feedback from physical Help on KEYS",r["keys_channel_assumed"],"without a PARAM check.")
print("Check that Shift is released. No tape, preset, firmware or channel change was requested.")
print("Local report",sys.argv[1])
PYTHON
