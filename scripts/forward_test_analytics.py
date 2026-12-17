"""Produce an offline, evidence-gated comparison for the four registered accounts.

Only local JSON and the frozen checkout are read. A numerical comparison cannot
establish prospective execution or certify the origin of the data.
"""

import json
import math
from dataclasses import asdict
from datetime import date
from itertools import pairwise
from statistics import mean, stdev

from pipeline.ledger import AccountState, apply_day
from scripts import forward_test_readiness as readiness
from services.costs import CostConfig
from services.performance import Performance, summarize_performance


def _entry_volatility(item, first):
    """Use an archived signal input even if the strategy stayed in cash.

    A later download can corroborate the recorded input, never supply it.
    """
    fill_sigma = first.get("day", first)["fill_volatility"]
    if "benchmark_input" in item:
        source = item["benchmark_input"]
        if not isinstance(source, dict) or source.get("signal_date") != first["signal_date"]:
            raise ValueError("benchmark input must be dated at the preceding close")
        sigma = source.get("rolling_volatility")
        if not readiness._finite(sigma) or sigma < 0:
            raise ValueError("invalid prior-close benchmark volatility")
        if fill_sigma is not None and sigma != fill_sigma:
            raise ValueError("benchmark volatility disagrees with the first fill")
    elif fill_sigma is not None:
        sigma = fill_sigma
    else:
        return None

    # Twenty simple returns require twenty-one consecutive closes, all
    # strictly before the benchmark purchase. Ignore every in-window bar.
    prices = {bar["date"]: bar.get("close") for bar in item["bars"]
              if bar["date"] <= first["signal_date"]}
    closes = [prices.get(d.isoformat()) for d in readiness.WARMUP[-21:]]
    if None not in closes:
        returns = [float(b) / a - 1 for a, b in pairwise(closes)]
        if not all(math.isfinite(r) for r in returns):
            raise ValueError("non-finite return in prior-close history")
        check = stdev(returns)
        if not math.isclose(sigma, check, rel_tol=readiness.PRICE_REL_TOL, abs_tol=1e-7):
            raise ValueError("benchmark volatility differs from prior-close history")
    return sigma


def _benchmark(equity, entries, config, sigma):
    """Start in cash. The frozen engine trades only when the target changes."""
    state = AccountState(equity=equity)
    for i, entry in enumerate(entries):
        day = apply_day(
            state, prev_close=entry["prev_close"], open_price=entry["open_price"],
            close_price=entry["close_price"], target_pct=1.0, cost_config=config,
            volatility=sigma if i == 0 else None,
        )
        if i == 0 and day.fill_side != "buy":
            raise ValueError("benchmark could not enter at first open")
        yield asdict(day)
        state = day.state


def _pair(strategy: Performance, benchmark: Performance) -> dict:
    difference = None
    if strategy.sharpe is not None and benchmark.sharpe is not None:
        difference = strategy.sharpe - benchmark.sharpe
    return {
        "strategy_return": strategy.net_return,
        "benchmark_return": benchmark.net_return,
        "return_difference": strategy.net_return - benchmark.net_return,
        "strategy_sharpe": strategy.sharpe,
        "benchmark_sharpe": benchmark.sharpe,
        "sharpe_difference": difference,
    }


def _diagnostics(account: Performance) -> dict:
    return {key: value for key, value in asdict(account).items()
            if key not in {"daily_returns", "net_return", "sharpe"}}


def _medians(pairs):
    # Never shrink the sample by dropping an account with an undefined ratio.
    results = {}
    for key in pairs[readiness.SYMBOLS[0]]:
        values = [pairs[symbol][key] for symbol in readiness.SYMBOLS]
        # For the four registered accounts, average the middle two without
        # overflowing the intermediate sum of two large finite values.
        results[key] = mean(sorted(values)[1:3]) if None not in values else None
    return results


def _registered_rule(pairs, medians):
    """Call only for a complete window. No diagnostic is a decision input."""
    delta = medians["sharpe_difference"]
    if delta is None:
        return {"status": "INCONCLUSIVE", "reason": "Undefined required Sharpe ratio."}
    wins = sum(pairs[s]["sharpe_difference"] > 0 for s in readiness.SYMBOLS)
    return {
        "status": "MET" if delta > 0 and wins >= 3 else "NOT_MET",
        "positive_median": delta > 0,
        "strict_wins": wins,
    }


def evaluate(evidence, as_of: date, *, integrity=None) -> dict:
    """Calculate an as-of report without modifying evidence or running the pipeline."""
    status, checks = readiness.validate(evidence, as_of, integrity=integrity)
    cutoff = min(as_of, readiness.END)
    report = {
        "schema_version": 1,
        "frozen_commit": readiness.FROZEN_COMMIT,
        "through": cutoff.isoformat(),
        "status": status,
        "checks": checks,
        "registered_rule": {"status": "INCONCLUSIVE"},
        "scope": ("Offline calculation only. Verify prospective job records, broker assumptions, "
                  "price vintages and interruptions independently before interpreting the rule."),
    }
    if status != "PASS":
        return report

    # Read only the exact validated sessions. Neither legacy nor post-cutoff
    # entries contribute returns or costs, regardless of export order.
    dates = [d for d in evidence["expected_sessions"] if d <= cutoff.isoformat()]
    config = CostConfig.model_validate(evidence["cost_config"], strict=True)
    pairs, diagnostics, inputs = {}, {}, {}
    review = []
    for symbol in readiness.SYMBOLS:
        item = evidence["symbols"][symbol]
        by_date = {entry["trade_date"]: entry for entry in item["ledger"]}
        records = {d: by_date[d] for d in dates}
        for d, _, _ in readiness.price_rescalings(records):
            review.append(f"{symbol} {d}")
        opening = item["opening_state"]
        equity = opening["equity"]
        try:
            sigma = _entry_volatility(item, records[dates[0]])
            if sigma is None:
                checks.append(("BLOCKED", f"{symbol}: missing prior-close benchmark_input."))
                continue
            strategy = summarize_performance(
                equity, (entry.get("day", entry) for entry in records.values())
            )
            benchmark = summarize_performance(
                equity, _benchmark(equity, records.values(), config, sigma)
            )
        except (ArithmeticError, ValueError) as exc:
            checks.append(("FAIL", f"{symbol}: cannot calculate paired analytics: {exc}"))
            continue
        pairs[symbol] = _pair(strategy, benchmark)
        diagnostics[symbol] = {
            "strategy": _diagnostics(strategy), "benchmark": _diagnostics(benchmark),
        }
        inputs[symbol] = {
            "opening_state": {
                k: opening[k] for k in ("equity", "cash", "position_value", "shares")
            },
            "new_account": item.get("new_account", False),
            "benchmark_entry_volatility": sigma,
        }

    if len(pairs) != len(readiness.SYMBOLS):
        report["status"] = "FAIL" if any(s == "FAIL" for s, _ in checks) else "BLOCKED"
        return report
    medians = _medians(pairs)
    report.update(
        sessions=dates, cost_config=config.model_dump(), inputs=inputs,
        paired_metrics=pairs, medians=medians, supplementary=diagnostics,
    )
    if review:
        # A cash strategy can be unaffected while the benchmark holds shares.
        # Keep the matched marks visible, but never silently certify rescaled units.
        report["status"] = "BLOCKED"
        checks.append(("BLOCKED", "Provisional marks. Review price rescaling for both accounts "
                       "on " + ", ".join(review)))
    elif cutoff < readiness.END:
        report["registered_rule"] = {"status": "PENDING", "reason": "Window incomplete."}
    else:
        report["registered_rule"] = _registered_rule(pairs, medians)
    return report


def main(argv=None):
    args = readiness.parse_args(__doc__, argv)
    if not args.rehearsal and args.as_of >= readiness.exchange_today():
        report = {"status": "BLOCKED", "reason": "Choose a completed day or use --rehearsal."}
    else:
        try:
            evidence = readiness.read_evidence(args.evidence)
        except (OSError, ValueError, RecursionError):
            report = {"status": "BLOCKED", "reason": "Cannot read valid JSON evidence."}
        else:
            report = evaluate(evidence, args.as_of)
    print(json.dumps({"rehearsal": args.rehearsal, **report}, indent=2, allow_nan=False))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
