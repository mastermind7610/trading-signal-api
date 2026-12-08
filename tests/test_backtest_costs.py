import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from main import app
from routes import backtest as backtest_route
from services import backtest
from services.costs import CostConfig, fill_costs


def config(**overrides):
    values = {
        "account_currency": "CAD",
        "instrument_currency": "USD",
        "starting_equity_usd": 10000,
        "commission_per_order_usd": 2,
        "commission_per_share_usd": 0.01,
        "commission_minimum_usd": 3,
        "half_spread_bps": 5,
        "slippage_volatility_multiplier": 0.1,
        "slippage_reference_notional_usd": 1000,
        "fx_spread_bps": 10,
    }
    values.update(overrides)
    return CostConfig(**values)


def test_four_components_and_no_trade():
    result = fill_costs(config(), notional_usd=1000, price=100, volatility=0.02)
    assert result == pytest.approx(
        {"commission": 3, "bid_ask_spread": 0.5, "slippage": 2, "fx_conversion": 1}
    )
    assert sum(fill_costs(config(), notional_usd=0, price=100, volatility=0.02).values()) == 0


def test_slippage_scales_with_volatility_and_order_size():
    small = fill_costs(config(), notional_usd=1000, price=100, volatility=0.02)
    large = fill_costs(config(), notional_usd=4000, price=100, volatility=0.04)
    assert large["slippage"] == pytest.approx(small["slippage"] * 16)


def test_usd_account_has_no_fx_by_default_and_cad_requires_explicit_fee():
    usd = config(account_currency="USD", fx_spread_bps=None)
    assert fill_costs(usd, notional_usd=1000, price=100, volatility=0)["fx_conversion"] == 0
    with pytest.raises(ValidationError, match="fx_spread_bps"):
        config(fx_spread_bps=None)


def test_commission_cap_and_minimum():
    capped = config(commission_maximum_usd=4)
    assert fill_costs(capped, notional_usd=50000, price=100, volatility=0)["commission"] == 4
    assert fill_costs(capped, notional_usd=100, price=100, volatility=0)["commission"] == 3


def test_benchmark_entry_and_exit_are_costed_in_usd(monkeypatch):
    monkeypatch.setattr(
        backtest,
        "generate_signal_from_features",
        lambda *a, **k: {"signal": "BUY", "confidence": 0.95},
    )
    prices = pd.DataFrame({"Open": [100.0] * 60, "Close": [100.0] * 60})
    result = backtest.run_backtest("TEST", prices, cost_config=config())
    assert result["cost_model"] == "components_v1"
    assert result["return_currency"] == "USD"
    assert result["trades"] == 1
    assert result["strategy"]["costs"]["commission"] == pytest.approx(6)
    for name in ("strategy", "buy_and_hold"):
        report = result[name]
        assert report["gross_return"] == pytest.approx(0)
        assert report["net_liquidated_return"] < 0
        assert report["costs"]["commission"] >= 6  # both entry and liquidation
        assert report["costs"]["bid_ask_spread"] > 0
        assert report["costs"]["fx_conversion"] > 0
        assert report["costs"]["total"] == pytest.approx(
            sum(value for key, value in report["costs"].items() if key != "total")
        )
        assert report["net_liquidated_return"] == pytest.approx(-report["costs"]["total"] / 10000)


def test_benchmark_begins_at_next_open_and_legacy_unchanged(monkeypatch):
    monkeypatch.setattr(
        backtest,
        "generate_signal_from_features",
        lambda *a, **k: {"signal": "HOLD", "confidence": 0.5},
    )
    prices = pd.DataFrame(
        {"Open": [100.0] * 55 + [200.0, 200.0], "Close": [100.0] * 55 + [200.0, 200.0]}
    )
    result = backtest.run_backtest("TEST", prices, cost_config=config())
    assert result["buy_and_hold"]["gross_return"] == pytest.approx(0)
    assert result["buy_and_hold"]["net_liquidated_return"] < 0
    assert backtest.run_backtest("TEST", prices)["buy_and_hold_return"] == 1


def test_api_legacy_fallback_and_incomplete_configuration(monkeypatch):
    monkeypatch.setattr(
        backtest_route,
        "get_price_data",
        lambda *a, **k: pd.DataFrame({"Open": [100.0], "Close": [100.0]}),
    )
    client = TestClient(app)
    legacy = client.post("/backtest", json={"symbol": "AAPL"})
    assert legacy.status_code == 200
    assert legacy.json()["cost_model"] == "legacy_flat"
    invalid = client.post("/backtest", json={"symbol": "AAPL", "cost_config": {}})
    assert invalid.status_code == 422


def test_api_exposes_component_results(monkeypatch):
    prices = pd.DataFrame({"Open": [100.0] * 60, "Close": [100.0] * 60})
    monkeypatch.setattr(backtest_route, "get_price_data", lambda *a, **k: prices)
    response = TestClient(app).post(
        "/backtest", json={"symbol": "AAPL", "cost_config": config().model_dump()}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["cost_model"] == "components_v1"
    assert body["return_currency"] == "USD"
    assert body["buy_and_hold"]["costs"]["fx_conversion"] > 0
    assert body["buy_and_hold_return"] == body["buy_and_hold"]["net_liquidated_return"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1])
def test_invalid_slippage_input_is_rejected(value):
    with pytest.raises(ValueError):
        fill_costs(config(), notional_usd=1000, price=100, volatility=value)
