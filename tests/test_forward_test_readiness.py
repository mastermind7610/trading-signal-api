"""The readiness check consumes only supplied local evidence."""

import json
import math
import os
import subprocess
from copy import deepcopy
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from pipeline.daily import run_daily
from pipeline.mongo_repository import entry_to_document
from pipeline.repository import InMemoryLedgerRepository
from routes.ledger import _entry_fields
from scripts import forward_test_readiness
from scripts.forward_test_readiness import SYMBOLS, main, validate
from services.costs import CostConfig


@pytest.fixture
def evidence():
    config = {
        "account_currency": "USD", "instrument_currency": "USD",
        "starting_equity_usd": 1000, "commission_per_order_usd": 0,
        "commission_per_share_usd": 0, "commission_minimum_usd": 0,
        "commission_maximum_usd": None, "half_spread_bps": 0,
        "slippage_volatility_multiplier": 0, "slippage_reference_notional_usd": 1000,
        "fx_spread_bps": None,
    }
    symbols = {}
    for symbol in SYMBOLS:
        symbols[symbol] = {
            "instrument_currency": "USD",
            "new_account": True,
            "opening_state": {"equity": 1000, "cash": 1000, "position_value": 0, "shares": 0},
            "bars": [{"date": "2026-12-31", "open": 10, "close": 10},
                     {"date": "2027-01-04", "open": 10, "close": 11}],
            "ledger": [{"symbol": symbol, "trade_date": "2027-01-04",
                        "signal_date": "2026-12-31", "signal": "HOLD", "confidence": 0.5,
                        "prev_close": 10, "open_price": 10, "close_price": 11, "day": {
                "cost_model": "components_v1", "component_mode_started": True,
                "return_currency": "USD", "fill_volatility": None,
                "daily_return": 0, "equity": 1000, "position_before": 0,
                "position_after": 0, "cash": 1000, "position_value": 0, "shares": 0,
                "traded_pct": 0, "cost_pct": 0, "traded": False, "fill_side": None,
                "fill_notional_usd": 0, "commission_usd": 0, "bid_ask_spread_usd": 0,
                "slippage_usd": 0, "fx_conversion_usd": 0, "total_cost_usd": 0,
                "cost_config": deepcopy(config),
            }}],
        }
    return {"cost_config": config, "expected_sessions": ["2027-01-04"],
            "sessions_through": "2027-01-04", "previous_session": "2026-12-31",
            "symbols": symbols}


def check(data, as_of=date(2027, 1, 4)):
    return validate(data, as_of, integrity=lambda: ("PASS", "test integrity"))


def messages(result):
    return "\n".join(message for _, message in result[1])


def test_complete_synthetic_evidence_passes(evidence):
    assert check(evidence)[0] == "PASS"


@pytest.mark.parametrize("field, value", [
    ("equity", 700), ("daily_return", 0.20), ("cash", 400), ("position_after", 0.9),
    ("shares", 1), ("position_value", 1), ("traded_pct", 0.1), ("cost_pct", 0.1),
])
def test_finite_but_inconsistent_balances_fail(evidence, field, value):
    evidence["symbols"]["SPY"]["ledger"][0]["day"][field] = value
    status, checks = check(evidence)
    assert status == "FAIL"
    assert any("SPY: 2027-01-04: ledger replay mismatch" in msg and field in msg
               for _, msg in checks)


def test_replay_checks_fill_cost_even_if_all_totals_balance(evidence):
    entry = evidence["symbols"]["SPY"]["ledger"][0]
    entry.update(signal="BUY", confidence=0.95)
    # Buy ten shares at 10 and mark at 11 with the zero-cost fixture.
    entry["day"].update(
        position_after=0.1, traded=True, fill_side="buy", fill_notional_usd=100,
        traded_pct=0.1, fill_volatility=0.02, cash=900, shares=10, position_value=110,
        equity=1010, daily_return=1010 / 1000 - 1,
    )
    assert check(evidence)[0] == "PASS"
    entry["day"].update(commission_usd=1, total_cost_usd=1, cost_pct=0.001,
                        cash=899, equity=1009, daily_return=0.009)
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "commission_usd" in messages(result)


def test_replay_carries_legacy_shares_and_prior_target_in_trade_date_order(evidence):
    evidence["expected_sessions"].append("2027-01-05")
    evidence["sessions_through"] = "2027-01-05"
    for item in evidence["symbols"].values():
        item["new_account"] = False
        item["opening_state"].update(cash=900, position_value=100, shares=10)
        first = item["ledger"][0]
        second = deepcopy(first)
        item["bars"].append({"date": "2027-01-05", "open": 12, "close": 13})
        # Same target on day one. Market exposure drifts to 110/1010 at the close.
        first.update(signal="BUY", confidence=0.95)
        first["day"].update(position_before=0.1, position_after=0.1, cash=900, shares=10,
                            position_value=110, equity=1010, daily_return=1010 / 1000 - 1)
        second.update(trade_date="2027-01-05", signal_date="2027-01-04", prev_close=11,
                      open_price=12, close_price=13, signal="SELL", confidence=0.8)
        second["day"].update(
            component_mode_started=False, position_before=0.1, traded=True, fill_side="sell",
            fill_notional_usd=120, traded_pct=120 / 1010, fill_volatility=0.02,
            cash=1020, equity=1020, daily_return=1020 / 1010 - 1,
        )
        legacy = {"trade_date": "2026-12-31", "day": {
            "equity": 1000, "cash": 900, "position_value": 100, "position_after": 0.1,
        }}
        item["ledger"] = [second, first, legacy]
    assert check(evidence, date(2027, 1, 5))[0] == "PASS"
    evidence["symbols"]["SPY"]["ledger"][0]["day"]["position_before"] = 110 / 1010
    result = check(evidence, date(2027, 1, 5))
    assert result[0] == "FAIL"
    assert "position_before" in messages(result)


@pytest.mark.parametrize("closed", ["2027-01-01", "2027-01-02", "2027-03-26", "2027-06-18"])
def test_scheduled_closures_cannot_be_sessions(evidence, closed):
    evidence["expected_sessions"] = sorted(["2027-01-04", closed])
    evidence["sessions_through"] = "2027-06-30"
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "weekend or scheduled holiday" in messages(result)


def test_calendar_cannot_claim_six_months_with_one_day(evidence):
    evidence["sessions_through"] = "2027-06-30"
    result = check(evidence, date(2027, 7, 1))
    assert result[0] == "BLOCKED"
    assert "starting 2027-01-05" in messages(result)


def test_calendar_cannot_silently_move_activation(evidence):
    evidence["expected_sessions"] = ["2027-01-05"]
    evidence["sessions_through"] = "2027-01-05"
    for item in evidence["symbols"].values():
        item["bars"][-1]["date"] = "2027-01-05"
        item["ledger"][0]["trade_date"] = "2027-01-05"
    result = check(evidence, date(2027, 1, 5))
    assert result[0] == "BLOCKED"
    assert "starting 2027-01-04" in messages(result)


def test_future_ledger_dates_and_bars_do_not_affect_cutoff(evidence):
    item = evidence["symbols"]["SPY"]
    extra = deepcopy(item["ledger"][0])
    extra["trade_date"] = "2027-01-05"
    extra["day"]["cost_config"]["commission_per_order_usd"] = 1
    item["ledger"].append(extra)
    item["bars"].append({"date": "2027-01-05", "close": None})
    assert check(evidence)[0] == "PASS"


@pytest.mark.parametrize("closed", ["2027-01-01", "2027-01-03"])
def test_extra_non_session_bar_fails_even_with_all_expected_bars(evidence, closed):
    bars = evidence["symbols"]["SPY"]["bars"]
    bars.insert(1, {"date": closed, "open": 10, "close": 10})
    result = check(evidence)
    assert result[0] == "FAIL"
    assert f"SPY: unexpected bar dates: {closed}" in messages(result)


def test_warmup_and_post_window_rows_are_outside_the_session_check(evidence):
    item = evidence["symbols"]["SPY"]
    item["bars"].insert(0, {"date": "2026-12-30", "open": 9, "close": 10})
    assert check(evidence)[0] == "PASS"
    item["bars"].append({"date": "2027-07-01", "close": None})
    item["ledger"].append({"trade_date": "2027-07-01", "day": None})
    # This short export lacks the intervening sessions. July must not add a failure.
    assert check(evidence, date(2027, 7, 1))[0] == "BLOCKED"


@pytest.mark.parametrize("signal, confidence", [("HOLD", 0.95), ("SELL", 0.555)])
def test_cash_target_cannot_hide_impossible_confidence(evidence, signal, confidence):
    entry = evidence["symbols"]["AAPL"]["ledger"][0]
    entry.update(signal=signal, confidence=confidence)
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "AAPL 2027-01-04: missing or invalid ledger fields: confidence" in messages(result)


def test_cost_config_rejects_boolean_fees_and_redacts_values(evidence):
    evidence["cost_config"]["commission_per_order_usd"] = True
    assert check(evidence)[0] == "FAIL"
    evidence["cost_config"]["commission_per_order_usd"] = "sensitive-placeholder"
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "sensitive-placeholder" not in messages(result)


def test_inactive_and_missing_broker_assumptions_are_blocked(evidence):
    evidence["cost_config"] = None
    for item in evidence["symbols"].values():
        item["ledger"] = []
        item["bars"] = []
    result = check(evidence, date(2026, 12, 12))
    assert result[0] == "BLOCKED"
    assert "component mode not yet active" in messages(result)


def test_no_session_or_symbol_evidence_is_blocked():
    assert check({})[0] == "BLOCKED"


@pytest.mark.parametrize("change, expected", [
    ("duplicate", "duplicate ledger"),
    ("missing_bar", "missing bars"),
    ("missing_entry", "missing ledger"),
    ("bad_currency", "not USD"),
    ("early", "before registered window"),
    ("late", "activation must be marked"),
    ("legacy", "legacy or unknown"),
    ("changed_cost", "cost snapshot differs"),
    ("bad_bar", "invalid bars"),
    ("duplicate_session", "Invalid expected_sessions"),
])
def test_detects_concrete_defects(evidence, change, expected):
    item = evidence["symbols"]["SPY"]
    if change == "duplicate":
        item["ledger"].append(deepcopy(item["ledger"][0]))
    elif change == "missing_bar":
        item["bars"].pop()
    elif change == "missing_entry":
        item["ledger"] = []
    elif change == "bad_currency":
        item["instrument_currency"] = "CAD"
    elif change == "early":
        item["ledger"][0]["trade_date"] = "2026-12-31"
    elif change == "late":
        item["ledger"][0]["day"]["component_mode_started"] = False
    elif change == "legacy":
        item["ledger"][0]["day"]["cost_model"] = "legacy_flat"
    elif change == "changed_cost":
        item["ledger"][0]["day"]["cost_config"]["commission_per_order_usd"] = 1
    elif change == "bad_bar":
        item["bars"][-1]["open"] = float("nan")
    elif change == "duplicate_session":
        evidence["expected_sessions"].append("2027-01-04")
    result = check(evidence)
    assert result[0] == "FAIL"
    assert expected in messages(result)


def test_missing_nullable_config_field_is_blocked(evidence):
    del evidence["cost_config"]["commission_maximum_usd"]
    assert check(evidence)[0] == "BLOCKED"


def test_flattened_api_entry_is_accepted(evidence):
    entry = evidence["symbols"]["SPY"]["ledger"][0]
    entry.update(entry.pop("day"))
    assert check(evidence)[0] == "PASS"


def test_integrity_failure_is_fatal(evidence):
    status, checks = validate(evidence, date(2027, 1, 4), integrity=lambda: ("FAIL", "changed"))
    assert status == "FAIL"
    assert ("FAIL", "changed") in checks


def test_invalid_json_is_blocked(tmp_path, capsys):
    path = tmp_path / "evidence.json"
    path.write_text("{", encoding="utf-8")
    assert main([str(path)]) == 2
    assert "BLOCKED" in capsys.readouterr().out


def stub_integrity(monkeypatch):
    """Keep CLI tests independent of this checkout's Git state."""
    monkeypatch.setattr(forward_test_readiness, "_integrity", lambda: ("PASS", "test integrity"))


def test_utf8_bom_evidence_is_read(tmp_path, capsys, monkeypatch):
    stub_integrity(monkeypatch)
    path = tmp_path / "evidence.json"
    path.write_text("{}", encoding="utf-8-sig")
    assert main([str(path), "--as-of", "2026-12-12"]) == 2
    assert "Forward-test readiness: BLOCKED" in capsys.readouterr().out


def test_missing_ledger_field_and_price_mismatch_fail(evidence):
    entry = evidence["symbols"]["SPY"]["ledger"][0]
    del entry["day"]["daily_return"]
    entry["close_price"] = 12
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "daily_return" in messages(result)
    assert "ledger prices differ" in messages(result)


def test_missing_previous_session_evidence_is_blocked(evidence):
    del evidence["previous_session"]
    assert check(evidence)[0] == "BLOCKED"


def test_opening_state_is_required_and_must_reconcile(evidence):
    del evidence["symbols"]["SPY"]["opening_state"]
    assert check(evidence)[0] == "BLOCKED"
    evidence["symbols"]["SPY"]["opening_state"] = {
        "equity": 1000, "cash": 900, "position_value": 100, "shares": 1,
    }
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "opening shares" in messages(result)


def test_opening_state_matches_prior_legacy_entry_if_supplied(evidence):
    evidence["symbols"]["SPY"]["new_account"] = False
    evidence["symbols"]["SPY"]["ledger"].insert(0, {
        "trade_date": "2026-12-31", "day": {
            "equity": 1000, "cash": 990, "position_value": 10,
        },
    })
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "differs from legacy ledger" in messages(result)


@pytest.mark.parametrize("target", [0.1, False, None, float("nan")])
def test_inconsistent_legacy_target_cannot_be_hidden_by_cash_balances(evidence, target):
    # DayResult.state uses position_after even when the other fields imply zero.
    evidence["symbols"]["MSFT"]["new_account"] = False
    evidence["symbols"]["MSFT"]["ledger"].insert(0, {
        "trade_date": "2026-12-31", "day": {
            "equity": 1000, "cash": 1000, "position_value": 0, "position_after": target,
        },
    })
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "MSFT: legacy position_after" in messages(result)


def test_legacy_target_needed_before_activation_even_without_cost_config(evidence):
    evidence["cost_config"] = None
    evidence["symbols"]["NVDA"]["new_account"] = False
    evidence["symbols"]["NVDA"]["ledger"].insert(0, {
        "trade_date": "2026-12-31", "equity": 1000, "cash": 1000, "position_value": 0,
    })
    result = check(evidence, date(2026, 12, 31))
    assert result[0] == "BLOCKED"
    assert "NVDA: legacy position_after is missing" in messages(result)


def test_opening_equity_different_from_new_account_requires_legacy_evidence(evidence):
    item = evidence["symbols"]["SPY"]
    item["opening_state"].update(equity=1010, cash=1010)
    item["ledger"][0]["day"].update(equity=1010, cash=1010)
    result = check(evidence)
    assert result[0] == "BLOCKED"
    assert "previous legacy ledger entry" in messages(result)


@pytest.mark.parametrize("legacy", [True, False])
def test_opening_equity_must_match_its_exact_source(evidence, legacy):
    item = evidence["symbols"]["AAPL"]
    if legacy:
        item.pop("new_account")
        item["ledger"].append({"trade_date": "2026-12-31", "day": {
            "equity": 1000, "cash": 1000, "position_value": 0, "position_after": 0,
        }})
    wrong = math.nextafter(1000, math.inf)
    item["opening_state"].update(equity=wrong, cash=wrong)
    item["ledger"][0]["day"].update(equity=wrong, cash=wrong)
    assert check(evidence)[0] == ("FAIL" if legacy else "BLOCKED")


@pytest.mark.parametrize("source", ["components", "opening", "shares"])
def test_overflow_in_numeric_evidence_fails_cleanly(evidence, source):
    item = evidence["symbols"]["AAPL"]
    huge = 10**308
    if source == "components":
        item["ledger"][0]["day"].update(commission_usd=huge, slippage_usd=huge)
    elif source == "opening":
        item["opening_state"].update(cash=huge, position_value=huge)
    else:
        item["opening_state"]["shares"] = huge
    assert check(evidence)[0] == "FAIL"


def test_session_coverage_must_extend_through_as_of(evidence):
    assert check(evidence, date(2027, 1, 10))[0] == "BLOCKED"


def test_duplicate_json_key_is_rejected(tmp_path, capsys):
    path = tmp_path / "evidence.json"
    path.write_text('{"sensitive-key": {}, "sensitive-key": {}}', encoding="utf-8")
    assert main([str(path)]) == 2
    assert "sensitive-key" not in capsys.readouterr().out


def test_invalid_dates_and_unregistered_keys_are_not_echoed(evidence):
    evidence["expected_sessions"] = ["sensitive-value"]
    evidence["symbols"]["sensitive-key"] = {}
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "sensitive-" not in messages(result)


def test_future_entries_cannot_produce_pass(evidence):
    assert check(evidence, date(2026, 12, 12))[0] == "BLOCKED"


def test_early_start_marker_on_legacy_entry_fails(evidence):
    evidence["symbols"]["SPY"]["ledger"].insert(0, {
        "trade_date": "2026-12-31", "day": {"component_mode_started": True},
    })
    result = check(evidence, date(2026, 12, 12))
    assert result[0] == "FAIL"
    assert "invalid component-mode start marker" in messages(result)


def test_extremely_large_bar_value_is_reported_as_invalid(evidence):
    evidence["symbols"]["SPY"]["bars"][-1]["open"] = 10**400
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "invalid bars" in messages(result)


def test_invalid_explicit_config_fails(evidence):
    evidence["cost_config"]["commission_per_order_usd"] = -1
    assert check(evidence)[0] == "FAIL"


def test_unrepresentable_commission_is_rejected(evidence):
    evidence["cost_config"]["commission_per_order_usd"] = 10**400
    assert check(evidence)[0] == "FAIL"


def test_component_costs_must_reconcile_and_zero_without_fill(evidence):
    day = evidence["symbols"]["SPY"]["ledger"][0]["day"]
    day["commission_usd"] = 1
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "do not sum" in messages(result)
    assert "no-fill entry has nonzero costs" in messages(result)


def test_traded_fill_requires_notional_and_volatility(evidence):
    day = evidence["symbols"]["SPY"]["ledger"][0]["day"]
    day["traded"] = True
    day["fill_side"] = "buy"
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "fill_notional_usd" in messages(result)
    assert "fill_volatility" in messages(result)


def test_later_start_marker_must_be_boolean(evidence):
    item = evidence["symbols"]["SPY"]
    later = deepcopy(item["ledger"][0])
    later["trade_date"] = "2027-01-05"
    later["signal_date"] = "2027-01-04"
    later["prev_close"] = 11
    later["day"]["component_mode_started"] = "false"
    item["ledger"].append(later)
    for symbol in SYMBOLS:
        data = evidence["symbols"][symbol]
        data["bars"].append({"date": "2027-01-05", "open": 10, "close": 11})
        if symbol != "SPY":
            entry = deepcopy(later)
            entry["symbol"] = symbol
            entry["day"]["component_mode_started"] = False
            data["ledger"].append(entry)
    evidence["expected_sessions"].append("2027-01-05")
    evidence["sessions_through"] = "2027-01-05"
    result = check(evidence, date(2027, 1, 5))
    assert result[0] == "FAIL"
    assert "component_mode_started" in messages(result)


@pytest.mark.parametrize("changed", ["worktree", "index", "HEAD"])
def test_integrity_detects_changes_even_when_git_hides_worktree_edits(
    tmp_path, monkeypatch, changed
):
    # Use Git's real blob ID without writing objects, staging or committing.
    # Model clean index flags (including skip-worktree) and each diff independently.
    blob = subprocess.run(["git", "hash-object", "--stdin"], input=b"original\n",
                          check=True, capture_output=True).stdout
    dirty = None

    def local_git(command, **kwargs):
        if "ls-tree" in command:
            return subprocess.CompletedProcess(command, 0, stdout=b"frozen.txt " + blob)
        if "diff" in command:
            location = "index" if "--cached" in command else "HEAD"
            return subprocess.CompletedProcess(command, int(dirty == location))
        raise AssertionError(command)

    monkeypatch.setattr(subprocess, "run", local_git)
    target = tmp_path / "frozen.txt"
    target.write_bytes(b"original\r\n")
    monkeypatch.setattr(forward_test_readiness, "ROOT", tmp_path)
    monkeypatch.setattr(forward_test_readiness, "FROZEN_FILES", ("frozen.txt",))
    assert forward_test_readiness._integrity()[0] == "PASS"
    dirty = changed
    if changed == "worktree":
        target.write_bytes(b"hidden change\n")
    assert forward_test_readiness._integrity()[0] == "FAIL"


def test_missing_git_history_blocks_without_remote_access_or_stderr(monkeypatch):
    def unavailable(command, **kwargs):
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == ""
        return subprocess.CompletedProcess(command, 128, stderr=b"sensitive-error")

    monkeypatch.setattr(subprocess, "run", unavailable)
    status, message = forward_test_readiness._integrity()
    assert status == "BLOCKED"
    assert "sensitive-error" not in message


@pytest.mark.parametrize("relative_change, status", [(1e-7, "PASS"), (2e-5, "FAIL")])
def test_price_ratio_tolerance_absorbs_download_noise_not_cents(evidence, relative_change,
                                                                 status):
    # 1e-7 is the size of float32 rounding in downloaded prices; 2e-5 is about
    # one cent on a $600 share.
    evidence["symbols"]["SPY"]["bars"][-1]["close"] *= 1 + relative_change
    assert check(evidence)[0] == status


def test_rescaled_history_while_in_cash_is_disclosed_not_failed(evidence):
    """A 2-for-1 split on the second session, downloaded afterwards."""
    evidence["expected_sessions"].append("2027-01-05")
    evidence["sessions_through"] = "2027-01-05"
    for item in evidence["symbols"].values():
        item["bars"] = [{"date": "2026-12-31", "open": 5, "close": 5},
                        {"date": "2027-01-04", "open": 5, "close": 5.5},
                        {"date": "2027-01-05", "open": 6, "close": 6.5}]
        second = deepcopy(item["ledger"][0])
        # Recorded the next morning, from a download that already halved Jan 4.
        second.update(trade_date="2027-01-05", signal_date="2027-01-04", prev_close=5.5,
                      open_price=6, close_price=6.5)
        second["day"]["component_mode_started"] = False
        item["ledger"].append(second)
    status, checks = check(evidence, date(2027, 1, 5))
    assert status == "PASS"
    assert any("rescaled by 0.5 while no shares were held" in msg for _, msg in checks)


# End to end: the frozen daily run writes the ledger one morning at a time,
# as the scheduled job does, and its export is validated.
SESSIONS = pd.bdate_range("2026-08-03", "2027-01-08")
SESSIONS = SESSIONS[~SESSIONS.isin(pd.to_datetime(["2026-11-26", "2026-12-25", "2027-01-01"]))]
# Synthetic values chosen to exercise every cost component; not broker rates.
SYNTHETIC_COSTS = {
    "account_currency": "USD", "instrument_currency": "USD", "starting_equity_usd": 10000,
    "commission_per_order_usd": 1, "commission_per_share_usd": 0.005,
    "commission_minimum_usd": 1, "commission_maximum_usd": None, "half_spread_bps": 2,
    "slippage_volatility_multiplier": 0.1, "slippage_reference_notional_usd": 1000,
    "fx_spread_bps": None,
}


def unadjusted_bars(split=None):
    """A rising, oscillating path that buys, trades and then holds shares.

    `split` is (day, ratio): from that day the traded price is divided by ratio.
    """
    closes = [100 * 1.0015**i * (1 + 0.03 * math.sin(i / 4)) for i in range(len(SESSIONS))]
    opens = [c * (1 - 0.003 * math.cos(i * 1.7)) for i, c in enumerate(closes)]
    bars = pd.DataFrame({"Open": opens, "Close": closes}, index=SESSIONS)
    if split:
        bars.loc[bars.index >= pd.Timestamp(split[0]), ["Open", "Close"]] /= split[1]
    return bars


def downloaded_after(day, bars, rescalings):
    """The history a run after `day`'s close sees, adjusted as Yahoo Finance does:
    every bar before an ex-date or split is multiplied by that event's factor."""
    seen = bars[bars.index <= day].copy()
    for event_day, factor in rescalings:
        if day >= pd.Timestamp(event_day):
            seen.loc[seen.index < pd.Timestamp(event_day), ["Open", "Close"]] *= factor
    return seen


def pipeline_evidence(rescalings=(), split=None, export=entry_to_document):
    bars = unadjusted_bars(split)
    config = CostConfig(**SYNTHETIC_COSTS)
    sessions = [d.date().isoformat() for d in SESSIONS if d.year == 2027]
    evidence = {"cost_config": deepcopy(SYNTHETIC_COSTS), "expected_sessions": sessions,
                "sessions_through": sessions[-1], "previous_session": "2026-12-31",
                "symbols": {}}
    final = downloaded_after(SESSIONS[-1], bars, rescalings)
    history_start = pd.Timestamp(forward_test_readiness.WARMUP[0])
    for symbol in SYMBOLS:
        repository = InMemoryLedgerRepository()
        # The legacy account opens on December 30 and records December 31.
        for day in SESSIONS[SESSIONS >= pd.Timestamp("2026-12-30")]:
            run_daily(symbol, downloaded_after(day, bars, rescalings), repository,
                      cost_config=config if day.year == 2027 else None)
        history = repository.history(symbol)
        legacy, first = history[1], history[2]
        assert (legacy.trade_date, first.trade_date) == (date(2026, 12, 31), date(2027, 1, 4))
        evidence["symbols"][symbol] = {
            "instrument_currency": "USD",
            "opening_state": {
                "equity": legacy.day.equity, "cash": legacy.day.cash,
                "position_value": legacy.day.position_value,
                "shares": legacy.day.position_value / first.prev_close,
            },
            "bars": [{"date": d.date().isoformat(), "open": row.Open, "close": row.Close}
                     for d, row in final.loc[history_start:].iterrows()],
            "ledger": [export(entry) for entry in history],
        }
    return json.loads(json.dumps(evidence, default=str))


def run_cli(evidence, tmp_path, monkeypatch, capsys):
    stub_integrity(monkeypatch)
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    code = main([str(path), "--as-of", "2027-01-08", "--rehearsal"])
    return code, capsys.readouterr().out


@pytest.mark.parametrize("export", [entry_to_document, _entry_fields],
                         ids=["mongodb_document", "api_entry"])
def test_frozen_pipeline_export_passes_end_to_end(tmp_path, monkeypatch, capsys, export):
    evidence = pipeline_evidence(export=export)
    spy = evidence["symbols"]["SPY"]["ledger"]
    fills = [e for e in spy if e.get("day", e).get("traded") and e["trade_date"] >= "2027"]
    assert fills and spy[-1].get("day", spy[-1])["shares"] > 0  # Trades, then holds.
    code, out = run_cli(evidence, tmp_path, monkeypatch, capsys)
    assert code == 0, out
    assert out.count("Reconciled 5 session(s)") == 4
    assert out.count("Cross-checked 5/5 signals") == 4


def test_dividend_rescaling_between_runs_is_disclosed_not_failed(tmp_path, monkeypatch, capsys):
    # Before the price checks compared ratios, this honest ledger failed on
    # every symbol: no single download matches prices recorded on both sides
    # of an ex-date.
    evidence = pipeline_evidence(rescalings=[("2027-01-06", 0.997)])
    code, out = run_cli(evidence, tmp_path, monkeypatch, capsys)
    assert code == 0, out
    assert out.count("2027-01-06: earlier prices were rescaled by 0.997 (a dividend") == 4
    assert out.count("Reconciled 5 session(s)") == 4


def test_split_while_holding_shares_fails(tmp_path, monkeypatch, capsys):
    evidence = pipeline_evidence(rescalings=[("2027-01-07", 0.5)], split=("2027-01-07", 2))
    code, out = run_cli(evidence, tmp_path, monkeypatch, capsys)
    assert code == 1
    assert out.count("2027-01-07: earlier prices were rescaled by 0.5 while") == 4
    assert "the size of a split" in out


def test_missing_first_session_in_pipeline_export_fails(tmp_path, monkeypatch, capsys):
    evidence = pipeline_evidence()
    for item in evidence["symbols"].values():
        item["ledger"] = [e for e in item["ledger"] if e["trade_date"] != "2027-01-04"]
    code, out = run_cli(evidence, tmp_path, monkeypatch, capsys)
    assert code == 1
    assert "missing ledger entries: 2027-01-04" in out


def test_cash_balances_alone_cannot_establish_new_account(evidence):
    item = evidence["symbols"]["SPY"]
    del item["new_account"]
    result = check(evidence)
    assert result[0] == "BLOCKED"
    assert "SPY: provide the previous legacy ledger entry" in messages(result)
    item["new_account"] = True
    item["ledger"].append({"trade_date": "2026-12-31", "day": {
        "equity": 1000, "cash": 1000, "position_value": 0, "position_after": 0,
    }})
    assert "contradicts pre-test" in messages(check(evidence))


def test_legacy_target_must_be_reachable_and_marker_boolean(evidence):
    item = evidence["symbols"]["MSFT"]
    item["new_account"] = False
    item["opening_state"].update(cash=999, position_value=1, shares=0.1)
    prior = {"equity": 1000, "cash": 999, "position_value": 1, "position_after": 0.001}
    item["ledger"].append({"trade_date": "2026-12-31", "day": prior})
    assert "legacy position_after is invalid" in messages(check(evidence))
    prior["component_mode_started"] = 1
    assert "invalid component-mode start marker" in messages(check(evidence))


def test_overlapping_ledger_shapes_rejected(evidence):
    evidence["symbols"]["NVDA"]["ledger"][0]["cost_model"] = "legacy_flat"
    assert "cannot mix nested and flattened" in messages(check(evidence))


def test_overflowing_price_ratios_cannot_match(evidence):
    item = evidence["symbols"]["SPY"]
    item["bars"][0]["close"] = 1e-299
    item["bars"][1].update(open=1e300, close=1e300)
    item["ledger"][0].update(prev_close=1e-299, open_price=1e299, close_price=1e299)
    assert "overnight move differs" in messages(check(evidence))


def test_signal_replay_never_uses_current_or_later_closes(evidence):
    spy = evidence["symbols"]["SPY"]
    history = [{"date": d.isoformat(), "open": 10, "close": 10}
               for d in forward_test_readiness.WARMUP]
    spy["bars"] = history + spy["bars"][1:]
    spy["bars"].append({"date": "2027-01-05", "open": 90, "close": 90})
    assert "Cross-checked 1/1" in messages(check(evidence))
    # Both SELL and HOLD map to cash. Accounting alone cannot catch this change.
    spy["ledger"][0].update(signal="SELL", confidence=0.81)
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "differs from prior-close history" in messages(result)
    # A gap leaves fewer than 55 contiguous observations.
    spy["bars"].pop(2)
    assert "Cross-checked 0/1" in messages(check(evidence))


def test_unexpected_holiday_in_warmup_cannot_shift_a_signal(evidence):
    evidence["symbols"]["SPY"]["bars"].append({"date": "2026-12-25", "open": 10, "close": 10})
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "unexpected warm-up bar" in messages(result)


def test_unusable_features_do_not_corroborate_a_cash_signal(evidence):
    bars = evidence["symbols"]["SPY"]["bars"]
    bars[:1] = [{"date": d.isoformat(), "open": 10, "close": 10}
                for d in forward_test_readiness.WARMUP]
    bars[-3]["close"] = 1e-310  # Each price is finite but one return overflows.
    result = check(evidence)
    assert result[0] == "FAIL"
    assert "non-finite signal inputs" in messages(result)


def test_fill_volatility_must_match_prior_twenty_returns(evidence):
    spy = evidence["symbols"]["SPY"]
    spy["bars"][:1] = [{"date": d.isoformat(), "open": 10, "close": 10}
                      for d in forward_test_readiness.WARMUP[-21:]]
    entry = spy["ledger"][0]
    entry.update(signal="BUY", confidence=0.95)
    entry["day"].update(position_after=0.1, traded=True, fill_side="buy", fill_notional_usd=100,
                        traded_pct=0.1, fill_volatility=0.02, cash=900, shares=10,
                        position_value=110, equity=1010, daily_return=1010 / 1000 - 1)
    assert "fill volatility differs" in messages(check(evidence))
    entry["day"]["fill_volatility"] = 0
    assert check(evidence)[0] == "PASS"


def test_cli_future_date_needs_explicit_rehearsal(tmp_path, capsys, evidence, monkeypatch):
    stub_integrity(monkeypatch)
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    assert main([str(path), "--as-of", "9999-12-31"]) == 2
    assert "completed day" in capsys.readouterr().out


@pytest.mark.parametrize("month, midnight_utc", [(1, 5), (7, 4)])
def test_exchange_cutoff_tracks_new_york_midnight(month, midnight_utc):
    before = datetime(2027, month, 5, midnight_utc - 1, 59, tzinfo=UTC)
    midnight = datetime(2027, month, 5, midnight_utc, tzinfo=UTC)
    assert forward_test_readiness.exchange_today(before) == date(2027, month, 4)
    assert forward_test_readiness.exchange_today(midnight) == date(2027, month, 5)


@pytest.mark.parametrize("factor", [0.8, 1.25])
def test_split_band_boundaries_fail_when_shares_held(factor):
    records = {1: {"close_price": 100, "shares": 1}, 2: {"prev_close": factor * 100}}
    assert forward_test_readiness._rescalings("SPY", records)[0][0] == "FAIL"


def test_this_checkout_matches_the_frozen_strategy_commit():
    """Tripwire for the registered freeze: editing a frozen file fails here.

    Remove it only when the forward test has ended or been replaced by a new
    pre-registration. Local archives may lack Git history. The Actions test
    checkout has full history, so an unavailable comparison must fail there.
    """
    status, message = forward_test_readiness._integrity()
    if status == "BLOCKED" and os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip(message)
    assert status == "PASS", message
