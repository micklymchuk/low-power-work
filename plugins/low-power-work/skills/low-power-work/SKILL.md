---
name: low-power-work
description: Use when the user wants a Mac to draw less power while Claude Code or Codex sessions keep working, or wants to undo that. Typical cases are a blackout, a power station such as EcoFlow, a low battery or travel. Triggers on "low-power-work on", "low-power-work off", "save power", "save battery", "I'm on EcoFlow", "power is back", in any language. macOS only.
---

# Low-power work

Agents keep working, the Mac draws less power, and `off` puts everything back. The bundled script does the work. Answer in the user's language.

| The user wants | Run from this skill's directory |
|---|---|
| Save power | `python3 scripts/low_power.py on` |
| Back to normal | `python3 scripts/low_power.py off` |
| See the current state and watts | `python3 scripts/low_power.py status` |

With no argument, run `status` and ask which way to switch. `Low-power work: ON/OFF` in its output is this tool's mode. The `Low Power Mode` lines are the macOS setting, which can be on by itself.

`on` turns on Low Power Mode, turns the display off after 2 idle minutes, moves the other agent sessions to efficiency cores, closes Google Drive, Dropbox and OneDrive, shuts down all iOS simulators and prevents idle sleep. `off` undoes all of it except the simulators.

## On

1. Run `status`. If you can list other sessions, note which are working now, leaving out this one.
2. Pick flags:
   - `--keep-simulators` leaves every simulator on. Use it when simulators are running and a session is using one, or when you cannot tell.
   - `--keep-speed` leaves agents at full speed. Use it when a session is measuring performance.
   - `--keep-apps` leaves sync apps open. Use it when the user needs file sync.
3. Tell the user what will change and that macOS may show a password dialog. Then run `on` with a 180-second timeout. The user types the password into that dialog, never into the chat.
4. Send each working session this message. Skip this step if you have no tool for messaging sessions, and tell the user if a message fails.

   > The Mac is on limited power, at the user's request. Finish the check you are running now. After that keep working, but run heavy checks (browsers, simulators, full test suites, builds) once at the end of a stage, one at a time, and close what they start. Do not skip checks. I will tell you when power is back.

   Then run `python3 scripts/low_power.py notified <id>...` with the same ids you used to send the messages, so that `off` can list them.
5. Run `status` again and report the watts before and after. One reading is a snapshot that moves with the load, so do not call the difference an exact saving.
6. Tell the user:
   - Closing the lid puts the Mac to sleep and stops the agents.
   - The agents also need the internet, so the router needs power too.
   - If the Mac is plugged in, it also charges its battery from the power station. Unplugging it stops that draw until the battery runs low.

Sessions started later run at full speed until `on` is run again. Running it twice is safe: the original settings stay saved.

## Off

1. Mention the password dialog, then run `off` with a 180-second timeout.
2. If it prints `Sessions to tell`, send those sessions: "Power is back. Work as usual, heavy checks included."
3. Report what was restored, and name the simulators it lists as left off.

## If the password was not given

Everything else in the command still applied, so continue with the remaining steps. Say that the power settings did not change and offer to run the same command again with the same flags. After a declined `off`, the original settings stay saved in `~/.local/state/low-power-work/state.json`; do not delete that file while the mode is on.
