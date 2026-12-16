"""Hand-computed paths for the offline component-account metrics."""

import math
from dataclasses import asdict

import pytest

from pipeline.ledger import AccountState, apply_day
from services.costs import CostConfig
from services.performance import summarize_performance


def day(equity, **updates):
    return {
        "equity": equity, "fill_notional_usd": 0,
        "commission_usd": 0, "bid_ask_spread_usd": 0, "slippage_usd": 0,
        "fx_conversion_usd": 0, **updates,
    }


def test_first_loss_recovery_and_all_days_downside():
    report = summarize_performance(100, (day(value) for value in (80, 100)))
    assert report.daily_returns == pytest.approx((-0.2, 0.25))
    assert report.net_return == 0
    assert report.max_drawdown == pytest.approx(-0.2)
    # Arithmetic mean = 0.025. Sample SD divides by 1, downside RMS by 2.
    sd = 0.225 * math.sqrt(2)
    assert report.annualized_volatility == pytest.approx(sd * math.sqrt(252))
    assert report.sharpe == pytest.approx(math.sqrt(252) * 0.025 / sd, rel=1e-13)
    assert report.sortino == pytest.approx(math.sqrt(252) * 0.025 / (0.2 / math.sqrt(2)))


def test_peak_resets_and_drawdown_survives_recovery():
    report = summarize_performance(100, [day(95), day(120), day(90), day(130)])
    assert report.max_drawdown == -0.25
    assert report.net_return == pytest.approx(0.30)


def test_mixed_returns_include_flat_days_and_every_downside_observation():
    # -25%, flat, +50%, -50%. Two losses, four days, three sample degrees of freedom.
    report = summarize_performance(128, [day(v) for v in (96, 96, 144, 72)])
    mean = -0.25 / 4
    sd = math.sqrt((0.25**2 + 0.5**2 + 0.5**2 - 4 * mean**2) / 3)
    downside = math.sqrt((0.25**2 + 0.5**2) / 4)
    assert report.sharpe == pytest.approx(math.sqrt(252) * mean / sd)
    assert report.annualized_volatility == pytest.approx(math.sqrt(252) * sd)
    assert report.sortino == pytest.approx(math.sqrt(252) * mean / downside)
    assert report.net_return == 72 / 128 - 1
    assert report.max_drawdown == -0.5


def test_round_trip_counts_both_sides_and_checks_the_reported_cost():
    buy = day(99, fill_notional_usd=99, commission_usd=1, total_cost_usd=1)
    sell = day(98, fill_notional_usd=99, commission_usd=1, total_cost_usd=1)
    report = summarize_performance(100, [buy, sell])
    assert report.turnover == pytest.approx(1.99)
    assert report.net_return == pytest.approx(-0.02)
    assert report.total_cost_usd == 2
    with pytest.raises(ValueError, match="disagrees"):
        summarize_performance(100, [buy, dict(sell, total_cost_usd=0)])


def test_sample_size_constant_returns_and_absent_downside():
    single = summarize_performance(100, [day(90)])
    assert single.sharpe is single.annualized_volatility is None
    assert single.sortino == pytest.approx(-math.sqrt(252))
    flat = summarize_performance(100, [day(100), day(100)])
    assert flat.annualized_volatility == flat.max_drawdown == flat.turnover == 0
    assert flat.sharpe is flat.sortino is None
    rising = summarize_performance(100, [day(125), day(156.25)])
    assert rising.sharpe is rising.sortino is None
    assert rising.annualized_volatility == 0
    gains = summarize_performance(100, [day(125), day(150)])
    assert gains.sharpe > 0
    assert gains.sortino is None


def test_costs_and_gross_turnover_use_actual_fills_and_prior_equity():
    # Synthetic receipts, with net equity already marked after fees.
    buy = day(110, fill_notional_usd=50, commission_usd=1, bid_ask_spread_usd=0.5,
              slippage_usd=0.1, fx_conversion_usd=0.25, total_cost_usd=1.85)
    sell = day(105, fill_notional_usd=20, commission_usd=1, bid_ask_spread_usd=0.2,
               slippage_usd=0.05, fx_conversion_usd=0.1, total_cost_usd=1.35)
    report = summarize_performance(100, [buy, day(120), sell])
    assert report.net_return == pytest.approx(0.05)
    assert report.turnover == pytest.approx(50 / 100 + 20 / 120)
    assert report.commission_usd == 2
    assert report.bid_ask_spread_usd == pytest.approx(0.7)
    assert report.slippage_usd == pytest.approx(0.15)
    assert report.fx_conversion_usd == pytest.approx(0.35)
    assert report.total_cost_usd == pytest.approx(3.2)


def test_component_ledger_carry_in_does_not_invent_entry_or_exit():
    config = CostConfig(
        account_currency="USD", instrument_currency="USD", starting_equity_usd=100,
        commission_per_order_usd=0, commission_per_share_usd=0, commission_minimum_usd=0,
        half_spread_bps=0, slippage_volatility_multiplier=0, slippage_reference_notional_usd=1,
    )
    carried = apply_day(
        AccountState(equity=100, position_pct=0.1), prev_close=10,
        open_price=10, close_price=12, target_pct=0.1, cost_config=config,
    )
    report = summarize_performance(100, [asdict(carried)])
    assert report.turnover == report.total_cost_usd == 0
    assert report.net_return == pytest.approx(0.02)


@pytest.mark.parametrize("opening, days", [
    (0, [day(1)]), (False, [day(1)]), (math.inf, [day(1)]), (1, []),
    (1, [None]), (1, [{"equity": 1}]), (1, [day(0)]), (1, [day(math.nan)]),
    (1, [day(1, fill_notional_usd=-1)]), (1, [day(1, commission_usd=None)]),
    (1, [day(1, bid_ask_spread_usd=-1)]), (1, [day(1, slippage_usd="0")]),
    (1, [day(1, fx_conversion_usd=math.inf)]), (1, [day(1, total_cost_usd=1)]),
    (1, [day(1, commission_usd=1)]), (1, [day(10**500)]), (1e-200, [day(1e200)]),
    (1, [day(1), day(1e308)]),
])
def test_invalid_paths_are_rejected(opening, days):
    with pytest.raises(ValueError):
        summarize_performance(opening, days)
