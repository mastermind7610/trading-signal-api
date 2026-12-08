"""Explicit, USD-denominated per-fill transaction cost components."""

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CostConfig(BaseModel):
    """User-supplied assumptions; no broker-specific rates are inferred."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    account_currency: Literal["CAD", "USD"]
    instrument_currency: Literal["USD"]
    starting_equity_usd: float = Field(gt=0)
    commission_per_order_usd: float = Field(ge=0)
    commission_per_share_usd: float = Field(ge=0)
    commission_minimum_usd: float = Field(ge=0)
    commission_maximum_usd: float | None = Field(default=None, ge=0)
    half_spread_bps: float = Field(ge=0, lt=10000)
    slippage_volatility_multiplier: float = Field(ge=0)
    slippage_reference_notional_usd: float = Field(gt=0)
    fx_spread_bps: float | None = Field(default=None, ge=0, lt=10000)

    @model_validator(mode="after")
    def validate_costs(self):
        if self.account_currency == "CAD" and self.fx_spread_bps is None:
            raise ValueError("fx_spread_bps is required for a CAD account")
        if self.account_currency == "USD" and self.fx_spread_bps not in (None, 0):
            raise ValueError("USD-to-USD trades cannot have an FX conversion fee")
        if (
            self.commission_maximum_usd is not None
            and self.commission_maximum_usd < self.commission_minimum_usd
        ):
            raise ValueError("commission maximum cannot be below its minimum")
        return self


def fill_costs(
    config: CostConfig, *, notional_usd: float, price: float, volatility: float
) -> dict[str, float]:
    """Costs in USD; CAD accounts convert on every buy and sale.

    Half-spread and FX rates are basis points per side. Slippage is an
    illustrative square-root impact proxy using signal-day daily volatility.
    """
    if not all(math.isfinite(x) for x in (notional_usd, price, volatility)):
        raise ValueError("fill inputs must be finite")
    if notional_usd < 0 or price <= 0 or volatility < 0:
        raise ValueError("invalid fill notional, price or volatility")
    if notional_usd == 0:
        return dict.fromkeys(("commission", "bid_ask_spread", "slippage", "fx_conversion"), 0.0)

    commission = max(
        config.commission_minimum_usd,
        config.commission_per_order_usd + config.commission_per_share_usd * notional_usd / price,
    )
    if config.commission_maximum_usd is not None:
        commission = min(commission, config.commission_maximum_usd)
    spread = notional_usd * config.half_spread_bps / 10000
    slippage = (
        notional_usd
        * config.slippage_volatility_multiplier
        * volatility
        * math.sqrt(notional_usd / config.slippage_reference_notional_usd)
    )
    fx = notional_usd * (config.fx_spread_bps or 0) / 10000
    costs = {
        "commission": commission,
        "bid_ask_spread": spread,
        "slippage": slippage,
        "fx_conversion": fx,
    }
    if not all(math.isfinite(value) for value in costs.values()):
        raise ValueError("calculated costs must be finite")
    return costs
