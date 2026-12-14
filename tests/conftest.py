"""
Test setup shared by every test.

Three guarantees, set up before any project module is imported:

1. No test can reach a real MT5 terminal. `MetaTrader5` is replaced in
   sys.modules by a fake with the real constant values (copied from
   MetaTrader5 5.0.5640) and functions that raise unless a test patches them.
   This also lets the tests run where the Windows-only package is missing.
2. No test writes to the real logs/. LOG_DIR points at a temporary folder.
3. `config` is always loaded from config.example.py, so the tests don't depend
   on, or read the overrides in, the local gitignored config.py.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

# ── 2. Isolated log directory (env var beats .env and the default) ──────
_TMP_LOGS = Path(tempfile.mkdtemp(prefix="brave_test_logs_"))
os.environ["LOG_DIR"] = str(_TMP_LOGS)
# The fake account below (login 12345678) is the configured account (D35).
os.environ["MT5_LOGIN"] = "12345678"

# ── 1. Fake MetaTrader5 ─────────────────────────────────────────────────
MT5_CONSTANTS = {
    "ACCOUNT_TRADE_MODE_DEMO": 0,
    "ACCOUNT_TRADE_MODE_CONTEST": 1,
    "ACCOUNT_TRADE_MODE_REAL": 2,
    "TRADE_RETCODE_REQUOTE": 10004,
    "TRADE_RETCODE_PRICE_CHANGED": 10020,
    "TRADE_RETCODE_PRICE_OFF": 10021,
    "TRADE_RETCODE_TIMEOUT": 10012,
    "TRADE_RETCODE_CONNECTION": 10031,
    "TRADE_RETCODE_DONE": 10009,
    "TRADE_RETCODE_INVALID_FILL": 10030,
    "TIMEFRAME_M1": 1,
    "TIMEFRAME_M5": 5,
    "TIMEFRAME_M15": 15,
    "TIMEFRAME_H1": 16385,
    "SYMBOL_TRADE_MODE_FULL": 4,
    "ORDER_TYPE_BUY": 0,
    "ORDER_TYPE_SELL": 1,
    "TRADE_ACTION_DEAL": 1,
    "ORDER_FILLING_FOK": 0,
    "ORDER_FILLING_IOC": 1,
    "ORDER_FILLING_RETURN": 2,
    "ORDER_TIME_GTC": 0,
    "ORDER_TIME_DAY": 1,
    "ORDER_TYPE_BUY_LIMIT": 2,
    "ORDER_TYPE_SELL_LIMIT": 3,
    "TRADE_ACTION_PENDING": 5,
    "TRADE_ACTION_REMOVE": 8,
    "SYMBOL_CALC_MODE_FOREX": 0,
    "SYMBOL_CALC_MODE_FOREX_NO_LEVERAGE": 5,
    "DEAL_ENTRY_IN": 0,
    "DEAL_ENTRY_OUT": 1,
    "DEAL_ENTRY_OUT_BY": 3,
    "DEAL_REASON_SL": 4,
    "DEAL_REASON_TP": 5,
    "DEAL_REASON_SO": 6,
}

MT5_FUNCTIONS = (
    "initialize", "login", "shutdown", "last_error", "account_info", "terminal_info",
    "symbol_info", "symbol_info_tick", "symbol_select", "symbols_get",
    "copy_rates_from_pos", "positions_get", "orders_get", "order_send",
    "history_deals_get",
)


def _unpatched(name: str):
    def fn(*args, **kwargs):
        raise AssertionError(f"test called mt5.{name}() without patching it")
    return fn


fake_mt5 = types.ModuleType("MetaTrader5")
fake_mt5.__version__ = "fake"
for _name, _value in MT5_CONSTANTS.items():
    setattr(fake_mt5, _name, _value)
for _name in MT5_FUNCTIONS:
    setattr(fake_mt5, _name, _unpatched(_name))
sys.modules["MetaTrader5"] = fake_mt5

# ── 3. config from the committed template ───────────────────────────────
_spec = importlib.util.spec_from_file_location("config", ROOT / "config.example.py")
_config = importlib.util.module_from_spec(_spec)
sys.modules["config"] = _config
_spec.loader.exec_module(_config)

sys.path.insert(0, str(SRC))


# ── Fixtures ────────────────────────────────────────────────────────────
@pytest.fixture
def mt5(monkeypatch):
    """The fake MetaTrader5 module; patch functions on it per test."""
    for name in MT5_FUNCTIONS:
        monkeypatch.setattr(fake_mt5, name, _unpatched(name))
    return fake_mt5


@pytest.fixture
def control_path(tmp_path):
    return tmp_path / "control.json"


def make_account(mode: int = 0, **overrides):
    """An mt5.account_info()-shaped object. mode: 0 demo, 1 contest, 2 real."""
    fields = dict(login=12345678, trade_mode=mode, balance=1000.0, equity=1000.0,
                  profit=0.0, trade_allowed=True)
    fields.update(overrides)
    return types.SimpleNamespace(**fields)
