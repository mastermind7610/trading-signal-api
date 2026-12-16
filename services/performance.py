"""Offline statistics for one USD paper account, independent of any success rule."""

import math
import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

_ANNUALIZER = math.sqrt(252)
_COST_FIELDS = ("commission_usd", "bid_ask_spread_usd", "slippage_usd", "fx_conversion_usd")


@dataclass(frozen=True)
class Performance:
    """Full-precision metrics. Returns and signed drawdown are decimal fractions."""

    daily_returns: tuple[float, ...]
    net_return: float
    sharpe: float | None
    sortino: float | None
    max_drawdown: float
    annualized_volatility: float | None
    turnover: float
    commission_usd: float
    bid_ask_spread_usd: float
    slippage_usd: float
    fx_conversion_usd: float
    total_cost_usd: float


def _amount(value: object, field: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be numeric")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} is out of range") from exc
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"invalid {field}")
    return value


def _total(values: Iterable[float]) -> float:
    try:
        return math.fsum(values)
    except OverflowError as exc:
        raise ValueError("performance total is out of range") from exc


def _annualized_ratio(mean: float, deviation: float | None) -> float | None:
    if not deviation:
        return None
    ratio = mean / deviation * _ANNUALIZER
    if not math.isfinite(ratio):
        raise ValueError("performance ratio is out of range")
    return ratio


def summarize_performance(
    opening_equity: float, days: Iterable[Mapping[str, object]]
) -> Performance:
    """Summarize chronological component days, after date and ledger validation.

    Use net closing equity directly, with no second cost deduction or assumed
    liquidation. Each day supplies equity, unsigned fill_notional_usd and all
    four cost fields from DayResult. Turnover sums both sides of trading as
    fractions of prior closing equity. Sharpe and volatility use sample SD.
    Sortino uses the RMS shortfall below zero over *all* days, including
    zero shortfall on gains. A missing or zero denominator gives None.
    """
    opening = _amount(opening_equity, "opening_equity", positive=True)
    previous = peak = opening
    drawdown = 0.0
    returns = []
    turnover = []
    costs = {field: [] for field in _COST_FIELDS}
    for day in days:
        if not isinstance(day, Mapping):
            raise ValueError("expected a component day")
        equity = _amount(day.get("equity"), "equity", positive=True)
        traded = _amount(day.get("fill_notional_usd"), "fill_notional_usd")
        parts = {field: _amount(day.get(field), field) for field in _COST_FIELDS}
        total = _total(parts.values())
        if not traded and total:
            raise ValueError("costs without a fill")
        if "total_cost_usd" in day:
            reported = _amount(day["total_cost_usd"], "total_cost_usd")
            if not math.isclose(reported, total, rel_tol=1e-12):
                raise ValueError("total_cost_usd disagrees with cost components")
        for field, amount in parts.items():
            costs[field].append(amount)

        returns.append(_amount(equity / previous, "equity ratio", positive=True) - 1)
        turnover.append(_amount(traded / previous, "turnover"))
        peak = max(peak, equity)
        drawdown = min(drawdown, equity / peak - 1)
        previous = equity

    if not returns:
        raise ValueError("at least one closing equity is required")
    mean = statistics.mean(returns)
    sd = statistics.stdev(returns) if len(returns) > 1 else None
    downside = math.sqrt(math.fsum(min(r, 0.0) ** 2 for r in returns) / len(returns))
    volatility = _amount(sd * _ANNUALIZER, "volatility") if sd is not None else None
    totals = {field: _total(values) for field, values in costs.items()}
    return Performance(
        daily_returns=tuple(returns),
        net_return=_amount(previous / opening, "net equity ratio", positive=True) - 1,
        sharpe=_annualized_ratio(mean, sd),
        sortino=_annualized_ratio(mean, downside),
        max_drawdown=drawdown,
        annualized_volatility=volatility,
        turnover=_total(turnover),
        total_cost_usd=_total(totals.values()),
        **totals,
    )
