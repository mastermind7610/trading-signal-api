"""One day of paper-trading accounting, by the same rules as the backtest.

The backtest replays history in one loop. The daily pipeline has to do the
same sums one day at a time, carrying the account forward between runs, so
the step lives here as a pure function: no I/O, no market data, no signal
logic. tests/test_ledger.py replays whole histories through it and requires
the result to match services.backtest.run_backtest.
"""

import math
from dataclasses import dataclass

from services.backtest import DEFAULT_TRADING_COST_PCT
from services.costs import CostConfig, fill_costs


@dataclass(frozen=True)
class AccountState:
    """A paper account at a day's close."""

    equity: float
    # The last target fraction (0.0 = all cash).
    position_pct: float = 0.0
    cash: float | None = None
    shares: float | None = None
    cost_model: str = "legacy_flat"


@dataclass(frozen=True)
class DayResult:
    """What one trading day did to the account."""

    # Fraction of the account in the stock before and after the fill at the open.
    position_before: float
    position_after: float
    # Size of the fill and what it cost, both as fractions of the account.
    traded_pct: float
    traded: bool
    cost_pct: float
    daily_return: float
    # The account at the close.
    equity: float
    position_value: float
    cash: float
    cost_model: str = "legacy_flat"
    return_currency: str | None = None
    fill_side: str | None = None
    fill_notional_usd: float | None = None
    fill_volatility: float | None = None
    commission_usd: float | None = None
    bid_ask_spread_usd: float | None = None
    slippage_usd: float | None = None
    fx_conversion_usd: float | None = None
    total_cost_usd: float | None = None
    shares: float | None = None
    cost_config: dict | None = None
    component_mode_started: bool = False

    @property
    def state(self) -> AccountState:
        """The account to carry into the next day."""
        if self.cost_model == "legacy_flat":
            return AccountState(equity=self.equity, position_pct=self.position_after)
        return AccountState(
            equity=self.equity, position_pct=self.position_after,
            cash=self.cash, shares=self.shares, cost_model=self.cost_model,
        )


def _require_positive_price(name: str, value: float) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive, finite price.")


def apply_day(
    state: AccountState,
    *,
    prev_close: float,
    open_price: float,
    close_price: float,
    target_pct: float,
    trading_cost_pct: float = DEFAULT_TRADING_COST_PCT,
    cost_config: CostConfig | None = None,
    volatility: float | None = None,
) -> DayResult:
    """Advance the account by one trading day.

    `state` is the account at the previous close and `target_pct` is the
    position the previous day's signal asked for. The old position is held
    overnight, the order fills at today's open, and the new position is held
    to today's close. Changing the position pays `trading_cost_pct` on the
    fraction of the account traded.

    Without a cost config this follows the legacy backtest's target-fraction
    accounting. With a config, cash and shares are carried between days and
    actual fills pay the shared per-fill costs.
    """
    _require_positive_price("prev_close", prev_close)
    _require_positive_price("open_price", open_price)
    _require_positive_price("close_price", close_price)

    if not 0.0 <= target_pct <= 1.0:
        raise ValueError("target_pct must be between 0 and 1.")

    if trading_cost_pct < 0:
        raise ValueError("trading_cost_pct cannot be negative.")

    if cost_config is not None:
        return _apply_component_day(
            state, prev_close=prev_close, open_price=open_price,
            close_price=close_price, target_pct=target_pct,
            config=cost_config, volatility=volatility,
        )
    if state.cost_model == "components_v1":
        raise ValueError("A component-mode ledger requires a cost config.")

    held = state.position_pct

    # Same arithmetic, in the same order, as the loop in run_backtest.
    overnight_return = (open_price / prev_close) - 1
    open_to_close_return = (close_price / open_price) - 1
    cost_pct = abs(target_pct - held) * trading_cost_pct
    daily_return = held * overnight_return + target_pct * open_to_close_return - cost_pct

    equity = state.equity * (1 + daily_return)
    position_value = target_pct * equity

    return DayResult(
        position_before=held,
        position_after=target_pct,
        traded_pct=abs(target_pct - held),
        traded=target_pct != held,
        cost_pct=cost_pct,
        daily_return=daily_return,
        equity=equity,
        position_value=position_value,
        cash=equity - position_value,
    )


def _apply_component_day(
    state: AccountState, *, prev_close: float, open_price: float,
    close_price: float, target_pct: float, config: CostConfig,
    volatility: float | None,
) -> DayResult:
    """Advance USD cash and shares using the same fill rules as the backtest."""
    if not math.isfinite(state.equity) or state.equity <= 0:
        raise ValueError("portfolio equity must remain positive and finite")
    started = state.cost_model != "components_v1"
    if started:
        cash = state.cash if state.cash is not None else state.equity * (1 - state.position_pct)
        shares = (state.equity - cash) / prev_close
    else:
        if state.cash is None or state.shares is None:
            raise ValueError("component-mode ledger requires cash and shares")
        cash, shares = state.cash, state.shares

    parts = dict.fromkeys(("commission", "bid_ask_spread", "slippage", "fx_conversion"), 0.0)
    change = 0.0
    used_volatility = None
    if target_pct != state.position_pct:
        open_equity = cash + shares * open_price
        if not math.isfinite(open_equity) or open_equity <= 0:
            raise ValueError("portfolio equity must remain positive and finite")
        change = target_pct * open_equity - shares * open_price
        if abs(change) < 1e-10:
            change = 0.0
        if change:
            if volatility is None or not math.isfinite(volatility) or volatility < 0:
                raise ValueError("fill volatility must be non-negative and finite")
            used_volatility = volatility
            if change > 0:
                if cash <= 0:
                    change = 0.0
                else:
                    def costs(notional: float) -> float:
                        return sum(fill_costs(config, notional_usd=notional,
                                              price=open_price, volatility=volatility).values())

                    if costs(1e-12) >= cash:
                        raise ValueError(
                            "account equity is insufficient to pay the entry commission"
                        )
                    low, high = 0.0, cash
                    for _ in range(64):
                        mid = (low + high) / 2
                        if mid + costs(mid) <= cash:
                            low = mid
                        else:
                            high = mid
                    change = min(change, low)
            if change:
                parts = fill_costs(config, notional_usd=abs(change), price=open_price,
                                   volatility=volatility)
                cash -= change + sum(parts.values())
                shares += change / open_price
            else:
                used_volatility = None

    position_value = shares * close_price
    equity = cash + position_value
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("portfolio equity must remain positive and finite")
    total = sum(parts.values())
    return DayResult(
        position_before=state.position_pct, position_after=target_pct,
        traded_pct=abs(change) / state.equity, traded=bool(change),
        cost_pct=total / state.equity, daily_return=equity / state.equity - 1,
        equity=equity, position_value=position_value, cash=cash,
        cost_model="components_v1", return_currency="USD",
        fill_side=("buy" if change > 0 else "sell") if change else None,
        fill_notional_usd=abs(change), fill_volatility=used_volatility,
        commission_usd=parts["commission"], bid_ask_spread_usd=parts["bid_ask_spread"],
        slippage_usd=parts["slippage"], fx_conversion_usd=parts["fx_conversion"],
        total_cost_usd=total, shares=shares, cost_config=config.model_dump(),
        component_mode_started=started,
    )
