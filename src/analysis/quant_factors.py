"""Descriptive daily-bar factors shared by offline experiments and the scanner.

All rolling windows end at the supplied bar. Callers must supply completed,
consistently adjusted daily OHLCV; these are observations, not probabilities.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, time
from zoneinfo import ZoneInfo

FACTOR_VERSION = "daily-price-factors-v1"
FACTOR_COLUMNS = (
    "momentum_21", "momentum_63", "momentum_252_skip21",
    "risk_adjusted_momentum", "low_volatility", "reversal_5",
)


def factor_history(frame: pd.DataFrame) -> pd.DataFrame:
    """Return causal factors without forward filling missing price observations."""
    if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError("Daily bars must be unique and sorted")
    close = pd.to_numeric(frame["Close"], errors="coerce").where(lambda x: x > 0)
    volume = pd.to_numeric(frame["Volume"], errors="coerce").where(lambda x: x >= 0)
    returns = close.pct_change(fill_method=None)
    vol = returns.rolling(63, min_periods=63).std(ddof=1) * np.sqrt(252)
    out = pd.DataFrame(index=frame.index)
    out["momentum_21"] = close / close.shift(21) - 1
    out["momentum_63"] = close / close.shift(63) - 1
    out["momentum_252_skip21"] = close.shift(21) / close.shift(252) - 1
    out["risk_adjusted_momentum"] = out.momentum_63 / vol.where(vol > 0)
    out["low_volatility"] = -vol
    out["reversal_5"] = -(close / close.shift(5) - 1)
    out["annualized_volatility_63"] = vol
    out["dollar_volume_20"] = (close * volume).rolling(20, min_periods=20).mean()
    out["observations_253"] = close.notna().rolling(253, min_periods=1).sum()
    return out.replace([np.inf, -np.inf], np.nan)


def cross_sectional_scores(factors: pd.DataFrame) -> pd.DataFrame:
    """Ranks within a same-date eligible universe; larger always scores higher."""
    ranks = factors.loc[:, FACTOR_COLUMNS].rank(pct=True, method="average")
    ranks["trend_low_vol_blend"] = (
        .5 * ranks.momentum_63 + .25 * ranks.momentum_21 + .25 * ranks.low_volatility
    )
    return ranks


def daily_snapshot(frame: pd.DataFrame, *, source: str, now: datetime | None = None) -> dict:
    """Completed-session descriptive factors; suppress unverified or stale data.

    Ratios use decimal returns (0.1 = 10%). Volatility is annualized sample
    standard deviation over 63 sessions, not a predicted price range.
    """
    ny = ZoneInfo("America/New_York")
    clock = (now or datetime.now(ny)).astimezone(ny)
    base = {"version": FACTOR_VERSION, "source": source, "role": "descriptive_only"}
    if frame.empty or frame.attrs.get("price_adjustment") != "adjclose_ratio":
        return {**base, "status": "unverified_data"}
    daily = frame.copy()
    index = pd.DatetimeIndex(daily.index)
    if index.tz is not None:
        index = index.tz_convert(ny).tz_localize(None)
    daily.index = index.normalize()
    if daily.index.has_duplicates or not daily.index.is_monotonic_increasing:
        return {**base, "status": "invalid_dates"}
    # Wait 15 minutes after regular close for a completed Yahoo daily bar.
    today = pd.Timestamp(clock.date())
    complete = (daily.index < today) | ((daily.index == today) & (clock.time() >= time(16, 15)))
    daily = daily.loc[complete]
    if daily.empty:
        return {**base, "status": "no_completed_session"}
    age = (clock.date() - daily.index[-1].date()).days
    if age < 0 or age > 7:
        return {**base, "status": "stale", "as_of": daily.index[-1].date().isoformat()}
    result = factor_history(daily).iloc[-1]
    values = {name: round(float(result[name]), 6) if pd.notna(result[name]) else None
              for name in (*FACTOR_COLUMNS, "annualized_volatility_63", "dollar_volume_20")}
    status = "ok" if values["momentum_63"] is not None and values["annualized_volatility_63"] is not None else "insufficient_history"
    return {**base, "status": status, "as_of": daily.index[-1].date().isoformat(),
            "sessions": len(daily), "factors": values}
