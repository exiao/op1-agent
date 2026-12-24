# Original OP-1 controls

This is a working map of [Teenage Engineering’s original OP-1 guide v2.2](https://teenage.engineering/guides/op-1/original). It covers the factory instrument. The Field and the community op1r extensions have different features. Treat each gesture below as a **panel operation** unless the USB notes explicitly say otherwise. T1–T4 are the keys under the display. Sound 1–8 are a different bank. Four encoder values are given **blue, green, white, orange**.

## [Quick start](https://teenage.engineering/guides/op-1/original/quick-guide)

For a new part, choose Synth or Drum, tap a sound slot and audition keys. Use a local USB capture when preserving the tape. If a tape recording is intended, choose the track and position before arming, stop at the end and audition through Mixer. The [printed overlay guide](https://assets.teenage.engineering/_img/6001817854fd930004c9a0cc_original.pdf) shows the same basic path.

## [1 · Hardware](https://teenage.engineering/guides/op-1/original/hardware-overview)

- **1.1** The right switch powers up toward the player. Saved state persists, including edits. More samples can extend startup.
- **1.2** Mini USB charges the battery. Help displays charge on the level LEDs.
- **1.3** Mini USB carries MIDI, data and, on supported firmware, audio. Black 3.5 mm is headphones or line out. Red is the audio input. Shift + Mic opens source and input settings. Mixer T4 and the volume knob affect different stages.

The guide’s [front matter](https://teenage.engineering/guides/op-1/original) also covers the packaging, overlay, cable, credits, product warnings, warranty and radio compliance. Use 5 V USB power and avoid phantom power on the audio jacks. Keep the unit stable and dry. Isolate a cabling problem before blaming a patch.

## [2 · Layout](https://teenage.engineering/guides/op-1/original/layout)

Locate the speaker, volume, Help, Tempo, four mode keys, edit and transport cluster, Shift, screen, soft keys, encoders, input, Album/COM, slots, sequencer, keyboard, onboard mic and level LEDs. Follow the active screen color to the corresponding knob. The arrows can mean transport, octave or step navigation.

## [3 · Keyboard](https://teenage.engineering/guides/op-1/original/musical-keyboard)

- **3.1** Play in Synth or Drum. Hold Help with a note to see its identity. If silent, check mode and the signal path before raising volume.
- **3.2** The arrows move octave in instrument modes. Test an actual pitch. A sampler's root tuning changes what you hear.

## [4 · Main modes](https://teenage.engineering/guides/op-1/original/main-modes)

- **4.1** Synth and Drum make sound. Tape records and edits audio. Mixer shapes the stereo result.
- **4.2** Shift + Synth or Drum recalls the saved sound and can discard edits. Shift + Tape enters erase. Shift + Mixer displays routing.
- **4.3** Check the screen before pressing numbered keys. A waveform, drum slice, reels or mixer levels imply different targets. Never guess at a tape command when looking for a preset.

## [5 · Synth](https://teenage.engineering/guides/op-1/original/synthesizer-mode)

- **5.1** One of eight slots holds engine, amplitude, effect and modulation settings. Choose T1, T2, T3 or T4 to work on that part.
- **5.2** Shift + T1 replaces only the engine. Blue selects it, T1 confirms. Compare a pluck and a sustained engine under the same envelope. See §18.1 for controls.
- **5.3** T2 maps attack, decay, sustain and release in color order. A slow attack delays a perceived downbeat. A long release can erase a composed rest.
- **5.4** Shift on T2 sets poly, mono, legato or unison and glide. Confirm poly before recording voicings. A tied monophonic line may need a different gate than a plucked one.
- **5.5** T3 opens the effect. Press again to switch its state. Shift + T3 browses effects.
- **5.6** T4 does the same for LFOs. Verify the destination and audible depth. One encoder click may leave the displayed parameter unchanged.
- **5.7** Shift + Sound 1–8 browses complete presets. Blue chooses an engine family, green a preset. This also changes the other modules.
- **5.8** Holding a slot for about five seconds saves a dated snapshot. Instrument Lift and Tape Drop can encode a sound on tape. Only an intact, isolated data take can restore it. Keep monitoring down around data takes and avoid creating one during music work.
- **5.9** Look under synth or drum, user and snapshot. Back up before disk edits. Use short simple names of at most ten characters for hardware transfer. An engine AIF may carry an audio preview and settings. The PCM alone does not recreate the engine.

## [6 · Drum](https://teenage.engineering/guides/op-1/original/drum-mode)

- **6.1** Eight kits use T1 engine, T2 dynamic envelope, T3 effect and T4 LFO. Select the actual pad before editing.
- **6.2** Drum samples share up to 12 seconds across 24 slices. The synth sampler pitches a source of up to six seconds.
- **6.3** Drum sampler controls pitch, start, end and playback behavior. With Shift they control reverse, fine start, fine end and level. Check one-shot, play-through and looping by ear. Hold a source key with Lift and the destination with Drop to duplicate a mapping for tuning or reversing.
- **6.4** Shape initial, middle and tail levels with the first three colors. Orange moves the affected region. Keep the front of a snare distinct from a hat.
- **6.5** For a kit, prepare short AIF audio and check each slice locally. Treat copying to a device as a separate write.
- **6.6** Keep kicks, alternate kicks, backbeats, rims, claps, hats, cymbals, percussion and bass notes in consistent places when switching kits. A silent slice can mute one voice. Audition the actual layout before using pad numbers.
- **6.7** DBox synthesizes percussion. Pitch, waveform and envelope address the first oscillator, or the second with Shift. Orange changes cross-modulation, Shift + orange the filter. A held slot saves a snapshot.

## [7 · Sequencers](https://teenage.engineering/guides/op-1/original/sequencers)

- **7.1** Sequencers retain notes. Tape retains audio. Synth and Drum have separate sequencer memories and only one plays at once. Although the introduction says four, the detailed guide and §18.3 describe six types.
- **7.2** Shift + Sequencer opens the selector, blue browses and Sequencer exits. A plain press toggles the selected machine. Avoid a blind toggle.

| Sections | Use | Controls and performance |
| --- | --- | --- |
| **7.3, 7.4** | Endless, up to 128 steps | Hold Shift while entering notes. Right alone with Shift adds a rest, or extends a held note. Shift + left removes the last note. C plays the written pitch. Other keys transpose. The knobs set subdivision, swing, pattern and hold. Shift gives crank, pattern rotation on white and forward, reverse or random on orange. |
| **7.5, 7.6** | Pattern, 16-step grid | Shift + note writes. Blue or arrows move, Shift + blue erases. Green swings or rotates with Shift. White sets length or moves the window with Shift. Orange holds or changes direction with Shift. Try forward, reverse or cycle. Edit live in Hold, use Shift + arrow to detach the cursor. Transpose from another performance page. |
| **7.7, 7.8** | Tombola, irregular echoes | Drop notes in. Set spin and direction, gravity, opening and mass. Harder collisions sound louder. Open the shape to release notes. Shift + blue gives manual rotation. Record an interesting answer once and choose its return. |
| **7.9, 7.10** | Finger, two patterns up to 32 steps each | White keys choose phrases. Shift + notes writes. Use cursor, swing, length and hold. Shift + blue erases. Shift + orange selects Join for a second layer, Replace for a handoff or Fill In for a temporary variation. Test the handoff before the take. |
| **7.11, 7.12** | Sketch, drawn contours | Blue and green draw. White and orange reposition without drawing. Keys set height. Shift gives backward erase, speed division, grid and run or stop. A physical shake can erase the drawing. |
| **7.13, 7.14** | Arpeggio, distribute a held chord | Set rate including triplets, trigger mode, trigger mask and hold. Modes are None, Once, Each, All and Trig. Trig anchors the first note. Shift gives gate of 1–64 ticks, added intervals, pause versus skip, and swing. Types add an upper octave, octave neighbors, +7/+9/−5, or +2/+4/+5/+7/+9. A pause consumes time. A skip changes the cycle. |

Neutral swing is 50%. Keep a common subdivision and decide which part supplies swing. Do not add a second swing transformation to a line that already has displaced attacks.

## [8 · Tape](https://teenage.engineering/guides/op-1/original/tape-mode)

- **8.1** Four audio tracks, six minutes at normal speed, 44.1 kHz and 16-bit. T1–T4 choose the destination. In Tape and Mixer, Sound keys become tricks.
- **8.2, 8.3** Verify track, free region, position and level before REC + Play. Stop ends capture. Recording on an occupied take overdubs. Do not use an existing take as a trial area.
- **8.4, 8.5, 8.6** Arrows wind the tape. Stop + left goes home, Stop + right finds the final take. Shift + Play reverses. The Reverse trick works during playback.
- **8.7** Orange sets input level for recording and affects played instruments. Shift gives smaller steps.
- **8.8** Blue scrubs. Shift + blue slides a take until a neighbor blocks it. Center the selected take at the head. Lift removes it into memory. Drop places it and advances the head. For a copy, restore the lifted source before more drops. Split cuts, Shift + Split joins the nearest adjacent take. Loop points bound region lifts. Shift + Lift affects all four tracks.
- **8.9** An all-track lift can feed a sampler. A preset dump is encoded data and needs an exact, isolated round trip. Safer here is a bounce from local copies.
- **8.10, 8.11** White adjusts speed, Shift + white steps through ratios. Changing speed changes pitch and timing. Shift + REC arms stationary tape for manual motion with blue or crank. The ear input can print the whole output to a track. Watch levels and avoid a feedback path.
- **8.12** Keys 1, 2 and 3 set in, out and loop. Shift + 3 loops the take. Keys 4, 5 and 6 give break, reverse and tempo-locked chop. Keys 7 and 8 hold two mixer memories. Hold a memo while changing a mixer page parameter to store it. Recall momentarily, or hold both to blend.
- **8.13** Shift + Tape is the erase path. Completing the four-key confirmation destroys the tape. Keep this out of performance macros.
- **8.14** Disk backup preserves the four separate track files. Use Album or USB main L/R to keep mix effects. On this op1r build preserve tape.db as well.
- **8.15** Beat Match shows bar marks. At sixteenths, 16 steps span four beats. Shift + arrow jumps bars while stopped or moves the loop during looped playback. Green adjusts loop end, Shift + green loop start.

## [9 · Mixer](https://teenage.engineering/guides/op-1/original/mixer)

- **9.1, 9.2** The mixer feeds master EQ, effect and output. Shift + Mixer traces the signal path and flags critical zeros.
- **9.3** T1 knobs balance tracks 1–4 over 0–99. Shift pans them. Center bass and check the sum in mono.
- **9.4** T2 handles lows, mids, highs and overall EQ amount. Compare with a clean bypass.
- **9.5** T3 selects or toggles the stereo master effect. Shift + T3 opens its browser.
- **9.6** T4 has left, right, drive and release. Shift links output adjustments on blue or green. Match listening levels before choosing drive. Long release can pull down the next hit.

## [10 · Time and sync](https://teenage.engineering/guides/op-1/original/tempo)

- **10.1** The master pulse governs sequencers and synced LFOs. Its relation to tape depends on the mode.
- **10.2, 10.3** Set BPM with blue, Shift + blue for fine changes or tap Tempo repeatedly. Orange sets metronome pitch or disables it at minimum. The click runs with playback.
- **10.4** Free separates tape speed and tempo. It ignores incoming sync and sends none.
- **10.5** Beat Match makes the OP-1 master, links tape speed to tempo and sends clock. White moves the linked speed. Use the bar marks for variations.
- **10.6** Sync follows incoming USB clock and falls back to internal time without it. Tape speed remains independent. Arrows nudge by one clock pulse. Use MIDI timing clock here. Do not infer timecode support from the terminology.
- **10.7, 10.8** PO sync sends click left and music right on the analog jack. Master or follower depends on the link color. Pocket Operator SY4 is the guide example. Shift + green in PO mode changes to double-rate sixteenth sync. Keep that click out of the stereo master.

## [11 · Help](https://teenage.engineering/guides/op-1/original/help)

- **11.1** Help shows mode and sound. Hold it with a key for its function or note.
- **11.2** Shift + Help opens Tools. The colors set month/year, date, hour and minute. op1r adds pages here.
- **11.3** Help uses the VU LEDs as a charge gauge. The guide describes a full discharge and recharge for meter recalibration. This is maintenance, never a step during a take or update.

## [12 · Inputs](https://teenage.engineering/guides/op-1/original/recording-external-sources)

- **12.1** Shift + Mic selects line, onboard mic, FM, USB or internal output resampling. The first use may prompt for FM activation.
- **12.2, 12.3** In a sampler the input key is for sampling. Tape and Mixer use it for monitoring. Confirm the source before enabling it. USB master capture hears everything being monitored.
- **12.4** For voice, choose the synth sampler, select mic with blue, set white threshold and orange gain, hold a key to sample and release to finish. Do this only for intended mic recordings.
- **12.5** For radio slices, use a sample kit, select FM with blue and tune with green. A press on green scans. Set threshold and gain, sample while holding a key, then trim and audition. An antenna or cable in the input jack can improve reception.
- **12.6** USB into the instrument requires the computer to send to OP-1 and OP-1 to monitor USB. Pick a free tape location only for an intended write. This is the opposite direction from recording USB output on the Mac.
- **12.7** An external mic needs its own power and a line-level signal. Check the line indicator, input gain, monitoring, track and recording gain. Disable monitoring when done.

## [13 · Album and COM](https://teenage.engineering/guides/op-1/original/song-rendering-and-connectivity)

- **13.1** Album captures the master, including live playing, tricks, EQ, effects and drive. Each of two sides holds six minutes. Recording again replaces that side. Back it up first. Start Album recording with T1, perform, return to Album to stop.
- **13.2, 13.3** Shift + Album opens COM. T1 returns to normal mode. Notes default to channel 1. On the OP-1 page Shift + blue changes MIDI channel. Check op1r’s separate KEYS and PARAM channels.
- **13.4** T2 switches to a controller. Shift + encoders configures arrow and knob behavior. Shift + green changes the controller channel.
- **13.5** T3 DISK exposes files and interrupts MIDI. Copy, hash and eject. Restore is a separate replacement operation.
- **13.6** T4 OPT toggles USB charging with blue to diagnose ground noise. A powered-down or depleted unit can still charge.
- **13.7** The native sequencer can transmit MIDI to other instruments even in normal mode. Avoid routing the same input back to itself.
- **13.8, 13.9** The documented Live control-surface script uses CTRL mode with both MIDI ports. Synth plays, Drum launches clips and scenes, Tape edits host position and loops, Mixer selects tracks. The knobs address volume, pan and two sends. Help and Tempo handle tap and click. T keys select banks. Trick keys handle punch, loop, overdub, mute, solo and arm. Sequencer returns to arrangement. Lift, Drop and Split change browser, session and detail views. Check script compatibility before relying on these assignments.
- **13.10** Reason’s documented surface uses auto-detection in CTRL. Transport, playing, octave, tempo, loop, click, patch selection, modes and sampling target Reason. Knob functions depend on the selected device. Neither DAW map describes inbound instrument control.

## [14 · Shift](https://teenage.engineering/guides/op-1/original/shift-key)

- **14.1, 14.2** Shift changes the target of many keys. A soft key usually edits one module. A sound key browses a whole preset.
- **14.3** Verify recall, signal view or erase behavior for the chosen main mode before combining it with Shift.
- **14.4** Arrows with Shift bend a synth or move a bar or loop on tape.
- **14.5** Shift sometimes gives precision, as in slice endpoints or tape level. It can instead switch the target, as with pad volume or loop start.

## [15 · LFOs](https://teenage.engineering/guides/op-1/original/lfo)

- **15.1** Shift + T4, blue to browse, T4 to confirm. Inspect the destination page to see which parameter moves. Dim colors denote secondary controls.
- **15.2** Element uses motion, external audio, synth envelope or level. Select input, depth, destination and parameter. Set external sources separately.
- **15.3** Random affects a group of parameters. Use amount, rate, destination and envelope slope. Avoid it on the timing reference if it masks attacks.
- **15.4** Tremolo has rate, pitch depth, amplitude depth and envelope. Negative depths invert the motion. Shift + orange selects sine, saw, exponential, square or blip.
- **15.5** Value changes one target with rate, amount, module and parameter. Try a slow, shallow filter movement.
- **15.6** MIDI maps up to four incoming CC lanes. Configure each destination. The Mac score supports CC1–4. op1r parameter CCs are separate.
- **15.7, 15.8** Crank uses hand motion, amount and destination. Endless and Tombola also support crank. Bend selects a target on blue and green, depth on white and movement on orange. Shift + orange reverses its direction.
- **15.9, 15.10** A numbered clock indicates tempo lock, a hand free rate. An F after a destination means continuous phase across notes. Rate and retrigger are separate decisions.

## [16 · Sound exercises](https://teenage.engineering/guides/op-1/original/exercises)

- **16.1, 16.2** Start with an isolated voice and compare against a known clean path. The exercise baseline uses centered tracks around 80, clean EQ, effect off, master 99, no drive or release and sequencer off. Preserve an existing mix. Never reset the device to get that baseline.
- **16.3** Model rotor noise from high-register Digital with a sloped envelope. Shape noise with Punch, then drive its frequency with Value. Tune rate and depth by ear.
- **16.4** For chirps, use a nearly sinusoidal high FM tone, short attack and decay, low sustain, a tail, mono glide, bright Spring, light Tremolo and irregular Tombola notes.

## [17 · TE-BOOT](https://teenage.engineering/guides/op-1/original/te-boot)

- **17.1, 17.2** TE-BOOT loads firmware and offers maintenance. Entering it requires a physical boot with COM held and USB disconnected. Leave it alone during music production.
- **17.3, 17.4** Option 1 is the firmware transfer and eject workflow. Option 2 tests hardware. Follow the device prompts and official manufacturer documentation only for requested maintenance.
- **17.5, 17.6** Reset removes user content. Format also requires firmware reinstallation. Neither is a remedy for a silent instrument or a failed recording.

## [18 · Reference](https://teenage.engineering/guides/op-1/original/reference)

**18.1 · Engines**. The controls below follow the four knob colors. Audition the result against the same phrase.

| Engine | Blue | Green | White | Orange |
| --- | --- | --- | --- | --- |
| Cluster | wave count | wave envelope | spread | unitor |
| Digital | waveshape | octave | detune/ring | digital character |
| String | tension | impulse decay | detune | impulse type |
| Pulse | filter | amplitude | second pulse | modulation |
| FM | depth | frequency | topology | detune |
| Phase | phase shift | distortion | filter | tilt |
| Dr Wave | wave and length | filter | phase | chorus |
| Synth sampler | start | loop in | loop out | end |
| Drum sampler | pitch | in | out | playback mode |
| DBox | pitch | shape | envelope | cross-mod |
| DSynth | envelope blend | waveform | envelope | cross-mod |
| Voltage | ampere modulation | induction waveshaper | phase filter | voltage detune |
| DNA | filter | wave number | wave modifier | noise |

Shift on the synth sampler changes direction, fine loop markers and gain. DSynth exposes a second frequency, shape, envelope and cutoff. See §6 for the drum alternates.

**18.2 · Effects**. Shift provides finer adjustments. Use the instrument insert for one part or stereo master for the full mix.

| Effect | Use | Four controls |
| --- | --- | --- |
| Delay | rhythmic answer | size, speed, regeneration, mix |
| Grid | plate-like space | X size, Y size, Z feedback, mix |
| Nitro | resonant filtering | first cutoff, frequency tracking, resonance, second cutoff |
| Phone | narrow and distort a reply | tone, phonic, baud, telematic |
| Punch | contour the attack and low-pass response | cutoff, punch, rounds, power |
| Spring | short or long ambience | tone, turns, damping, send |
| CWO | pitch-shifting repeats | frequency, delay, feedback, sideband |

**18.3 · Sequence lookup**. For a 16-step beat use Pattern, two 32-step phrases use Finger, transposed note chains use Endless, collisions use Tombola, contours use Sketch, and distributed chord triggers use Arpeggio. See §7 for the secondary controls.

## Where the Mac fits

See the [hardware evidence](../../../docs/verified.md) for the USB behavior measured on one original OP-1. For tasks on the Mac see [controls](../../../docs/controls.md), [audio capture](../../../docs/capture.md), [sample files](../../../docs/patch.md) and [offline tape edits](../../../docs/tape.md).
