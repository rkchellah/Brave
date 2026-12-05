"""
credentials.py — broker credentials entered at startup, optionally remembered.

MT5 authenticates with the real password, so it cannot be kept hashed: a hash
is one-way and mt5.login() would have nothing to send. By default the password
is typed into the terminal with echo off, held in memory for the life of the
process, and never logged.

Saved session (opt-in, Windows only): after the prompt the operator may choose
to remember the credentials for MT5_SESSION_HOURS (default 12) so a Ctrl+C and
restart does not ask again. The session is encrypted with Windows DPAPI, which
binds it to the current Windows user account — another user, or a copy of the
file on another machine, cannot decrypt it. It lives outside the repo in
%LOCALAPPDATA%\\Brave\\mt5_session.bin, expires on its own, is deleted when a
login with it fails, and can be cleared with `python src/bot.py --logout`.
Set MT5_SESSION_HOURS=0 to disable saving entirely.

What *is* hashed is the fingerprint: a salted SHA-256 of the password, printed
as 12 hex characters. It lets the operator confirm they typed the same password
as the previous run without the password itself appearing on screen or in the
log, and it is short and salted with login+server, so it is not a crackable
hash of the secret.

Resolution order used by the bot:
    1. MT5_LOGIN / MT5_PASSWORD / MT5_SERVER environment variables (all three)
       — for unattended/service runs where no terminal exists.
    2. Saved session, if one exists and has not expired.
    3. Interactive prompt, when stdin is a terminal.
    4. Caller's fallback (local configuration) — fails closed without a password.
"""

import ctypes
import getpass
import hashlib
import json
import os
import sys
import time
from pathlib import Path

MT5Credentials = tuple[int, str, str, str]  # (login, password, server, source)


def password_fingerprint(login: int, server: str, password: str) -> str:
    """Short salted digest of a password — safe to log, not reversible."""
    salt = f"{login}|{server.strip().lower()}|".encode("utf-8")
    return hashlib.sha256(salt + password.encode("utf-8")).hexdigest()[:12]


def env_credentials() -> MT5Credentials | None:
    """Credentials from the environment, or None unless all three are set."""
    raw_login = os.getenv("MT5_LOGIN", "").strip()
    password  = os.getenv("MT5_PASSWORD", "")
    server    = os.getenv("MT5_SERVER", "").strip()

    if not (raw_login and password and server):
        return None

    try:
        login = int(raw_login)
    except ValueError:
        return None
    if login <= 0:
        return None

    return login, password, server, "environment"


def can_prompt() -> bool:
    """True when there is a real terminal to read a hidden password from."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        return False


def prompt_credentials(
    default_login: int = 0,
    default_server: str = "",
    max_attempts: int = 3,
) -> MT5Credentials:
    """
    Ask for broker login, server and password on the terminal.

    Login and server are echoed and may be defaulted with Enter; the password
    is read with echo off and is never defaulted. If saved sessions are enabled
    the operator is then offered to remember them. Raises RuntimeError if the
    user cannot supply usable values within max_attempts.
    """
    hours = session_hours()

    print()
    print("=" * 60)
    print(" Broker credentials")
    print("=" * 60)

    login = _prompt_login(default_login, max_attempts)
    server = _prompt_server(default_server, max_attempts)
    password = _prompt_password(max_attempts)

    print(f" Password fingerprint: {password_fingerprint(login, server, password)}")

    if hours > 0 and session_supported():
        answer = input(f" Remember on this PC for {_fmt_hours(hours)}? [Y/n]: ").strip().lower()
        if answer in ("", "y", "yes"):
            if save_session(login, password, server, hours):
                print(f" Saved — no prompt until {_fmt_time(time.time() + hours * 3600)}.")
                print(" Clear it any time with: python src/bot.py --logout")
            else:
                print(" ! Could not save the session — you will be asked next run.")

    print("=" * 60)
    print()

    return login, password, server, "terminal prompt"


# ── Saved session (Windows DPAPI) ──────────────────────────────────────
# Encryption is delegated to Windows so no key ever lives in this repo or on
# disk next to the ciphertext: DPAPI derives it from the user's logon secret.

SESSION_SOURCE = "saved session"
_DEFAULT_SESSION_HOURS = 12.0
_ENTROPY = b"Brave/mt5_session/v1"   # binds the blob to this app, not a secret
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def session_hours() -> float:
    """Session lifetime from MT5_SESSION_HOURS; 0 or negative disables saving."""
    raw = os.getenv("MT5_SESSION_HOURS", "").strip()
    if not raw:
        return _DEFAULT_SESSION_HOURS
    try:
        return max(0.0, float(raw))
    except ValueError:
        return _DEFAULT_SESSION_HOURS


def session_supported() -> bool:
    return sys.platform == "win32"


def session_path() -> Path:
    base = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Brave" / "mt5_session.bin"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_buf = ctypes.create_string_buffer(data, len(data))
    ent_buf = ctypes.create_string_buffer(_ENTROPY, len(_ENTROPY))
    blob_in = _DataBlob(len(data), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    blob_ent = _DataBlob(len(_ENTROPY), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()

    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(
        ctypes.byref(blob_in), None, ctypes.byref(blob_ent),
        None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI call failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def save_session(login: int, password: str, server: str, hours: float) -> bool:
    """Encrypt and write the session. Returns False on any failure."""
    if not session_supported() or hours <= 0:
        return False
    payload = json.dumps({
        "login": login,
        "password": password,
        "server": server,
        "expires_at": time.time() + hours * 3600,
    }).encode("utf-8")
    try:
        path = session_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(_dpapi(payload, protect=True))
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def load_session() -> tuple[MT5Credentials, float] | None:
    """
    The saved credentials and their expiry time, or None.

    Expired, unreadable or tampered sessions are deleted so they cannot linger.
    """
    if not session_supported() or session_hours() <= 0:
        return None
    path = session_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(_dpapi(path.read_bytes(), protect=False).decode("utf-8"))
        login = int(data["login"])
        password = str(data["password"])
        server = str(data["server"])
        expires_at = float(data["expires_at"])
    except Exception:
        clear_session()
        return None
    if expires_at <= time.time() or login <= 0 or not password or not server:
        clear_session()
        return None
    return (login, password, server, SESSION_SOURCE), expires_at


def clear_session() -> bool:
    """Delete the saved session. Returns True if one existed."""
    try:
        session_path().unlink()
        return True
    except FileNotFoundError:
        return False
    except Exception:
        return False


def _fmt_hours(hours: float) -> str:
    return f"{hours:g} hour" + ("" if hours == 1 else "s")


def _fmt_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _prompt_login(default_login: int, max_attempts: int) -> int:
    suffix = f" [{default_login}]" if default_login > 0 else ""
    for _ in range(max_attempts):
        raw = input(f" MT5 login{suffix}: ").strip()
        if not raw and default_login > 0:
            return default_login
        try:
            login = int(raw)
        except ValueError:
            print(" ! Login must be a number.")
            continue
        if login <= 0:
            print(" ! Login must be greater than zero.")
            continue
        return login
    raise RuntimeError("No valid MT5 login entered")


def _prompt_server(default_server: str, max_attempts: int) -> str:
    suffix = f" [{default_server}]" if default_server else ""
    for _ in range(max_attempts):
        raw = input(f" MT5 server{suffix}: ").strip()
        if not raw:
            raw = default_server
        if raw:
            return raw
        print(" ! Server cannot be empty.")
    raise RuntimeError("No MT5 server entered")


def _prompt_password(max_attempts: int) -> str:
    for _ in range(max_attempts):
        password = getpass.getpass(" MT5 password (hidden): ")
        if password:
            return password
        print(" ! Password cannot be empty.")
    raise RuntimeError("No MT5 password entered")
