"""
config.py — Brave configuration (non-secret defaults + .env loader).

Copy this file to config.py in the project root:

    Copy-Item config.example.py config.py

config.py is gitignored; this template is committed and must never hold a real
value. Secrets (API keys, USER_ID, Firebase URL) belong in .env — see .env.example.

Resolution order for every setting:

    environment variable  >  .env  >  default in this file

.env is read by the small loader below (no python-dotenv dependency) and never
overwrites a variable that is already set in the real environment.

validate_config() runs at bot startup. It raises ConfigError for values that
would make trading unsafe and returns a list of warnings for everything else.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


class ConfigError(Exception):
    """A configuration value that makes trading unsafe. The bot refuses to start."""


# ── .env loader ───────────────────────────────────────────────────────
_DOTENV_KEYS: set[str] = set()   # keys whose value came from .env, not the real environment
_PARSE_ERRORS: list[str] = []    # bad values found at import; raised by validate_config()


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    """Load KEY=VALUE lines from .env without overriding the real environment."""
    if not path.is_file():
        return
    for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            _PARSE_ERRORS.append(f".env line {lineno}: expected KEY=VALUE")
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value[:1] in ("'", '"') and value.endswith(value[0]) and len(value) >= 2:
            value = value[1:-1]                      # quoted: keep the contents verbatim
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip() # unquoted: drop an inline comment
        if key and key not in os.environ:
            os.environ[key] = value
            _DOTENV_KEYS.add(key)


load_dotenv()


# ── Typed readers ─────────────────────────────────────────────────────
def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip() or default


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        _PARSE_ERRORS.append(f"{name}={raw!r} is not a whole number")
        return default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        _PARSE_ERRORS.append(f"{name}={raw!r} is not a number")
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    _PARSE_ERRORS.append(f"{name}={raw!r} is not true/false")
    return default


def _list(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return list(default)
    return [s.strip().upper() for s in raw.split(",") if s.strip()]


def _path(name: str, default: str) -> str:
    """Paths are anchored to the project root, never to the current directory."""
    p = Path(_str(name, default))
    return str(p if p.is_absolute() else PROJECT_ROOT / p)


# ── API keys (secrets — set in .env) ──────────────────────────────────
# Finnhub supplies headlines for the app's News screen only. There is no AI
# in v1 (D24): headlines never gate a trade.
FINNHUB_API_KEY  = _str("FINNHUB_API_KEY")

# ── Firebase ──────────────────────────────────────────────────────────
FIREBASE_DATABASE_URL = _str("FIREBASE_DATABASE_URL")
FIREBASE_CREDENTIALS  = _path("FIREBASE_CREDENTIALS", "serviceAccountKey.json")
USER_ID               = _str("USER_ID")

# ── Broker ────────────────────────────────────────────────────────────
# Login and server are only the defaults offered at the startup prompt.
# The password is never stored: the bot prompts for it at every start.
# MT5_PASSWORD is read only for unattended runs and should come from a real
# environment variable / service secret, not from .env.
MT5_LOGIN    = _int("MT5_LOGIN", 0)
MT5_SERVER   = _str("MT5_SERVER")
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")

# ── Trading ───────────────────────────────────────────────────────────
# There is no MANUAL mode: every signal that passes the news blackout and the
# risk checks is executed. DEMO accounts only (safety.py).
#
# SYMBOLS=ALL trades every forex pair the MT5 account offers; pair pruning
# (below) then narrows it to what performs. A comma list restricts the universe.
SYMBOLS               = _list("SYMBOLS", ["ALL"])
LOT_SIZE              = _float("LOT_SIZE", 0.01)             # absolute ceiling per order
# One position (or pending order) per pair is fixed by D32 — guardrails.MAX_POSITIONS_PER_PAIR
MAX_OPEN_TOTAL        = _int("MAX_OPEN_TOTAL", 5)            # across all symbols — caps correlated exposure
RISK_PER_TRADE_PCT    = _float("RISK_PER_TRADE_PCT", 0.005)  # 0.5% of balance (D16)

# ── Guardrails (D16) — see src/guardrails.py ──────────────────────────
DAILY_LOSS_LIMIT_PCT  = _float("DAILY_LOSS_LIMIT_PCT", 0.03)  # of equity at the UTC day's start
MAX_DRAWDOWN_PCT      = _float("MAX_DRAWDOWN_PCT", 0.10)      # from peak equity → halt the version
MAX_TRADES_PER_HOUR   = _int("MAX_TRADES_PER_HOUR", 6)        # rolling 60 minutes
LOSS_STREAK_LIMIT     = _int("LOSS_STREAK_LIMIT", 4)          # losses in a row → pause
LOSS_STREAK_PAUSE_MIN = _int("LOSS_STREAK_PAUSE_MIN", 60)     # length of that pause
MAX_SPREAD_PIPS       = _float("MAX_SPREAD_PIPS", 1.5)        # at signal and again at send
MIN_TP_SPREAD_RATIO   = _float("MIN_TP_SPREAD_RATIO", 4.0)    # TP distance >= 4x the spread
PAIR_COOLDOWN_MIN     = _int("PAIR_COOLDOWN_MIN", 15)         # D32: no new entry on a pair for 15 min after one

# ── Observe-only (default ON until strategy v1 exists) ────────────────
# Runs everything (publishing, exits, order management) but calls no strategy
# and sends no new orders. The 1.0-baseline strategy must never trade on the
# ECN account: the bot refuses to start there with OBSERVE_ONLY=false.
OBSERVE_ONLY          = _bool("OBSERVE_ONLY", True)

# ── Pair pruning ──────────────────────────────────────────────────────
# After PRUNE_MIN_TRADES closed trades a pair is disabled if its mean R per
# trade or its profit factor is below these. Re-enable: python src/bot.py --enable SYMBOL
PRUNE_MIN_TRADES        = _int("PRUNE_MIN_TRADES", 30)
PRUNE_MIN_EXPECTANCY_R  = _float("PRUNE_MIN_EXPECTANCY_R", 0.0)
PRUNE_MIN_PROFIT_FACTOR = _float("PRUNE_MIN_PROFIT_FACTOR", 1.0)

# ── Logging ───────────────────────────────────────────────────────────
# D35: one folder per account, so a second account can never mix its files
# with this one. MT5_LOGIN is required (validate_config); the bot refuses to
# run if MT5 reports a different account (safety.require_demo).
LOG_ROOT = _path("LOG_DIR", "logs")
LOG_DIR = str(Path(LOG_ROOT) / "accounts" / (str(MT5_LOGIN) if MT5_LOGIN > 0 else "unset"))


# ── Validation ────────────────────────────────────────────────────────
def validate_config() -> list[str]:
    """
    Raise ConfigError on values that make trading unsafe; return warnings otherwise.
    """
    errors = list(_PARSE_ERRORS)

    if MT5_LOGIN <= 0:
        errors.append("MT5_LOGIN must be set: it names the account's log folder and Firebase path (D35)")
    if not SYMBOLS:
        errors.append("SYMBOLS is empty")
    if not 0 < LOT_SIZE <= 1.0:
        errors.append(f"LOT_SIZE={LOT_SIZE} must be > 0 and <= 1.0")
    if MAX_OPEN_TOTAL < 1:
        errors.append(f"MAX_OPEN_TOTAL={MAX_OPEN_TOTAL} must be at least 1")
    if PRUNE_MIN_TRADES < 1:
        errors.append(f"PRUNE_MIN_TRADES={PRUNE_MIN_TRADES} must be at least 1")
    if not 0 < RISK_PER_TRADE_PCT <= 0.05:
        errors.append(f"RISK_PER_TRADE_PCT={RISK_PER_TRADE_PCT} must be > 0 and <= 0.05 (5%)")
    if not 0 < DAILY_LOSS_LIMIT_PCT <= 0.20:
        errors.append(f"DAILY_LOSS_LIMIT_PCT={DAILY_LOSS_LIMIT_PCT} must be > 0 and <= 0.20 (20%)")
    if not 0 < MAX_DRAWDOWN_PCT <= 0.50:
        errors.append(f"MAX_DRAWDOWN_PCT={MAX_DRAWDOWN_PCT} must be > 0 and <= 0.50 (50%)")
    if MAX_TRADES_PER_HOUR < 1:
        errors.append(f"MAX_TRADES_PER_HOUR={MAX_TRADES_PER_HOUR} must be at least 1")
    if LOSS_STREAK_LIMIT < 1:
        errors.append(f"LOSS_STREAK_LIMIT={LOSS_STREAK_LIMIT} must be at least 1")
    if LOSS_STREAK_PAUSE_MIN < 1:
        errors.append(f"LOSS_STREAK_PAUSE_MIN={LOSS_STREAK_PAUSE_MIN} must be at least 1")
    if not MAX_SPREAD_PIPS > 0:
        errors.append(f"MAX_SPREAD_PIPS={MAX_SPREAD_PIPS} must be > 0")
    if PAIR_COOLDOWN_MIN < 0:
        errors.append(f"PAIR_COOLDOWN_MIN={PAIR_COOLDOWN_MIN} must be 0 or more")
    if MIN_TP_SPREAD_RATIO < 1:
        errors.append(f"MIN_TP_SPREAD_RATIO={MIN_TP_SPREAD_RATIO} must be at least 1")

    if errors:
        raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(errors))

    warnings: list[str] = []
    if not FINNHUB_API_KEY:
        warnings.append("FINNHUB_API_KEY not set — no headlines for the app (trading is unaffected)")
    if not USER_ID:
        warnings.append("USER_ID not set — Firebase paths will not match the mobile app")
    if not FIREBASE_DATABASE_URL or "your-project" in FIREBASE_DATABASE_URL:
        warnings.append("FIREBASE_DATABASE_URL not set to a real database")
    if not os.path.isfile(FIREBASE_CREDENTIALS):
        warnings.append(f"Firebase credentials file not found: {FIREBASE_CREDENTIALS}")
    if "MT5_PASSWORD" in _DOTENV_KEYS:
        warnings.append("MT5_PASSWORD is set in .env — remove it; use the prompt or a real env var")
    if PRUNE_MIN_TRADES < 20:
        warnings.append(f"PRUNE_MIN_TRADES={PRUNE_MIN_TRADES} — very few trades to judge a pair on; "
                        "expect pairs to be dropped on noise")
    return warnings
