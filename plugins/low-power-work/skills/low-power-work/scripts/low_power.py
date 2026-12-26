#!/usr/bin/env python3
"""Cut a Mac's power draw while coding agents keep working, then undo it.

macOS only, standard library only. See `low_power.py --help`.
"""

import argparse
import json
import os
import plistlib
import signal
import subprocess
import sys
from pathlib import Path

STATE_FILE = Path(
    os.environ.get("LOW_POWER_WORK_STATE")
    or Path.home() / ".local/state/low-power-work/state.json"
)
AGENTS = {"claude", "codex"}  # CLI executables; the desktop app is "Claude"
SYNC_APPS = ("Google Drive", "Dropbox", "OneDrive")
DISPLAY_SLEEP_MINUTES = 2
SOURCES = {"Battery Power": "-b", "AC Power": "-c"}
SETTINGS = ("lowpowermode", "displaysleep")


def run(cmd, timeout=60):
    """Return (exit code, stdout). Never raises for a missing or slow command."""
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


# --- state -----------------------------------------------------------------

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except FileNotFoundError:
        return None


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2))
    temporary.replace(STATE_FILE)


# --- processes -------------------------------------------------------------

def processes():
    """Map pid -> (parent pid, start time, executable path)."""
    table = {}
    for line in run(["ps", "-axo", "pid=,ppid=,lstart=,comm="])[1].splitlines():
        parts = line.split(None, 7)
        if len(parts) == 8:
            table[int(parts[0])] = (int(parts[1]), " ".join(parts[2:7]), parts[7])
    return table


def ancestors(table, pid):
    found = set()
    while pid in table and pid not in found:
        found.add(pid)
        pid = table[pid][0]
    return found


def agent_pids(table, skip=()):
    return [
        pid for pid, (_, _, path) in table.items()
        if os.path.basename(path) in AGENTS and pid not in skip
    ]


def with_descendants(table, roots):
    children = {}
    for pid, (parent, _, _) in table.items():
        children.setdefault(parent, []).append(pid)
    found, queue = set(), list(roots)
    while queue:
        pid = queue.pop()
        if pid not in found:
            found.add(pid)
            queue.extend(children.get(pid, []))
    return found


def slow_agents(state):
    """Move agents to background priority, which Apple silicon runs on E cores.

    Processes started later by a slowed agent inherit the priority. The session
    running this script stays at full speed so that it can still answer.
    """
    table = processes()
    own = ancestors(table, os.getpid())
    own_agents = [pid for pid in own if pid in agent_pids(table)]
    protected = own | with_descendants(table, own_agents)
    roots = agent_pids(table, protected)
    # Parents first: a child forked meanwhile then inherits the priority.
    ordered = roots + sorted(with_descendants(table, roots) - set(roots) - protected)
    # Recorded before the change, so that an interrupted run can be undone.
    state["slowed"].update({str(pid): table[pid][1] for pid in ordered})
    save_state(state)
    slowed = sum(
        run(["taskpolicy", "-b", "-p", str(pid)])[0] == 0 for pid in ordered
    )
    return f"agent sessions slowed: {len(roots)}, processes: {slowed}"


def restore_agents(state):
    table = processes()
    # Walk the tree again for children started since, and add recorded processes
    # that lost their parent. The start time guards against a reused pid.
    recorded = {
        int(pid) for pid, started in state["slowed"].items()
        if int(pid) in table and table[int(pid)][1] == started
    }
    targets = with_descendants(table, recorded)
    restored = sum(
        run(["taskpolicy", "-B", "-p", str(pid)])[0] == 0 for pid in sorted(targets)
    )
    return f"{restored} processes back to normal speed"


# --- power settings --------------------------------------------------------

def power_settings():
    """Read the settings this tool changes, per power source."""
    found, source = {}, None
    for line in run(["pmset", "-g", "custom"])[1].splitlines():
        name = line.strip().rstrip(":")
        if name in SOURCES:
            source = found.setdefault(name, {})
        elif source is not None:
            parts = line.split()
            if len(parts) == 2 and parts[0] in SETTINGS and parts[1].isdigit():
                source[parts[0]] = int(parts[1])
    return found


def saving_settings(current):
    """Low Power Mode on, and a display that turns off soon when idle."""
    wanted = {}
    for source, values in current.items():
        wanted[source] = {}
        if "lowpowermode" in values:
            wanted[source]["lowpowermode"] = 1
        if "displaysleep" in values:
            minutes = values["displaysleep"]  # 0 means never
            wanted[source]["displaysleep"] = min(
                minutes or DISPLAY_SLEEP_MINUTES, DISPLAY_SLEEP_MINUTES
            )
    return wanted


def pmset_command(current, wanted):
    """Build one pmset command holding only the differences."""
    command = []
    for source, values in wanted.items():
        changes = [
            part for key, value in values.items()
            if current.get(source, {}).get(key) != value
            for part in (key, str(value))
        ]
        if changes:
            command += [SOURCES[source], *changes]
    return ["/usr/bin/pmset", *command] if command else []


def apply_settings(wanted):
    """Change power settings; macOS shows its own password dialog if needed."""
    command = pmset_command(power_settings(), wanted)
    if not command:
        return True
    if run(["sudo", "-n", *command])[0] != 0:
        # Every word is a fixed name or an integer, so no quoting is needed.
        script = (
            f'do shell script "{" ".join(command)}" with prompt '
            '"low-power-work wants to change the power settings." '
            "with administrator privileges"
        )
        run(["osascript", "-e", script], timeout=100)
    return not pmset_command(power_settings(), wanted)


# --- apps, simulators, sleep -----------------------------------------------

def running_sync_apps(table):
    paths = [path for _, _, path in table.values()]
    return [a for a in SYNC_APPS if any(f"/{a}.app/Contents/MacOS/" in p for p in paths)]


def agents_use_cloud_files(table):
    pids = ",".join(str(pid) for pid in agent_pids(table))
    if not pids:
        return False
    out = run(["lsof", "-a", "-p", pids, "-d", "cwd", "-Fn"])[1]
    return "/Library/CloudStorage/" in out


def quit_sync_apps(state):
    table = processes()
    apps = running_sync_apps(table)
    if not apps:
        return "none running"
    if agents_use_cloud_files(table):
        return "left running, an agent works in a cloud folder"
    closed = [a for a in apps if run(["osascript", "-e", f'quit app "{a}"'])[0] == 0]
    state["apps"] = sorted(set(state["apps"]) | set(closed))
    failed = sorted(set(apps) - set(closed))
    text = f"closed {', '.join(closed)}" if closed else "nothing closed"
    return text + (f"; could not close {', '.join(failed)}" if failed else "")


def booted_simulators():
    # Without developer tools, calling xcrun would pop up an install dialog.
    if run(["xcode-select", "-p"])[0] != 0:
        return []
    code, out = run(["xcrun", "simctl", "list", "devices", "booted", "-j"])
    if code != 0:
        return []
    groups = json.loads(out)["devices"].values()
    return [(d["udid"], d["name"]) for group in groups for d in group]


def shut_down_simulators(state):
    names = [
        name for udid, name in booted_simulators()
        if run(["xcrun", "simctl", "shutdown", udid])[0] == 0
    ]
    state["simulators"] = sorted(set(state["simulators"]) | set(names))
    return f"shut down {', '.join(names)}" if names else "none shut down"


def keeper_alive(state):
    pid = state.get("caffeinate")
    return bool(pid) and run(["ps", "-o", "comm=", "-p", str(pid)])[1].strip().endswith("caffeinate")


def keep_awake(state):
    """Stop idle sleep, so agents continue after the display turns off."""
    if not keeper_alive(state):
        state["caffeinate"] = subprocess.Popen(
            ["/usr/bin/caffeinate", "-i"], start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).pid


# --- measurements ----------------------------------------------------------

def power_reading():
    """Battery state and watts, as far as this Mac reports them."""
    try:
        code, out = run(["ioreg", "-arn", "AppleSmartBattery"])
        battery = plistlib.loads(out.encode())[0] if code == 0 and out else {}
    except (plistlib.InvalidFileException, ValueError, IndexError):
        battery = {}
    telemetry = battery.get("PowerTelemetryData", {})
    load = telemetry.get("SystemLoad")
    supply = telemetry.get("SystemPowerIn")
    return {
        "percent": battery.get("CurrentCapacity"),
        "plugged": battery.get("ExternalConnected"),
        "load": round(load / 1000, 1) if load else None,
        "input": round(supply / 1000, 1) if supply else None,
    }


def describe_power(reading):
    parts = []
    if reading["percent"] is not None:
        source = "plugged in" if reading["plugged"] else "on battery"
        parts.append(f"{source}, battery {reading['percent']}%")
    if reading["load"] is not None:
        parts.append(f"Mac uses {reading['load']} W")
    if reading["plugged"] and reading["input"] is not None:
        parts.append(f"takes {reading['input']} W from the charger")
    return "; ".join(parts) or "not reported by this Mac"


# --- commands --------------------------------------------------------------

def turn_on(args):
    state = load_state()
    if state is None:
        state = {
            "settings": power_settings(), "slowed": {}, "apps": [], "simulators": [],
            "caffeinate": None, "notified": [], "load_before": power_reading()["load"],
        }
    # Saved after each step, so that `off` can undo a run that was cut short.
    save_state(state)
    keep_awake(state)
    save_state(state)
    print("Agents:", "kept at full speed" if args.keep_speed else slow_agents(state))
    save_state(state)
    print("Sync apps:", "kept" if args.keep_apps else quit_sync_apps(state))
    save_state(state)
    print("Simulators:", "kept" if args.keep_simulators else shut_down_simulators(state))
    save_state(state)
    ok = apply_settings(saving_settings(power_settings()))
    print("Power settings:", (
        f"Low Power Mode on, display off after {DISPLAY_SLEEP_MINUTES} idle minutes"
        if ok else "NOT changed, the password was not given"
    ))
    print("Low-power work is ON. Keep the lid open: closing it stops the agents.")
    return 0 if ok else 1


def turn_off(_args):
    state = load_state()
    if state is None:
        print("Low-power work is already off.")
        return 0
    print("Agents:", restore_agents(state))
    state["slowed"] = {}
    failed = [a for a in state["apps"] if run(["open", "-g", "-a", a])[0] != 0]
    print("Sync apps:", f"could not reopen {', '.join(failed)}" if failed
          else f"reopened {', '.join(state['apps'])}" if state["apps"] else "none to reopen")
    state["apps"] = failed
    if keeper_alive(state):
        os.kill(state["caffeinate"], signal.SIGTERM)
    state["caffeinate"] = None
    if state["simulators"]:
        print("Simulators left off:", ", ".join(state["simulators"]))
    if state["notified"]:
        print("Sessions to tell:", " ".join(state["notified"]))
    if not apply_settings(state["settings"]):
        save_state(state)
        print("Power settings: NOT restored, the password was not given. Run `off` again.")
        return 1
    print("Power settings: restored")
    STATE_FILE.unlink()
    print("Low-power work is OFF.")
    return 0


def show_status(_args):
    state = load_state()
    table = processes()
    reading = power_reading()
    print("Low-power work:", "ON" if state else "OFF")
    print("Power:", describe_power(reading))
    if state and state["load_before"] is not None:
        print(f"Before it was turned on: Mac used {state['load_before']} W")
    for source, values in power_settings().items():
        mode = {0: "off", 1: "on"}.get(values.get("lowpowermode"), "unavailable")
        minutes = values.get("displaysleep")
        display = f"display off after {minutes} min" if minutes else "display never turns off"
        print(f"{source}: Low Power Mode {mode}, {display}")
    print("Agent sessions running:", len(agent_pids(table)))
    print("Sync apps running:", ", ".join(running_sync_apps(table)) or "none")
    print("Simulators running:", ", ".join(n for _, n in booted_simulators()) or "none")
    return 0


def remember_notified(args):
    state = load_state()
    if state is None:
        print("Low-power work is off, nothing to remember.")
        return 1
    state["notified"] = sorted(set(state["notified"]) | set(args.sessions))
    save_state(state)
    print("Remembered", len(state["notified"]), "sessions.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    on = commands.add_parser("on", help="save power; run again to include new sessions")
    on.add_argument("--keep-speed", action="store_true", help="do not slow agents down")
    on.add_argument("--keep-apps", action="store_true", help="do not close sync apps")
    on.add_argument("--keep-simulators", action="store_true", help="leave iOS simulators on")
    on.set_defaults(action=turn_on)
    commands.add_parser("off", help="undo everything `on` changed").set_defaults(action=turn_off)
    commands.add_parser("status", help="show power use and mode").set_defaults(action=show_status)
    notified = commands.add_parser("notified", help="remember sessions told to save power")
    notified.add_argument("sessions", nargs="+")
    notified.set_defaults(action=remember_notified)
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        parser.error("this tool supports macOS only")
    return args.action(args)


if __name__ == "__main__":
    sys.exit(main())
