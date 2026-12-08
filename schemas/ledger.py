from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from schemas.common import ErrorResponse


class LedgerEntryResponse(BaseModel):
    """One trading day of a symbol's paper account."""

    trade_date: date = Field(
        description="The trading day: the order filled at its open and the account "
        "is valued at its close."
    )
    signal_date: date = Field(
        description="The previous trading day, whose close produced the signal."
    )
    signal: str = Field(description="BUY, SELL or HOLD, as `/signal` reports it.")
    confidence: float = Field(description="0.5 to 0.95, as `/signal` reports it.")
    reason: str = Field(description="Reason code for the signal, as `/signal` reports it.")
    prev_close: float = Field(description="Close on `signal_date`.")
    open_price: float = Field(description="Open on `trade_date`, where the order filled.")
    close_price: float = Field(description="Close on `trade_date`.")
    position_before: float = Field(
        description="Previous target fraction, held overnight in the legacy model."
    )
    position_after: float = Field(
        description="New target fraction (0 to 0.10); actual exposure can drift."
    )
    traded_pct: float = Field(description="Size of the fill, as a fraction of the account.")
    traded: bool = Field(description="Whether the position changed.")
    cost_pct: float = Field(description="Trading cost paid, as a fraction of the account.")
    daily_return: float = Field(
        description="The account's return for the day, after costs, as a decimal."
    )
    equity: float = Field(description="Account value at the close.")
    position_value: float = Field(description="Part of `equity` held in the symbol.")
    cash: float = Field(description="Part of `equity` held in cash.")
    cost_model: str = Field(
        description="`legacy_flat` for flat costs or `components_v1` for fill costs."
    )
    return_currency: str | None = Field(
        description="USD for component accounting; unavailable for legacy entries."
    )
    fill_side: str | None = Field(description="`buy` or `sell`, or null without a fill.")
    fill_notional_usd: float | None = Field(
        description="Absolute fill notional in USD; zero without a component fill."
    )
    fill_volatility: float | None = Field(
        description="Signal-day volatility used for the fill, or null without a fill."
    )
    commission_usd: float | None = Field(description="Commission charged in USD.")
    bid_ask_spread_usd: float | None = Field(description="Half-spread cost in USD.")
    slippage_usd: float | None = Field(description="Slippage cost in USD.")
    fx_conversion_usd: float | None = Field(description="FX conversion fee in USD.")
    total_cost_usd: float | None = Field(description="Sum of the fill costs in USD.")
    shares: float | None = Field(description="Shares held at the close in component mode.")
    cost_config: dict | None = Field(
        description="Effective cost assumptions; unavailable for legacy entries."
    )
    component_mode_started: bool = Field(
        description="True on the first component-accounting entry for this symbol."
    )


class LedgerResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "symbol": "AAPL",
                    "entries": [
                        {
                            "trade_date": "2026-11-13",
                            "signal_date": "2026-11-12",
                            "signal": "BUY",
                            "confidence": 0.68,
                            "reason": "ma_crossover_bullish",
                            "prev_close": 354.88,
                            "open_price": 357.96,
                            "close_price": 356.27,
                            "position_before": 0.0,
                            "position_after": 0.04,
                            "traded_pct": 0.04,
                            "traded": True,
                            "cost_pct": 0.00004,
                            "daily_return": -0.000229,
                            "equity": 9997.71,
                            "position_value": 399.91,
                            "cash": 9597.8,
                            "cost_model": "legacy_flat",
                            "return_currency": None,
                            "fill_side": None,
                            "fill_notional_usd": None,
                            "fill_volatility": None,
                            "commission_usd": None,
                            "bid_ask_spread_usd": None,
                            "slippage_usd": None,
                            "fx_conversion_usd": None,
                            "total_cost_usd": None,
                            "shares": None,
                            "cost_config": None,
                            "component_mode_started": False,
                        }
                    ],
                }
            ]
        }
    )

    symbol: str = Field(description="Normalized (upper-cased) symbol.")
    entries: list[LedgerEntryResponse] = Field(
        description="Every recorded trading day, oldest first."
    )


# 422 is added by FastAPI.
LEDGER_ERROR_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Missing or invalid `X-API-Key` header."},
    404: {
        "model": ErrorResponse,
        "description": "The daily run has recorded no days for the symbol.",
    },
    503: {
        "model": ErrorResponse,
        "description": (
            "The ledger database could not be reached (retry after the "
            "`Retry-After` delay), or the database connection or the API key "
            "is not configured on the server."
        ),
    },
}
