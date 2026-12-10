"""Demo-only guard: only ACCOUNT_TRADE_MODE_DEMO may trade."""

import pytest

import safety
from conftest import make_account
from safety import LiveAccountError, account_mode, is_demo, require_demo


def test_demo_account_is_accepted():
    account = make_account(mode=0)
    assert is_demo(account)
    assert account_mode(account) == "DEMO"
    require_demo(account)  # does not raise


@pytest.mark.parametrize("mode, name", [(1, "CONTEST"), (2, "REAL")])
def test_non_demo_accounts_are_refused(mode, name):
    account = make_account(mode=mode)
    assert not is_demo(account)
    assert account_mode(account) == name
    with pytest.raises(LiveAccountError, match=name):
        require_demo(account)


def test_unknown_trade_mode_is_refused():
    account = make_account(mode=99)
    assert account_mode(account) == "UNKNOWN"
    with pytest.raises(LiveAccountError):
        require_demo(account)


def test_no_account_info_is_refused():
    assert not is_demo(None)
    with pytest.raises(LiveAccountError):
        require_demo(None)


def test_missing_demo_constant_fails_closed(monkeypatch):
    # If the MT5 package ever lacks the constant, nothing may count as demo —
    # in particular trade_mode 0 must not be assumed to mean DEMO.
    monkeypatch.delattr(safety.mt5, "ACCOUNT_TRADE_MODE_DEMO")
    with pytest.raises(LiveAccountError):
        require_demo(make_account(mode=0))
