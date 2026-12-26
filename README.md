# Low-Power Work

A plugin for Claude Code and Codex that cuts a Mac's power draw while your agent sessions keep working. Made for blackouts, power stations and low batteries. One command turns it on, another puts everything back.

macOS only. The slowdown of agents to efficiency cores needs Apple silicon.

## What it does

`on` saves your current settings, then:

| Step | How it is undone |
|---|---|
| Turns on Low Power Mode, on battery and when plugged in | Your previous setting returns |
| Turns the display off after 2 idle minutes | Your previous setting returns |
| Runs other agent sessions, and everything they start, on efficiency cores | Normal speed returns |
| Closes Google Drive, Dropbox and OneDrive | The ones it closed reopen |
| Shuts down booted iOS simulators | Start them yourself when needed |
| Prevents idle sleep, so agents continue with the display off | Normal sleep returns |

The skill also asks sessions that are working to run heavy checks one at a time, where the agent has tools for messaging other sessions.

Agents get slower. Keep the lid open: closing it puts the Mac to sleep and stops them.

## Install in Claude Code

```
/plugin marketplace add micklymchuk/low-power-work
/plugin install low-power-work@low-power-work
```

Start a new session and say "low-power-work on", or run `/low-power-work:low-power-work on`.

## Install in Codex

```sh
codex plugin marketplace add micklymchuk/low-power-work
codex plugin add low-power-work@low-power-work
```

Then invoke `$low-power-work` in a new chat.

## Use without an agent

Needs Python 3.9+, which comes with Apple's Command Line Tools.

```sh
python3 plugins/low-power-work/skills/low-power-work/scripts/low_power.py on
python3 plugins/low-power-work/skills/low-power-work/scripts/low_power.py status
python3 plugins/low-power-work/skills/low-power-work/scripts/low_power.py off
```

`on` accepts `--keep-speed`, `--keep-apps` and `--keep-simulators`.

## Good to know

- **Password:** macOS asks for an administrator password to change power settings. It goes into the system dialog; the tool never sees it. If you cancel, the other steps still apply.
- **Automation:** macOS may ask once for permission to close a sync app.
- **New sessions:** sessions started after `on` run at full speed. Run `on` again to include them.
- **Cloud folders:** sync apps stay open if an agent works inside a cloud folder.
- **Privacy:** everything runs locally and nothing is sent anywhere. The saved state is in `~/.local/state/low-power-work/state.json`.

## Development

```sh
python3 -m unittest discover -s tests -v
```

The tests use a fake system and change nothing on your Mac.

## License

MIT. See [LICENSE](LICENSE).
