"""Step 10: a fixed list of approved majors; pruning settings are gone (D14)."""

import pytest

import config


def test_default_symbols_are_the_four_approved_majors():
    assert config.SYMBOLS == ["EURUSD", "USDJPY", "GBPUSD", "USDCAD"]
    assert config.APPROVED_PAIRS == ("EURUSD", "USDJPY", "GBPUSD", "USDCAD")


@pytest.mark.parametrize("symbols", [["ALL"], ["EURUSD", "EURGBP"], ["XAUUSD"], ["AUDUSD"]])
def test_unapproved_symbols_are_refused(monkeypatch, symbols):
    monkeypatch.setattr(config, "SYMBOLS", symbols)
    monkeypatch.setattr(config, "MT5_LOGIN", 67322577)
    with pytest.raises(config.ConfigError, match="approved"):
        config.validate_config()


def test_a_narrower_list_is_allowed(monkeypatch):
    monkeypatch.setattr(config, "SYMBOLS", ["EURUSD", "USDJPY"])
    monkeypatch.setattr(config, "MT5_LOGIN", 67322577)
    config.validate_config()


def test_pruning_settings_are_gone():
    assert not [k for k in vars(config) if k.startswith("PRUNE_")]
