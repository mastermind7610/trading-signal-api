"""Synthetic account paths only. Never use the registered study or its holdout."""

import json
import math
from copy import deepcopy
from datetime import date

import pandas as pd
import pytest

from pipeline.daily import run_daily
from pipeline.mongo_repository import entry_to_document
from pipeline.repository import InMemoryLedgerRepository
from scripts import forward_test_analytics as analytics
from scripts import forward_test_readiness as readiness
from services.costs import CostConfig
from services.performance import summarize_performance

FIRST = date(2027, 1, 4)
SECOND = date(2027, 1, 5)


def sample(*, full=False):
    """Generate one ledger via the frozen engine and clone the path for the other symbols.

    The flat warm-up leaves the strategy in cash on day one. The synthetic
    commission makes the benchmark's affordable purchase hand-computable.
    """
    config = CostConfig(
        account_currency="USD", instrument_currency="USD", starting_equity_usd=1001,
        commission_per_order_usd=1, commission_per_share_usd=0, commission_minimum_usd=0,
        half_spread_bps=0, slippage_volatility_multiplier=0, slippage_reference_notional_usd=1,
    )
    dates = sorted(readiness.SCHEDULED_SESSIONS) if full else [FIRST, SECOND]
    index = pd.to_datetime(readiness.WARMUP + dates)
    closes = [100] * len(readiness.WARMUP) + [90, 110]
    closes.extend(110 + 0.2 * i + 5 * math.sin(i / 6) for i in range(len(dates) - 2))
    bars = pd.DataFrame({"Open": [100] + closes[:-1], "Close": closes}, index=index)
    repo = InMemoryLedgerRepository()
    run_daily("SPY", bars.loc[:FIRST.isoformat()], repo, cost_config=config)
    run_daily("SPY", bars, repo, cost_config=config)
    ledger = [entry_to_document(e) for e in reversed(repo.history("SPY"))]
    symbols = {}
    for symbol in readiness.SYMBOLS:
        symbols[symbol] = {
            "instrument_currency": "USD", "new_account": True,
            "opening_state": {"equity": 1001, "cash": 1001, "position_value": 0, "shares": 0},
            "benchmark_input": {"signal_date": "2026-12-31", "rolling_volatility": 0},
            "bars": [{"date": d.date().isoformat(), "open": float(row.Open),
                      "close": float(row.Close)}
                     for d, row in bars.iterrows()],
            "ledger": [dict(deepcopy(row), symbol=symbol) for row in ledger],
        }
    return {
        "cost_config": config.model_dump(), "previous_session": "2026-12-31",
        "sessions_through": dates[-1].isoformat(),
        "expected_sessions": [d.isoformat() for d in dates], "symbols": symbols,
    }


def evaluate(data, cutoff=SECOND):
    return analytics.evaluate(data, cutoff, integrity=lambda: ("PASS", "fixture"))


def test_unordered_entries_affordable_benchmark_no_exit_and_no_early_decision():
    data = sample()
    result = evaluate(data)
    assert result["status"] == "PASS", result["checks"]
    assert result["registered_rule"]["status"] == "PENDING"
    pair = result["paired_metrics"]["SPY"]
    # Entry costs $1. Ten shares at $100 mark to $900, then $1100.
    assert pair["benchmark_return"] == pytest.approx(1100 / 1001 - 1)
    assert pair["strategy_return"] == 0
    assert pair["return_difference"] == pytest.approx(1 - 1100 / 1001)
    assert pair["strategy_sharpe"] is None
    assert result["medians"]["sharpe_difference"] is None
    extras = result["supplementary"]["SPY"]
    assert extras["benchmark"]["total_cost_usd"] == 1
    assert extras["benchmark"]["turnover"] == pytest.approx(1000 / 1001)
    assert extras["benchmark"]["max_drawdown"] == pytest.approx(900 / 1001 - 1)
    assert extras["strategy"]["total_cost_usd"] == 0
    assert set(pair).isdisjoint(extras["strategy"])
    # Post-cutoff changes never enter the earlier accounting or signals.
    first = evaluate(data, FIRST)
    data["symbols"]["SPY"]["ledger"][0]["day"] = None
    data["symbols"]["SPY"]["bars"][-1]["close"] = None
    assert evaluate(data, FIRST) == first


def test_legacy_carry_uses_actual_equity_without_charging_strategy_an_entry():
    data = sample()
    for item in data["symbols"].values():
        item.pop("new_account")
        item["opening_state"].update(equity=2001, cash=2001)
        item["ledger"].append({"trade_date": "2026-12-31", "day": {
            "equity": 2001, "cash": 2001, "position_value": 0, "position_after": 0,
            "daily_return": 0.1, "cost_pct": 0.02,
        }})
        for entry in item["ledger"][:2]:
            entry["day"].update(equity=2001, cash=2001)
            entry.update(entry.pop("day"))  # API form
    report = evaluate(data)
    assert report["status"] == "PASS", report["checks"]
    assert report["paired_metrics"]["AAPL"]["benchmark_return"] == pytest.approx(2200 / 2001 - 1)
    assert report["supplementary"]["MSFT"]["strategy"]["total_cost_usd"] == 0


def test_sub_cent_change_cannot_create_a_sharpe_for_an_idle_cash_account():
    data = sample()
    last = data["symbols"]["SPY"]["ledger"][0]["day"]
    last["equity"] = math.nextafter(last["cash"], math.inf)
    result = evaluate(data)
    assert result["status"] == "FAIL"
    assert any("ledger replay mismatch: equity" in msg for _, msg in result["checks"])
    assert "paired_metrics" not in result


def test_benchmark_pays_all_components_once_and_keeps_shares_through_a_gap():
    # Same synthetic CAD fixture as test_backtest_costs. At sigma 2%,
    # $1,000 of stock costs $3 + $0.50 + $2 + $1, exactly exhausting cash.
    config = CostConfig(
        account_currency="CAD", instrument_currency="USD", starting_equity_usd=1006.5,
        commission_per_order_usd=2, commission_per_share_usd=0.01, commission_minimum_usd=3,
        half_spread_bps=5, slippage_volatility_multiplier=0.1,
        slippage_reference_notional_usd=1000, fx_spread_bps=10,
    )
    records = [
        {"prev_close": 75, "open_price": 100, "close_price": 105},
        {"prev_close": 105, "open_price": 80, "close_price": 90},
    ]
    days = list(analytics._benchmark(1006.5, records, config, 0.02))
    assert [day["equity"] for day in days] == pytest.approx([1050, 900])
    assert [day["shares"] for day in days] == pytest.approx([10, 10])
    result = summarize_performance(1006.5, days)
    assert result.turnover == pytest.approx(1000 / 1006.5)
    assert result.net_return == pytest.approx(900 / 1006.5 - 1)
    assert (result.commission_usd, result.bid_ask_spread_usd, result.slippage_usd,
            result.fx_conversion_usd, result.total_cost_usd) == pytest.approx((3, 0.5, 2, 1, 6.5))


@pytest.mark.parametrize("error, status", [
    ("no_input", "BLOCKED"), ("future", "FAIL"), ("invalid", "FAIL"),
    ("wrong_volatility", "FAIL"), ("missing_symbol", "BLOCKED"), ("gap", "FAIL"),
])
def test_never_drop_a_pair_or_infer_missing_volatility(error, status):
    data = sample()
    symbol = data["symbols"]["NVDA"]
    if error == "no_input":
        del symbol["benchmark_input"]
    elif error == "future":
        symbol["benchmark_input"]["signal_date"] = "2027-01-04"
    elif error == "invalid":
        symbol["benchmark_input"]["rolling_volatility"] = False
    elif error == "wrong_volatility":
        symbol["benchmark_input"]["rolling_volatility"] = 0.05
    elif error == "missing_symbol":
        del data["symbols"]["NVDA"]
    else:
        symbol["ledger"].pop(0)
    result = evaluate(data)
    assert result["status"] == status
    assert "paired_metrics" not in result
    assert result["registered_rule"]["status"] == "INCONCLUSIVE"


def test_rescaled_prices_block_decision_even_when_strategy_in_cash():
    data = sample()
    second = data["symbols"]["AAPL"]["ledger"][0]
    for key in ("prev_close", "open_price", "close_price"):
        second[key] *= 0.5
    result = evaluate(data)
    assert result["status"] == "BLOCKED"
    assert result["registered_rule"]["status"] == "INCONCLUSIVE"
    assert "AAPL 2027-01-05" in result["checks"][-1][1]


def test_first_fill_supplies_benchmark_volatility_and_conflicting_log_fails():
    item = {"bars": []}
    first = {"signal_date": "2026-12-31", "day": {"fill_volatility": 0.03}}
    assert analytics._entry_volatility(item, first) == 0.03
    item["benchmark_input"] = {"signal_date": "2026-12-31", "rolling_volatility": 0.04}
    with pytest.raises(ValueError, match="disagrees with the first fill"):
        analytics._entry_volatility(item, first)


def test_overflow_in_warmup_returns_fails_without_emitting_nonfinite_json():
    item = {"bars": [{"date": d.isoformat(), "close": 100} for d in readiness.WARMUP]}
    item["bars"][-2]["close"] = 1e-310
    first = {"signal_date": "2026-12-31", "fill_volatility": 0.03}
    with pytest.raises(ValueError, match="non-finite return"):
        analytics._entry_volatility(item, first)


def test_complete_window_ends_at_june_close_and_uses_all_four_pairs():
    data = sample(full=True)
    for item in data["symbols"].values():
        item["ledger"].append({"trade_date": "2027-07-01", "day": None})
    report = evaluate(data, date(2027, 7, 1))
    assert report["status"] == "PASS", report["checks"]
    assert len(report["sessions"]) == 123
    assert report["sessions"][-1] == "2027-06-30"
    assert set(report["paired_metrics"]) == set(readiness.SYMBOLS)
    assert report["registered_rule"]["status"] in {"MET", "NOT_MET"}
    assert report["registered_rule"]["strict_wins"] in {0, 4}
    assert report["supplementary"]["SPY"]["strategy"]["turnover"] > 0
    json.dumps(report, allow_nan=False)


def test_one_missing_warmup_session_blocks_the_final_rule_for_all_accounts():
    data = sample(full=True)
    data["symbols"]["AAPL"]["bars"].pop(0)
    report = evaluate(data, readiness.END)
    assert report["status"] == "BLOCKED"
    assert report["registered_rule"]["status"] == "INCONCLUSIVE"
    assert any(status == "BLOCKED" and "AAPL" in message and "122/123" in message
               for status, message in report["checks"])


def test_median_of_four_large_finite_returns_stays_finite():
    pairs = {s: {"benchmark_return": 1e308} for s in readiness.SYMBOLS}
    assert analytics._medians(pairs)["benchmark_return"] == 1e308


@pytest.mark.parametrize("differences, expected", [
    ([1e-9, 2, 3, -5], "MET"), ([0, 2, 3, -5], "NOT_MET"),
    ([None, 2, 3, 4], "INCONCLUSIVE"),
])
def test_rule_is_strict_and_uses_median_of_pairs(differences, expected):
    pairs = {
        symbol: {"sharpe_difference": difference, "strategy_sharpe": value,
                 "benchmark_sharpe": value - difference if difference is not None else None}
        for symbol, difference, value in zip(
            readiness.SYMBOLS, differences, [100, 1, 2, -10], strict=True
        )
    }
    medians = analytics._medians(pairs)
    rule = analytics._registered_rule(pairs, medians)
    if None not in differences:
        assert medians["sharpe_difference"] == (2 + differences[0]) / 2
        assert medians["strategy_sharpe"] - medians["benchmark_sharpe"] != (
            medians["sharpe_difference"]
        )
    assert rule["status"] == expected


def test_rehearsal_command_and_missing_evidence(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(readiness, "_integrity", lambda: ("PASS", "fixture"))
    path = tmp_path / "local.json"
    args = [str(path), "--as-of", "2027-01-05", "--rehearsal"]
    assert analytics.main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"
    path.write_text(json.dumps(sample()), encoding="utf-8-sig")
    assert analytics.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rehearsal"] is True
    assert report["registered_rule"]["status"] == "PENDING"


def test_analytics_rejects_an_unfinished_exchange_date(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(readiness, "exchange_today", lambda: SECOND)
    monkeypatch.setattr(readiness, "_integrity", lambda: ("PASS", "fixture"))
    path = tmp_path / "local.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    assert analytics.main([str(path), "--as-of", SECOND.isoformat()]) == 2
    assert "completed day" in json.loads(capsys.readouterr().out)["reason"]
    assert analytics.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["sessions"] == [FIRST.isoformat()]
