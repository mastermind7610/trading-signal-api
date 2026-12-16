"""Inspect a local evidence export for the registered forward test.

This tool performs no market-data or database access and never writes evidence.
An independently obtained session list and exported data are inputs, not proof
of their own completeness or provenance.
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
from collections import Counter
from dataclasses import asdict, fields
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from pydantic import ValidationError

from pipeline.ledger import AccountState, DayResult, apply_day
from services.costs import CostConfig
from services.decisions import CONFIDENCE_MAX, CONFIDENCE_MIN, make_decision
from services.features import build_features
from services.signal import REQUIRED_FEATURE_COLUMNS, generate_signal_from_features

ROOT = Path(__file__).resolve().parents[1]
FROZEN_COMMIT = "5299752e3f6bf9d989d2b12a239a95697b1a2a5f"
FROZEN_FILES = (
    "services/signal.py", "services/features.py", "services/decisions.py",
    "services/costs.py", "services/data.py", "pipeline/cli.py",
    "pipeline/daily.py", "pipeline/ledger.py", "pipeline/repository.py",
    "pipeline/mongo_repository.py", "services/backtest.py",
)
SYMBOLS = ("SPY", "AAPL", "MSFT", "NVDA")
START = date(2027, 1, 1)
END = date(2027, 6, 30)
PREVIOUS_SESSION = date(2026, 12, 31)
DAY_FIELDS = frozenset(f.name for f in fields(DayResult))
LEGACY_TARGETS = frozenset(
    make_decision("BUY", cents / 100, 1.0)["position_pct"]
    for cents in range(round(100 * CONFIDENCE_MIN), round(100 * CONFIDENCE_MAX) + 1)
)
# Scheduled US equity sessions only. A surprise closure needs independent review.
# https://www.nyse.com/trade/hours-calendars (2027, January through June)
SCHEDULED_HOLIDAYS = {
    START, date(2027, 1, 18), date(2027, 2, 15),
    date(2027, 3, 26), date(2027, 5, 31), date(2027, 6, 18),
}
SCHEDULED_SESSIONS = {
    d for d in (START + timedelta(days=i) for i in range((END - START).days + 1))
    if d.weekday() < 5 and d not in SCHEDULED_HOLIDAYS
}
# The longest signal lookback is MA50 plus five sessions of slope. In the
# preceding quarter the only full scheduled closures are Thanksgiving and
# Christmas. Early closes still count.
WARMUP = sorted(
    d for d in (PREVIOUS_SESSION - timedelta(days=i) for i in range(92))
    if d.weekday() < 5 and d not in {date(2026, 11, 26), date(2026, 12, 25)}
)[-55:]
# Auto-adjusted prices are rescaled after every dividend or split, so one day's
# price differs between downloads. Prices from different downloads are compared
# as ratios, which the rescaling cancels out of. Downloaded values can carry
# single-precision rounding (about 6e-8 relative); 1e-5 (0.1 basis point)
# leaves margin for that and still detects a one-cent error on a $600 share.
PRICE_REL_TOL = 1e-5
# A rescaling of earlier prices outside this band is the size of a split, not
# of a dividend or a price revision.
SPLIT_SCALE_BAND = (0.8, 1.25)


def exchange_today(now: datetime | None = None) -> date:
    """The ledger accepts a US session only after the date changes in New York."""
    return (now or datetime.now(UTC)).astimezone(ZoneInfo("America/New_York")).date()


def _date(value):
    if not isinstance(value, str):
        raise ValueError("date must be an ISO YYYY-MM-DD string")
    try:
        result = date.fromisoformat(value)
    except ValueError:
        raise ValueError("date must be an ISO YYYY-MM-DD string") from None
    if result.isoformat() != value:
        raise ValueError("date must be an ISO YYYY-MM-DD string")
    return result


def _positive(value):
    return _finite(value) and value > 0


def _finite(value):
    if not isinstance(value, (float, int)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _config(raw):
    """Require explicit optional assumptions too; null explicitly means none."""
    if not isinstance(raw, dict):
        raise ValueError("cost config is absent or not an object")
    missing = set(CostConfig.model_fields) - raw.keys()
    if missing:
        raise ValueError("missing fields: " + ", ".join(sorted(missing)))
    try:
        return CostConfig.model_validate(raw, strict=True)
    except ValidationError as exc:
        # Do not echo arbitrary input values or unexpected keys to the console.
        issues = exc.errors(include_input=False, include_url=False)
        names = {name for err in issues for name in err["loc"] if name in CostConfig.model_fields}
        detail = ", ".join(sorted(names)) or "unexpected fields or incompatible assumptions"
        raise ValueError("invalid cost config: " + detail) from None


def _same_ratio(numerator, denominator, other_numerator, other_denominator):
    """Compare two price ratios; a common rescaling of either pair cancels out."""
    ratio = float(numerator) / denominator
    return _positive(ratio) and math.isclose(
        ratio, float(other_numerator) / other_denominator, rel_tol=PRICE_REL_TOL, abs_tol=0
    )


def _check_signals(symbol, bars, records):
    """Cross-check as much as a single independent download can establish.

    Features are trailing. The final trade day's bar is never an input, and
    each decision sees just the previous session's row, as in run_daily.
    """
    dates = sorted(records)
    history = []
    for d in reversed(WARMUP):
        if d not in bars:
            break  # Never compress a missing session into the lookback.
        history.append(d)
    inputs = history[::-1] + dates[:-1]
    if len(inputs) < 21:
        return "PASS", (f"Cross-checked 0/{len(dates)} signals. Short history leaves "
                        "signals and fill volatility unverified.")
    features = build_features(pd.DataFrame({"Close": [float(bars[d]["close"]) for d in inputs]}))
    checked = 0
    for i, d in enumerate(dates, start=len(history)):
        entry = records[d]
        day = entry.get("day", entry)
        if i >= 21 and day["traded"]:
            sigma = features.iloc[i - 1]["rolling_volatility"]
            if not math.isclose(sigma, day["fill_volatility"], rel_tol=PRICE_REL_TOL,
                                abs_tol=1e-7):
                return "FAIL", f"{d}: fill volatility differs from prior-close history."
        if i < len(WARMUP):
            continue
        if not all(math.isfinite(features[name].iat[i - 1]) for name in REQUIRED_FEATURE_COLUMNS):
            return "FAIL", f"{d}: non-finite signal inputs in prior-close history."
        expected = generate_signal_from_features(
            symbol, features.iloc[i - 1 : i], log_decision=False
        )
        if any(entry[name] != expected[name] for name in ("signal", "confidence")) or (
            "reason" in entry and entry["reason"] != expected["reason"]
        ):
            return "FAIL", f"{d}: signal, confidence or reason differs from prior-close history."
        checked += 1
    message = f"Cross-checked {checked}/{len(dates)} signals with 55 preceding closes."
    if checked < len(dates):
        # Allow accounting rehearsals on short prefixes. A final result must
        # never count unchecked early signals as evidence of the frozen rule.
        status = "BLOCKED" if dates[-1] == END else "PASS"
        return status, message + " Incomplete history leaves early signals unverified."
    return "PASS", message


def price_rescalings(records):
    """Yield material changes in the price basis, including days spent in cash."""
    ordered = sorted(records.items())
    for (_, prior), (d, entry) in zip(ordered, ordered[1:], strict=False):
        shares = prior.get("day", prior).get("shares")
        if not (_positive(entry.get("prev_close")) and _positive(prior.get("close_price"))
                and _finite(shares)):
            continue  # The field checks report the missing value.
        factor = float(entry["prev_close"]) / prior["close_price"]
        if not math.isclose(factor, 1, rel_tol=PRICE_REL_TOL, abs_tol=0):
            yield d, factor, shares


def _rescalings(symbol, records):
    """Check for earlier prices rescaled between consecutive component runs.

    Each run downloads history adjusted as of that day. After an ex-dividend
    date or a split, the previous close a run uses differs from the close the
    prior run recorded. The frozen ledger carries shares from the prior run
    unchanged, so a dividend is not credited and a split is not applied.
    """
    checks = []
    for d, factor, shares in price_rescalings(records):
        rescaled = f"{symbol} {d}: earlier prices were rescaled by {factor:.6g}"
        low, high = SPLIT_SCALE_BAND
        if shares <= 1e-9:
            checks.append(("PASS", f"{rescaled} while no shares were held; the carried "
                           "account is unaffected."))
        elif low < factor < high:
            checks.append(("PASS", f"{rescaled} (a dividend or price revision) while "
                           f"{shares:.6g} shares were held. The frozen ledger marks those "
                           "shares without the adjustment, so no dividend is credited; "
                           "disclose this date with the results."))
        else:
            checks.append(("FAIL", f"{rescaled} while {shares:.6g} shares were held, the size "
                           "of a split. The frozen ledger does not rescale carried shares, so "
                           "marked equity from this date is invalid; review before evaluating."))
    return checks


def _replay(opening, previous_target, config, records):
    """Check a complete, structurally valid export against the frozen daily step."""
    # Match DayResult.state exactly. A newly opened account starts in cash.
    state = AccountState(equity=opening["equity"], position_pct=previous_target)

    for d, entry in sorted(records.items()):
        day = entry.get("day", entry)
        target = make_decision(entry["signal"], entry["confidence"], 1.0)["position_pct"]
        try:
            result = apply_day(
                state, prev_close=entry["prev_close"], open_price=entry["open_price"],
                close_price=entry["close_price"], target_pct=target, cost_config=config,
                volatility=day["fill_volatility"],
            )
        except (ValueError, ArithmeticError) as exc:
            return "FAIL", f"{d}: cannot replay ledger: {exc}"

        # These are the very same inputs and frozen operations as the writer.
        # Even one changed bit of equity can give a flat account a finite Sharpe.
        # Config snapshots were compared separately after normalization.
        differences = [name for name, expected in asdict(result).items()
                       if name != "cost_config" and day[name] != expected]
        if differences:
            return "FAIL", f"{d}: ledger replay mismatch: " + ", ".join(differences)
        state = result.state
    return "PASS", f"Reconciled {len(records)} session(s) from opening equity through final close."


def _integrity():
    def git(*args):
        return subprocess.run(
            ["git", "--no-optional-locks", "--no-replace-objects", *args],
            # Partial clones must never fetch missing objects during validation.
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
            cwd=ROOT, capture_output=True, check=False,
        )

    blocked = ("BLOCKED", "Cannot compare frozen files. Check local Git history.")
    try:
        for options in (["--cached", FROZEN_COMMIT], [FROZEN_COMMIT, "HEAD"]):
            proc = git("diff", "--quiet", "--no-ext-diff", "--no-textconv",
                       *options, "--", *FROZEN_FILES)
            if proc.returncode == 1:
                return "FAIL", "Frozen files differ from registered commit in HEAD or index."
            if proc.returncode != 0:
                return blocked
        # A worktree diff trusts Git's index flags (e.g. assume-unchanged).
        # Compare each source file directly, allowing Windows line endings.
        tree = git("ls-tree", "-r", "--format=%(path) %(objectname)", FROZEN_COMMIT,
                   "--", *FROZEN_FILES)
        if tree.returncode:
            return blocked
        blobs = dict(line.rsplit(" ", 1) for line in tree.stdout.decode().splitlines())
        if blobs.keys() != set(FROZEN_FILES):
            return blocked
        for name, expected in blobs.items():
            path = ROOT / name
            if not path.is_file() or path.is_symlink():
                return "FAIL", f"Missing or linked frozen file: {name}."
            content = path.read_bytes().replace(b"\r\n", b"\n")
            header = f"blob {len(content)}\0".encode()
            if hashlib.sha1(header + content, usedforsecurity=False).hexdigest() != expected:
                return "FAIL", f"Frozen worktree file differs from registered commit: {name}."
    except OSError:
        return "BLOCKED", "Git or local files unavailable for the freeze check."
    return "PASS", "Frozen files match registered commit in HEAD, index and working tree."


def validate(evidence, as_of, integrity=None):
    """Return (status, checks); `integrity` can inject a local-Git check in tests."""
    checks = []

    def add(status, message):
        checks.append((status, message))

    add(*(integrity or _integrity)())
    if not isinstance(evidence, dict):
        add("FAIL", "Evidence must be a JSON object.")
        return "FAIL", checks

    try:
        config = _config(evidence.get("cost_config"))
    except ValueError as exc:
        config = None
        raw_config = evidence.get("cost_config")
        incomplete = (not isinstance(raw_config, dict)
                      or bool(set(CostConfig.model_fields) - raw_config.keys()))
        add("BLOCKED" if incomplete else "FAIL", f"Broker cost config incomplete or invalid: {exc}")
    else:
        add("PASS", "All cost fields are explicit and valid; broker provenance is not verified.")

    cutoff = min(as_of, END)
    sessions = []
    raw_sessions = evidence.get("expected_sessions")
    if not isinstance(raw_sessions, list) or not raw_sessions:
        add("BLOCKED", "Provide an independently sourced nonempty expected_sessions list.")
    else:
        try:
            sessions = [_date(value) for value in raw_sessions]
            if sessions != sorted(set(sessions)) or any(d < START or d > END for d in sessions):
                raise ValueError("dates must be unique, sorted and in the registered window")
            unexpected = sorted(set(sessions) - SCHEDULED_SESSIONS)
            if unexpected:
                raise ValueError(f"{unexpected[0]} is a weekend or scheduled holiday")
        except ValueError as exc:
            sessions = []
            add("FAIL", f"Invalid expected_sessions: {exc}")
        else:
            if as_of >= START and sessions[0] > as_of:
                add("BLOCKED", "Session evidence has no session through the as-of date.")
            else:
                add("PASS", "Session list supplied; source and completeness are not verified.")

    try:
        covered_through = _date(evidence.get("sessions_through"))
        if sessions and sessions[-1] > covered_through:
            add("FAIL", "A supplied session is later than sessions_through.")
        if as_of >= START and covered_through < cutoff:
            add("BLOCKED", "Session evidence does not claim coverage through the as-of date.")
        if sessions:
            missing = sorted(d for d in SCHEDULED_SESSIONS - set(sessions)
                             if d <= min(covered_through, cutoff))
            if missing:
                add("BLOCKED", f"Calendar omits {len(missing)} scheduled session(s) starting "
                    f"{missing[0]}. Verify exchange closures and coverage independently.")
    except ValueError:
        add("BLOCKED", "Provide sessions_through: the last date covered by the session list.")

    supplied = evidence.get("symbols")
    if not isinstance(supplied, dict):
        add("BLOCKED", "Symbol evidence is missing.")
        supplied = {}
    extra = set(supplied) - set(SYMBOLS)
    if extra:
        add("FAIL", f"Unregistered symbols supplied: {len(extra)}.")

    required_dates = {d for d in sessions if d <= as_of}
    first = sessions[0] if sessions else None
    if first and as_of < first:
        add("BLOCKED", f"First registered session {first} has not occurred as of {as_of}.")
    try:
        previous_session = _date(evidence.get("previous_session"))
        if previous_session >= START:
            raise ValueError("must precede the registered start")
        if previous_session != PREVIOUS_SESSION:
            add("BLOCKED", "Previous session differs from the scheduled 2026-12-31 close.")
    except ValueError as exc:
        previous_session = None
        add("BLOCKED", f"Previous completed session evidence unavailable or invalid: {exc}")
    first_snapshot = None
    for symbol in SYMBOLS:
        check_start = len(checks)
        item = supplied.get(symbol)
        if not isinstance(item, dict):
            add("BLOCKED", f"{symbol}: symbol evidence missing.")
            continue
        currency = item.get("instrument_currency")
        if currency is None:
            add("BLOCKED", f"{symbol}: instrument currency evidence missing.")
        elif currency != "USD":
            add("FAIL", f"{symbol}: instrument currency is not USD.")
        else:
            add("PASS", f"{symbol}: supplied instrument currency is USD.")

        bars = item.get("bars")
        if not isinstance(bars, list):
            add("BLOCKED", f"{symbol}: bar evidence missing.")
        else:
            bar_dates = []
            bar_prices = {}
            try:
                for bar in bars:
                    if not isinstance(bar, dict):
                        raise ValueError("each bar must be an object")
                    bar_date = _date(bar.get("date"))
                    if bar_date >= START and bar_date > cutoff:
                        continue
                    if WARMUP[0] <= bar_date < START and bar_date not in WARMUP:
                        raise ValueError(f"unexpected warm-up bar on {bar_date}")
                    if not _positive(bar.get("open")) or not _positive(bar.get("close")):
                        raise ValueError("each bar needs positive finite open and close")
                    bar_dates.append(bar_date)
                    bar_prices[bar_date] = bar
                if len(bar_dates) != len(set(bar_dates)):
                    raise ValueError("duplicate bar dates")
            except ValueError as exc:
                add("FAIL", f"{symbol}: invalid bars: {exc}")
            else:
                missing = sorted(required_dates - bar_prices.keys())
                unexpected = sorted(d for d in bar_dates if d >= START and d not in required_dates)
                if sessions and unexpected:
                    dates = ", ".join(map(str, unexpected))
                    add("FAIL", f"{symbol}: unexpected bar dates: {dates}")
                if missing:
                    add("FAIL", f"{symbol}: missing bars for " + ", ".join(map(str, missing)))
                elif not sessions:
                    add("BLOCKED", f"{symbol}: cannot assess bars without session evidence.")
                elif not unexpected:
                    add("PASS", f"{symbol}: supplied bars cover expected sessions through as-of.")
                if previous_session and previous_session not in bar_prices:
                    add("BLOCKED", f"{symbol}: previous-session bar missing.")

        if not isinstance(bars, list):
            bar_prices = {}

        ledger = item.get("ledger")
        if not isinstance(ledger, list):
            add("BLOCKED", f"{symbol}: ledger evidence missing.")
            continue
        entries = []
        records = {}
        try:
            for entry in ledger:
                if not isinstance(entry, dict):
                    raise ValueError("entry must be an object")
                trade_date = _date(entry.get("trade_date"))
                if trade_date >= START and trade_date > cutoff:
                    continue
                day = entry.get("day", entry)
                if not isinstance(day, dict):
                    raise ValueError("day must be an object")
                if "day" in entry and (DAY_FIELDS.intersection(entry) or day.keys() & entry.keys()):
                    raise ValueError("cannot mix nested and flattened ledger fields")
                if entry.get("symbol", symbol) != symbol:
                    raise ValueError("entry symbol does not match its group")
                if trade_date < START:
                    if not isinstance(day.get("component_mode_started", False), bool):
                        raise ValueError("invalid component-mode start marker")
                    if day.get("cost_model", "legacy_flat") not in ("legacy_flat", "components_v1"):
                        raise ValueError("unknown pre-test cost model")
                entries.append((trade_date, day))
                if trade_date >= START and day.get("cost_model") == "components_v1":
                    records[trade_date] = entry
        except ValueError as exc:
            add("FAIL", f"{symbol}: invalid ledger entry: {exc}")
            continue
        opening = item.get("opening_state")
        new_account = item.get("new_account", False)
        if not isinstance(new_account, bool):
            add("FAIL", f"{symbol}: new_account must be a boolean.")
        if new_account is True and any(d < START for d, _ in entries):
            add("FAIL", f"{symbol}: new account contradicts pre-test ledger entries.")
        previous_target = 0.0
        if not isinstance(opening, dict):
            add("BLOCKED", f"{symbol}: opening state evidence is missing.")
        else:
            opening_fields = ("equity", "cash", "position_value", "shares")
            if (not _positive(opening.get("equity"))
                    or any(not _finite(opening.get(name)) or opening[name] < 0
                           for name in opening_fields[1:])):
                add("FAIL", f"{symbol}: opening state has missing or invalid values.")
            else:
                # Coerce before arithmetic. Valid JSON integers can individually
                # fit in a double while their sum or product overflows it.
                value = float(opening["cash"]) + opening["position_value"]
                if not math.isclose(opening["equity"], value, rel_tol=1e-9, abs_tol=1e-8):
                    add("FAIL", f"{symbol}: opening equity does not match cash plus position.")
                # The frozen start infers shares from the first component entry's
                # previous close. A later download may have rescaled that close.
                first_record = records[min(records)] if records else {}
                reference = first_record.get("prev_close")
                if not _positive(reference):
                    reference = bar_prices.get(previous_session, {}).get("close")
                if _positive(reference) and not math.isclose(
                    opening["position_value"], float(opening["shares"]) * reference,
                    rel_tol=1e-9, abs_tol=1e-8,
                ):
                    add("FAIL", f"{symbol}: opening shares do not match previous-close value.")
                legacy = next((day for d, day in entries if d == previous_session), None)
                if legacy is not None:
                    if legacy.get("cost_model", "legacy_flat") != "legacy_flat":
                        add("FAIL", f"{symbol}: expected legacy model at previous close.")
                    # Legacy accounts mark the position at target. Once in
                    # component mode the actual weight may drift between fills.
                    if "position_after" not in legacy:
                        add("BLOCKED", f"{symbol}: legacy position_after is missing.")
                    else:
                        previous_target = legacy["position_after"]
                        if (not _finite(previous_target)
                                or previous_target not in LEGACY_TARGETS
                                or not math.isclose(opening["equity"] * previous_target,
                                                    opening["position_value"],
                                                    rel_tol=1e-9, abs_tol=1e-8)):
                            add("FAIL", f"{symbol}: legacy position_after is invalid or "
                                "inconsistent with the opening position.")
                    for name in ("equity", "cash", "position_value"):
                        if not _finite(legacy.get(name)) or legacy[name] != opening[name]:
                            add("FAIL", f"{symbol}: opening {name} differs from legacy ledger.")
                elif (new_account is not True or opening["shares"] != 0
                      or opening["position_value"] != 0
                      or opening["cash"] != opening["equity"]
                      or (config is not None and opening["equity"] != config.starting_equity_usd)):
                    add("BLOCKED", f"{symbol}: provide the previous legacy ledger entry. "
                        "Only a documented new cash account may declare new_account=true.")
        duplicates = sorted(d for d, n in Counter(d for d, _ in entries).items() if n > 1)
        if duplicates:
            add("FAIL", f"{symbol}: duplicate ledger entries: " + ", ".join(map(str, duplicates)))
        missing = sorted(required_dates - {d for d, _ in entries})
        if missing:
            add("FAIL", f"{symbol}: missing ledger entries: " + ", ".join(map(str, missing)))
        components = [(d, day) for d, day in entries if day.get("cost_model") == "components_v1"]
        starts = [(d, day) for d, day in entries if day.get("component_mode_started") is True]
        if any(d < START or day.get("cost_model") != "components_v1" for d, day in starts):
            add("FAIL", f"{symbol}: invalid component-mode start marker.")
        if any(d < START for d, _ in components):
            add("FAIL", f"{symbol}: component entry before registered window.")
        if sessions and any(d >= START and d not in required_dates for d, _ in entries):
            add("FAIL", f"{symbol}: ledger contains a date outside supplied sessions.")
        if any(day.get("cost_model", "legacy_flat") != "components_v1"
               for d, day in entries if d >= START):
            add("FAIL", f"{symbol}: legacy or unknown cost model in test window.")
        previous_snapshot = None
        for d, day in components:
            try:
                snapshot = _config(day.get("cost_config"))
            except ValueError as exc:
                add("FAIL", f"{symbol} {d}: invalid cost snapshot: {exc}")
            else:
                if first_snapshot is not None and snapshot != first_snapshot:
                    add("FAIL", f"{symbol} {d}: cost snapshots differ across symbols or entries.")
                if first_snapshot is None:
                    first_snapshot = snapshot
                if previous_snapshot is not None and snapshot != previous_snapshot:
                    add("FAIL", f"{symbol} {d}: component cost snapshots are inconsistent.")
                previous_snapshot = snapshot
                if config is not None and snapshot != config:
                    add("FAIL", f"{symbol} {d}: cost snapshot differs from supplied config.")
        for d, entry in records.items():
            day = entry.get("day", entry)
            required_finite = ("daily_return", "position_before", "position_after", "cash",
                               "position_value", "shares", "traded_pct", "cost_pct",
                               "fill_notional_usd", "commission_usd", "bid_ask_spread_usd",
                               "slippage_usd", "fx_conversion_usd", "total_cost_usd")
            bad = [name for name in required_finite if not _finite(day.get(name))]
            for name in ("fill_side", "fill_volatility", "component_mode_started"):
                if name not in day:
                    bad.append(name)
            if not isinstance(day.get("component_mode_started"), bool):
                bad.append("component_mode_started")
            if not _positive(day.get("equity")):
                bad.append("equity")
            for name in ("prev_close", "open_price", "close_price"):
                if not _positive(entry.get(name)):
                    bad.append(name)
            if entry.get("signal") not in ("BUY", "SELL", "HOLD"):
                bad.append("signal")
            confidence = entry.get("confidence")
            if (not _finite(confidence) or not CONFIDENCE_MIN <= confidence <= CONFIDENCE_MAX
                    or confidence != round(confidence, 2)
                    or (entry.get("signal") == "HOLD" and confidence != CONFIDENCE_MIN)):
                bad.append("confidence")
            try:
                signal_date = _date(entry.get("signal_date"))
            except ValueError:
                bad.append("signal_date")
                signal_date = None
            if not isinstance(day.get("traded"), bool):
                bad.append("traded")
            elif day["traded"] and day.get("fill_side") not in ("buy", "sell"):
                bad.append("fill_side")
            elif not day["traded"] and day.get("fill_side") is not None:
                bad.append("fill_side")
            if day.get("return_currency") != "USD":
                bad.append("return_currency")
            if day.get("traded") is True:
                if not _positive(day.get("fill_notional_usd")):
                    bad.append("fill_notional_usd")
                if not _finite(day.get("fill_volatility")) or day["fill_volatility"] < 0:
                    bad.append("fill_volatility")
            elif day.get("traded") is False:
                if day.get("fill_notional_usd") != 0:
                    bad.append("fill_notional_usd")
                if day.get("fill_volatility") is not None:
                    bad.append("fill_volatility")
            for name in ("traded_pct", "cost_pct",
                         "fill_notional_usd", "commission_usd", "bid_ask_spread_usd",
                         "slippage_usd", "fx_conversion_usd", "total_cost_usd"):
                if _finite(day.get(name)) and day[name] < 0:
                    bad.append(name)
            for name in ("cash", "position_value", "shares"):
                if _finite(day.get(name)) and day[name] < -1e-9:
                    bad.append(name)
            for name in ("position_before", "position_after"):
                if _finite(day.get(name)) and not 0 <= day[name] <= 1:
                    bad.append(name)
            if bad:
                add("FAIL", f"{symbol} {d}: missing or invalid ledger fields: "
                    + ", ".join(sorted(set(bad))))
            costs = [day.get(name) for name in ("commission_usd", "bid_ask_spread_usd",
                                                 "slippage_usd", "fx_conversion_usd")]
            if all(_finite(value) for value in costs) and _finite(day.get("total_cost_usd")):
                if not math.isclose(sum(map(float, costs)), day["total_cost_usd"],
                                    rel_tol=1e-9, abs_tol=1e-9):
                    add("FAIL", f"{symbol} {d}: component costs do not sum to total.")
                if day.get("traded") is False and any(costs):
                    add("FAIL", f"{symbol} {d}: no-fill entry has nonzero costs.")
            if d in sessions:
                index = sessions.index(d)
                expected_signal = sessions[index - 1] if index else previous_session
                if expected_signal and signal_date != expected_signal:
                    add("FAIL", f"{symbol} {d}: signal date does not match prior session.")
            # Ratios, not levels: see PRICE_REL_TOL.
            bar, signal_bar = bar_prices.get(d), bar_prices.get(signal_date)
            opened, closed = entry.get("open_price"), entry.get("close_price")
            if bar and _positive(opened) and _positive(closed):
                if not _same_ratio(closed, opened, bar["close"], bar["open"]):
                    add("FAIL", f"{symbol} {d}: ledger prices differ from supplied bar.")
                if signal_bar and _positive(entry.get("prev_close")) and not _same_ratio(
                    opened, entry["prev_close"], bar["open"], signal_bar["close"]
                ):
                    add("FAIL", f"{symbol} {d}: overnight move differs from supplied bars.")
        for status, message in _rescalings(symbol, records):
            add(status, message)
        if not components:
            if first and as_of >= first:
                add("FAIL", f"{symbol}: component mode has not started on first session {first}.")
            else:
                add("BLOCKED", f"{symbol}: component mode not yet active.")
        elif first is None:
            add("BLOCKED", f"{symbol}: activation date cannot be checked without sessions.")
        elif (len(starts) != 1 or starts[0][0] != first
              or min(d for d, _ in components) != first
              or starts[0][1].get("cost_model") != "components_v1"):
            add("FAIL", f"{symbol}: activation must be marked exactly once on first session "
                f"{first}.")
        else:
            add("PASS", f"{symbol}: activation is marked on first supplied session {first}.")
        if (config is not None and required_dates and records.keys() == required_dates
                and all(status == "PASS" for status, _ in checks[check_start:])):
            status, message = _replay(opening, previous_target, config, records)
            add(status, f"{symbol}: {message}")
            if (status == "PASS" and previous_session == PREVIOUS_SESSION
                    and required_dates == {d for d in SCHEDULED_SESSIONS if d <= cutoff}):
                status, message = _check_signals(symbol, bar_prices, records)
                add(status, f"{symbol}: {message}")

    status = "FAIL" if any(s == "FAIL" for s, _ in checks) else (
        "BLOCKED" if any(s == "BLOCKED" for s, _ in checks) else "PASS")
    return status, checks


def parse_args(description, argv):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("evidence", type=Path, help="local JSON evidence export")
    parser.add_argument("--as-of", type=_date, default=exchange_today() - timedelta(days=1),
                        help="completed cutoff YYYY-MM-DD (default: yesterday in New York)")
    parser.add_argument("--rehearsal", action="store_true",
                        help="allow synthetic future dates for an offline rehearsal")
    return parser.parse_args(argv)


def read_evidence(path):
    """Reject duplicate JSON keys instead of silently accepting the final value."""
    def reject_constant(_):
        raise ValueError("Invalid JSON constant")

    def reject_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("Duplicate JSON key")
            obj[key] = value
        return obj

    with path.open(encoding="utf-8-sig") as handle:
        return json.load(
            handle, parse_constant=reject_constant, object_pairs_hook=reject_duplicates
        )


def main(argv=None):
    args = parse_args(__doc__, argv)
    try:
        evidence = read_evidence(args.evidence)
    except (OSError, ValueError, RecursionError):
        print("Forward-test readiness: BLOCKED. Cannot read valid JSON evidence.")
        return 2
    if args.rehearsal:
        print("REHEARSAL ONLY. Synthetic dates allowed. No operational conclusion.")
    elif args.as_of >= exchange_today():
        print("Forward-test readiness: BLOCKED. Choose a completed day or use --rehearsal.")
        return 2
    status, checks = validate(evidence, args.as_of)
    print(f"Forward-test readiness: {status} (as of {args.as_of})")
    for result, message in checks:
        print(f"[{result}] {message}")
    print("Scope: supplied offline evidence and current working tree only; deployed or historical "
          "integrity, live state, evidence completeness, broker provenance and prospective "
          "execution timestamps are not verified. Opening-state and price history provenance "
          "require independent review.")
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]


if __name__ == "__main__":
    raise SystemExit(main())
