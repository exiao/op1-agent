# OP-1 Agent

Control an **original Teenage Engineering OP-1** from a Mac with a local command-line tool, a Codex skill or an optional MCP server. Follow its MIDI clock, play an existing score, capture USB audio, back up the device and work on local copies of the tape.

The hands-free controls were tested on an original OP-1 with **op1r 84**. Once the instrument is set up, the controller can check the MIDI route, refresh feedback, change USB OUT and test tempo and track mute without asking for another button press. [What the hardware actually returned](docs/verified.md).

**Can the OP-1 hear the Mac?** On one original OP-1, the same USB excerpt matched both master channels only while monitoring was on. The FM input also responded when selected. See the [input verification guide](docs/input-verification.md) and [measured comparison](docs/input-example.json). The two live checks preview by default and save no incoming audio.

## Install on macOS

Use Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). With Homebrew, run `brew install uv` if needed. The optional photo reader and its tests use Apple’s Command Line Tools. Installation was checked on Apple silicon with Python 3.12 and 3.13.

```sh
git clone https://github.com/exiao/op1-agent.git
cd op1-agent
./install.sh
./bin/op1 --help
```

The installer creates a local Python 3.12 environment from [uv.lock](uv.lock), prepares local work directories and links the CLI to `~/.local/bin/op1` and [the skill](skill/op1/SKILL.md) to `${CODEX_HOME:-$HOME/.codex}/skills/op1`. It leaves existing installations in place if they conflict. Keep the checkout at its installed path. Use `./bin/op1` or `~/.local/bin/op1` if your shell cannot find `op1`.

The installer does not connect to a device, update firmware, install global Python packages or edit your shell profile. For a checkout without any symlinks, run `uv sync --frozen --python 3.12` and `mkdir -p sessions research`, then use `./bin/op1`.

## Try it

From a fresh Codex session, invoke **$op1**. A useful first request is “Check my original OP-1’s connection, build, clock and available audio inputs. Don’t play anything or change settings.”

The first two commands below need no instrument. The last two query one connected original OP-1 in its normal mode.

```sh
./bin/op1 plugins tape --kind fx
./bin/op1 note C4
./bin/op1 status
./bin/op1 firmware --plugins
```

The note command shows the MIDI packets without playing them. A result with `sent: true` records transmission. Look for returned data or a matching recording before claiming that the device responded.

| Setup | What you can do |
| --- | --- |
| No device | Validate scores, inspect or prepare samples, edit local tape files and compare backups. |
| Original OP-1 with stock firmware | Use MIDI and disk backups. USB audio needs a compatible build. Select sounds on the instrument. |
| Original OP-1 with op1r 84 | Add panel control, feedback, the hands-free checks and up to six simultaneous USB input channels. |
| OP-1 Field or other builds | The op1r 84 panel profile is unsupported. Do not assume that the mappings transfer. |

## Before any live operation

**Preserve the device first.** Stop and disarm Tape, Album and MIDI SEQ. Disable the onboard sequencer for direct notes. Keep listening volume low, let edits settle and disconnect MIDI forwarding. USB feedback cannot show all these conditions. The controller has separate permissions for playback, moving the tape and editing sounds. Opening a page can commit pending edits.

- [Connect, set up the channels and use hands-free controls](docs/controls.md). The first setup still needs the instrument. Avoid overlapping KEYS and PARAM channels.
- [Back up and inspect tape](docs/tape.md). Editing and restoring are separate. Work on copies. The ordinary disk does not export everything in private sequencer storage.
- [Validate an existing score](docs/score.md) and [capture takes or separate USB tracks](docs/capture.md).
- [Prepare local patches and samples](docs/patch.md). The optional [factory importer](docs/factory.md) uses the owner’s local stock image.
- [Look up the original controls](skill/op1/references/original-guide.md). The [official guide](https://teenage.engineering/guides/op-1/original) and [community firmware project](https://github.com/pcppcp/op1r) are the primary references.

## Optional MCP server

Run `./bin/op1 mcp` as a local stdio process from a trusted client. Configure the client with the absolute path to `bin/op1` and the argument `mcp`. The Codex skill uses the CLI directly and does not need a server. MCP file operations stay in the checkout’s `sessions/` directory. The camera and the hands-free commands are CLI-only. Only grant hardware tools to a trusted agent.

## Check the installation

```sh
.venv/bin/python -m pytest -q
.venv/bin/ruff check op1 scripts tests skill
.venv/bin/ruff format --check op1 scripts tests skill
```

The automated suite runs offline with simulated hardware. See [measured results and limits](docs/verified.md) for separate on-device tests. Preserve your own `sessions/`, `research/` and backups before moving or removing the checkout. To uninstall, remove only the two symlinks created by this installer after verifying their targets.

This is an independent community tool. No manufacturer affiliation, firmware image, factory audio, personal recording, credentials or device backup is included.

## License

The original controller, skill and documentation are licensed under the [Apache License 2.0](LICENSE). Third-party dependencies and firmware retain their respective licenses.
