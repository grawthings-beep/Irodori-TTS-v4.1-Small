"""Stop only this checkout's selected Python UI on Linux, preserving all files."""

import argparse
import os
import signal
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def matches(cwd, args, service):
    if Path(cwd) != ROOT or not args:
        return False
    executable = Path(args[0]).name
    if service == "drama" and executable == "bash" and len(args) > 1:
        return args[1] in (
            "scripts/runpod_drama_start.sh",
            str(ROOT / "scripts/runpod_drama_start.sh"),
        )
    if not executable.startswith("python"):
        return False
    if service == "irodori":
        return len(args) > 1 and args[1] in ("voice_clone_app.py", str(ROOT / "voice_clone_app.py"))
    return len(args) > 2 and args[1:3] == ["-m", "drama.app"]


def process_state(item):
    # The parenthesized comm field can contain spaces and closing parentheses.
    fields = (item / "stat").read_text().rsplit(")", 1)[1].split()
    return fields[0], int(fields[1]), fields[19]  # state, parent PID, start tick


def descendants(roots, parents):
    ordered = list(roots)
    seen = set(roots)
    for parent in ordered:
        for pid, ppid in parents.items():
            if ppid == parent and pid not in seen:
                ordered.append(pid)
                seen.add(pid)
    return ordered


def stop(service):
    if not Path("/proc/self").exists():
        raise RuntimeError("Run this command in the Linux Pod terminal.")
    roots, states = [], {}
    for item in Path("/proc").iterdir():
        if not item.name.isdigit():
            continue
        try:
            pid = int(item.name)
            states[pid] = process_state(item)
            cwd = (item / "cwd").resolve(strict=True)
            args = (item / "cmdline").read_bytes().decode().rstrip("\0").split("\0")
            if matches(cwd, args, service):
                roots.append(pid)
        except (OSError, UnicodeError):
            continue
    stopped = {}
    for pid in reversed(descendants(roots, {pid: state[1] for pid, state in states.items()})):
        item = Path("/proc") / str(pid)
        try:
            if process_state(item)[2] == states[pid][2]:
                os.kill(pid, signal.SIGTERM)
                stopped[item] = states[pid][2]
        except OSError:
            pass
    deadline = time.monotonic() + 15
    while stopped and time.monotonic() < deadline:
        for item, started in list(stopped.items()):
            try:
                state, _, current_start = process_state(item)
                if state == "Z" or current_start != started:
                    stopped.pop(item)
            except OSError:
                stopped.pop(item)
        if stopped:
            time.sleep(0.2)
    if stopped:
        raise RuntimeError("UI did not stop. Check its log before restarting.")
    print(
        f"{service}: stopped, or already stopped. Saved and partial download files were preserved."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=["irodori", "drama"])
    stop(parser.parse_args().service)
