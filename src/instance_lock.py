"""
instance_lock.py — one bot per account.

On 2026-12-16 a bot that had printed "Bot shut down cleanly" stayed alive (its
Firebase listener thread kept the process running) and went on handling the
app's STOP/START next to the new bot; both wrote control.json. This lock makes
a second bot on the same account refuse to start while the first process
exists, whatever state that process is in.

The lock is an OS file lock on logs/accounts/<login>/bot.lock, held for the
life of the process and released by the OS when the process ends (also on a
crash), so a stale lock file never blocks a restart.
"""

from __future__ import annotations

import os
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


def acquire(path: Path):
    """Lock `path` for this process; raise AlreadyRunning if another process holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+", encoding="utf-8")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        holder = read_holder(f)
        f.close()
        raise AlreadyRunning(
            f"Another Brave bot is already running for this account (process {holder}). "
            f"Close it first — if its terminal says 'shut down', close that terminal window.")
    # The pid goes after the locked first byte, so other processes can read it
    f.seek(0)
    f.truncate()
    f.write(f" {os.getpid()}")
    f.flush()
    return f


def read_holder(f) -> str:
    """The pid written after the locked first byte (that byte itself can't be read on Windows)."""
    try:
        f.seek(1)
        return f.read().strip() or "unknown"
    except OSError:
        return "unknown"


def release(handle) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        handle.close()
    except (OSError, ValueError):
        pass
