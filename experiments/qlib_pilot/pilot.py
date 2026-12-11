# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pyqlib==0.9.7", "pytest==9.0.2"]
# ///
"""Offline Qlib pilot. Run with uv run --script experiments/qlib_pilot/pilot.py.

Uses official Alpha158 expressions minus VWAP (157 features); never fabricates
VWAP from daily bars. No imports from the running application or private data.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
TICKERS = """AAPL MSFT AMZN GOOGL META NVDA AVGO AMD INTC QCOM
ADBE CRM ORCL CSCO IBM JPM BAC WFC GS MS V MA AXP BRK-B
XOM CVX COP SLB UNH JNJ PFE MRK ABBV LLY AMGN
PG KO PEP WMT COST HD MCD NKE DIS CAT DE HON GE UPS FDX""".split()


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False, default=str) + "\n")


def fetch_prices(directory: Path, start: str, end: str) -> dict[str, pd.DataFrame]:
    directory.mkdir(parents=True, exist_ok=True)
    prices = {}
    # Sequential requests avoid the application's existing concurrent workload.
    for ticker in ["SPY", *TICKERS]:
        path = directory / f"{ticker}.csv"
        if path.exists():
            frame = pd.read_csv(path, index_col=0, parse_dates=True)
        else:
            # System curl uses the host DNS resolver. curl_cffi/yfinance failed
            # DNS resolution on this machine; preserve raw Yahoo responses.
            period1 = int(pd.Timestamp(start, tz="UTC").timestamp())
            period2 = int(pd.Timestamp(end, tz="UTC").timestamp())
            url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
                   f"?period1={period1}&period2={period2}&interval=1d"
                   "&includeAdjustedClose=true&events=div%2Csplits")
            raw_path = directory / f"{ticker}.raw.json"
            subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "2",
                            "--max-time", "30", "-A", "Mozilla/5.0", url,
                            "-o", str(raw_path)], check=True)
            payload = json.loads(raw_path.read_text())["chart"]
            if payload.get("error") or not payload.get("result"):
                raise RuntimeError(f"Yahoo error for {ticker}: {payload.get('error')}")
            result = payload["result"][0]
            quote = result["indicators"]["quote"][0]
            frame = pd.DataFrame({c: quote[c.lower()] for c in ["Open", "High", "Low", "Close", "Volume"]},
                                 index=pd.to_datetime(result["timestamp"], unit="s", utc=True))
            adj = np.asarray(result["indicators"]["adjclose"][0]["adjclose"], dtype=float)
            ratio = adj / frame.Close.to_numpy()
            frame[["Open", "High", "Low", "Close"]] = frame[["Open", "High", "Low", "Close"]].mul(ratio, axis=0)
            frame.index = frame.index.tz_convert("America/New_York").tz_localize(None).normalize()
            frame.index.name = "date"
            frame.to_csv(path)
        frame = frame.loc[(frame.index >= start) & (frame.index < end)].copy()
        columns = ["Open", "High", "Low", "Close", "Volume"]
        if frame.empty or frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
            raise ValueError(f"Invalid dates: {ticker}")
        if not np.isfinite(frame[columns].to_numpy()).all():
            raise ValueError(f"Nonfinite OHLCV: {ticker}")
        if (frame[columns[:4]] <= 0).any().any() or (frame.Volume < 0).any():
            raise ValueError(f"Invalid OHLCV: {ticker}")
        prices[ticker] = frame
        print(f"data {ticker}: {len(frame)} bars, {frame.index[-1].date()}", flush=True)
    return prices


def dump_provider(prices: dict, directory: Path) -> pd.DatetimeIndex:
    """Write Qlib's float32 index-prefix format on the SPY trading calendar."""
    calendar = prices["SPY"].index
    (directory / "calendars").mkdir(parents=True, exist_ok=True)
    (directory / "instruments").mkdir(exist_ok=True)
    (directory / "calendars/day.txt").write_text("\n".join(calendar.strftime("%Y-%m-%d")) + "\n")
    instruments = []
    for ticker, frame in prices.items():
        aligned = frame.reindex(calendar)
        target = directory / "features" / ticker.lower()
        target.mkdir(parents=True, exist_ok=True)
        for field in ["open", "high", "low", "close", "volume"]:
            values = aligned[field.title()].to_numpy(dtype=np.float32)
            np.concatenate([np.array([0], dtype=np.float32), values]).astype("<f4").tofile(
                target / f"{field}.day.bin"
            )
        instruments.append(f"{ticker}\t{calendar[0].date()}\t{calendar[-1].date()}")
    (directory / "instruments/all.txt").write_text("\n".join(instruments) + "\n")
    return calendar


def forward_labels(frame: pd.DataFrame, calendar: pd.DatetimeIndex, horizon: int):
    """At close T decide, enter open T+1, exit open T+1+horizon."""
    opening = frame.reindex(calendar).Open
    result = pd.DataFrame(index=calendar)
    result["label"] = opening.shift(-(horizon + 1)) / opening.shift(-1) - 1
    result["entry_date"] = pd.Series(calendar, index=calendar).shift(-1)
    result["exit_date"] = pd.Series(calendar, index=calendar).shift(-(horizon + 1))
    # A missing intervening session is not silently treated as a tradable stock.
    present = opening.notna().astype(int)
    complete = sum(present.shift(-i).fillna(0) for i in range(1, horizon + 2))
    result.loc[complete != horizon + 1, "label"] = np.nan
    return result


def make_panel(prices: dict, provider: Path, horizon: int) -> tuple[pd.DataFrame, list[str]]:
    import qlib
    from qlib.data import D
    from qlib.contrib.data.loader import Alpha158DL

    calendar = dump_provider(prices, provider)
    qlib.init(provider_uri=str(provider), region="us", kernels=1,
              expression_cache=None, dataset_cache=None, logging_level="ERROR")
    fields, names = Alpha158DL.get_feature_config({
        "kbar": {}, "price": {"windows": [0], "feature": ["OPEN", "HIGH", "LOW"]},
        "rolling": {},
    })
    assert len(fields) == 157
    features = D.features(TICKERS, fields, start_time=str(calendar[0].date()),
                          end_time=str(calendar[-1].date()))
    features.columns = names
    features = features.rename_axis(index={"datetime": "date", "instrument": "ticker"})
    features = features.reorder_levels(["date", "ticker"]).sort_index()
    parts = []
    for ticker in TICKERS:
        frame = prices[ticker].reindex(calendar)
        part = forward_labels(frame, calendar, horizon)
        part["momentum"] = frame.Close / frame.Close.shift(63) - 1
        part["ticker"] = ticker
        parts.append(part.reset_index(names="date").set_index(["date", "ticker"]))
    panel = features.join(pd.concat(parts)).replace([np.inf, -np.inf], np.nan)
    # Same eligible rows for all strategies; no imputation of prices or labels.
    panel = panel.loc[panel[names].notna().sum(axis=1) >= 150]
    panel = panel.dropna(subset=["label", "momentum", "entry_date", "exit_date"])
    return panel, names


def split_masks(panel: pd.DataFrame, year: int):
    dates = panel.index.get_level_values("date")
    test_start = pd.Timestamp(year, 1, 1)
    valid_start = test_start - pd.DateOffset(months=6)
    # Every training/validation outcome must be observable strictly before the
    # next segment starts. This purges horizon overlap, including holiday gaps.
    train = (dates < valid_start) & (panel.exit_date < valid_start)
    valid = (dates >= valid_start) & (dates < test_start) & (panel.exit_date < test_start)
    test = (dates >= test_start) & (dates < pd.Timestamp(year + 1, 1, 1))
    return train, valid, test


def predict_walk_forward(panel: pd.DataFrame, names: list[str], first_year: int, out: Path):
    import lightgbm as lgb

    predictions, folds = [], []
    last_year = panel.index.get_level_values("date").max().year
    for year in range(first_year, last_year + 1):
        train, valid, test = split_masks(panel, year)
        if not test.any():
            continue
        if train.sum() < 10000 or valid.sum() < 1000:
            raise RuntimeError(f"Insufficient training/validation rows for {year}")
        # Fixed before examining test results; no search over test performance.
        model = lgb.LGBMRegressor(n_estimators=250, learning_rate=0.03, num_leaves=15,
                                 min_child_samples=100, reg_lambda=10,
                                 random_state=42, n_jobs=4, verbosity=-1,
                                 deterministic=True, force_col_wise=True)
        model.fit(panel.loc[train, names], panel.loc[train, "label"],
                  eval_set=[(panel.loc[valid, names], panel.loc[valid, "label"])],
                  callbacks=[lgb.early_stopping(30, verbose=False)])
        result = panel.loc[test, ["label", "momentum", "entry_date", "exit_date"]].copy()
        result["qlib_lgbm"] = model.predict(panel.loc[test, names])
        predictions.append(result)
        model.booster_.save_model(str(out / f"model-{year}.txt"))
        fold = {"year": year, "train_rows": int(train.sum()), "valid_rows": int(valid.sum()),
                "test_rows": int(test.sum()), "best_iteration": model.best_iteration_,
                "train_last_exit": panel.loc[train, "exit_date"].max(),
                "validation_last_exit": panel.loc[valid, "exit_date"].max()}
        folds.append(fold)
        print(f"fold {year}: {fold}", flush=True)
    if not predictions:
        raise RuntimeError("No out-of-sample predictions")
    return pd.concat(predictions).sort_index(), folds


def evaluate(predictions: pd.DataFrame, spy: pd.DataFrame, calendar: pd.DatetimeIndex,
             horizon: int, top_k: int, cost_bps: float):
    spy_labels = forward_labels(spy, calendar, horizon)
    by_date = {d: g for d, g in predictions.groupby(level="date")}
    first = min(by_date)
    # Calendar-anchored schedule, not every nth surviving prediction date.
    schedule = calendar[(calendar >= first) & (calendar <= max(by_date))][::horizon]
    rows, picks = [], []
    for day in schedule:
        group = by_date.get(day)
        if group is None or len(group) < top_k or not np.isfinite(spy_labels.loc[day, "label"]):
            raise RuntimeError(f"Incomplete rebalance cohort {day}")
        base = {"date": day, "entry_date": group.entry_date.iloc[0],
                "exit_date": group.exit_date.iloc[0], "eligible": len(group)}
        for strategy in ["momentum", "qlib_lgbm", "equal_weight", "SPY_5d_roll", "SPY_buy_hold"]:
            selected = group if strategy == "equal_weight" else None
            if strategy in ("momentum", "qlib_lgbm"):
                # Stable alphabetical tie-break; identical execution for both.
                selected = group.sort_index().sort_values(strategy, ascending=False,
                                                          kind="stable").head(top_k)
                for (_, ticker), rec in selected.iterrows():
                    picks.append({"date": day, "strategy": strategy, "ticker": ticker,
                                  "score": rec[strategy], "gross_return": rec.label})
            gross = float(spy_labels.loc[day, "label"] if strategy.startswith("SPY") else selected.label.mean())
            # All sleeves fully liquidated and re-entered each period, including
            # repeated names and SPY. Conservative, explicit, same cost treatment.
            net = (1 + gross) * (1 - cost_bps / 10000) / (1 + cost_bps / 10000) - 1
            if strategy == "SPY_buy_hold":
                # Reference holds continuously, buying only at the first entry
                # and selling only at the final exit (same evaluation endpoints).
                net = gross
                if day == schedule[0]:
                    net = (1 + net) / (1 + cost_bps / 10000) - 1
                if day == schedule[-1]:
                    net = (1 + net) * (1 - cost_bps / 10000) - 1
            rows.append({**base, "strategy": strategy, "gross_return": gross, "net_return": net})
    returns = pd.DataFrame(rows)
    metrics = {}
    for strategy, group in returns.groupby("strategy"):
        r = group.net_return.to_numpy()
        wealth = np.cumprod(1 + r)
        running_max = np.maximum.accumulate(np.r_[1.0, wealth])[1:]
        years = (group.exit_date.max() - group.entry_date.min()).days / 365.25
        metrics[strategy] = {
            "periods": len(r), "net_total_return": float(wealth[-1] - 1),
            "net_cagr": float(wealth[-1] ** (1 / years) - 1),
            "rebalance_max_drawdown": float(np.min(wealth / running_max - 1)),
            "positive_period_fraction": float((r > 0).mean()),
            "mean_net_period_return": float(r.mean()),
        }
    # Paired moving-block bootstrap: 4 adjacent holding periods per block.
    wide = returns.pivot(index="date", columns="strategy", values="net_return")
    delta = (wide.qlib_lgbm - wide.momentum).to_numpy()
    rng = np.random.default_rng(42)
    boot = []
    for _ in range(2000):
        starts = rng.integers(0, len(delta), size=int(np.ceil(len(delta) / 4)))
        indices = np.concatenate([(s + np.arange(4)) % len(delta) for s in starts])[:len(delta)]
        boot.append(float(delta[indices].mean()))
    comparison = {"mean_period_net_advantage": float(delta.mean()),
                  "block_bootstrap_95_interval": np.quantile(boot, [0.025, 0.975]).tolist(),
                  "block_periods": 4, "bootstrap_samples": 2000}
    annual = returns.assign(year=returns.entry_date.dt.year).groupby(["year", "strategy"]).net_return.apply(
        lambda r: float((1 + r).prod() - 1)).unstack()
    return returns, pd.DataFrame(picks), metrics, comparison, annual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2015-01-01")
    parser.add_argument("--end", default=datetime.now(timezone.utc).date().isoformat(),
                        help="Exclusive end; excludes today's incomplete daily bar")
    parser.add_argument("--first-test-year", type=int, default=2022)
    parser.add_argument("--horizon", type=int, default=5)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--cost-bps", type=float, default=10, help="Per side")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.horizon < 1 or not 1 <= args.top_k <= len(TICKERS) or args.cost_bps < 0:
        parser.error("Invalid horizon/top-k/cost")
    out = args.output or ROOT / "data/research/qlib-pilot" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=False)
    config = vars(args) | {"output": str(out), "tickers": TICKERS, "seed": 42,
                           "feature_set": "official Alpha158 minus VWAP0 (157 features)",
                           "data_source": "Yahoo Chart API via system curl; OHLC adjusted by adjclose/close",
                           "python": platform.python_version(),
                           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    config["packages"] = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()}
    write_json(out / "config.json", config)
    cache = ROOT / "data/research/qlib-pilot-cache" / f"{args.start}_{args.end}"
    prices = fetch_prices(cache, args.start, args.end)
    write_json(out / "data_manifest.json", {
        ticker: {"rows": len(frame), "start": str(frame.index.min()), "end": str(frame.index.max()),
                 "sha256": hashlib.sha256((cache / f"{ticker}.csv").read_bytes()).hexdigest(),
                 "raw_sha256": hashlib.sha256((cache / f"{ticker}.raw.json").read_bytes()).hexdigest()}
        for ticker, frame in prices.items()})
    panel, names = make_panel(prices, out / "provider", args.horizon)
    print(f"panel: {len(panel)} rows, {len(names)} features", flush=True)
    predictions, folds = predict_walk_forward(panel, names, args.first_test_year, out)
    # Exclude tail signals whose full holding interval is not available for SPY.
    calendar = prices["SPY"].index
    latest_signal = calendar[-args.horizon - 2]
    predictions = predictions.loc[predictions.index.get_level_values("date") <= latest_signal]
    returns, picks, metrics, comparison, annual = evaluate(
        predictions, prices["SPY"], calendar,
        args.horizon, args.top_k, args.cost_bps)
    predictions.to_parquet(out / "predictions.parquet")
    returns.to_csv(out / "period_returns.csv", index=False)
    picks.to_csv(out / "selections.csv", index=False)
    annual.to_csv(out / "annual_returns.csv")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), constrained_layout=True)
    for strategy, group in returns.groupby("strategy"):
        axes[0].plot(group.exit_date, (1 + group.net_return).cumprod(), label=strategy)
    axes[0].set(title="Qlib pilot: net wealth at rebalance boundaries", ylabel="Initial wealth = 1")
    axes[0].legend()
    axes[0].grid(alpha=.2)
    (annual * 100).plot.bar(ax=axes[1])
    axes[1].set(title="Net returns by entry year (last year may be partial)", ylabel="Return (%)")
    axes[1].tick_params(axis="x", rotation=0)
    fig.savefig(out / "comparison.png", dpi=150)
    plt.close(fig)
    report = {"status": "research_only_not_validated_for_deployment", "folds": folds,
              "first_entry": returns.entry_date.min(), "last_exit": returns.exit_date.max(),
              "metrics": metrics, "qlib_vs_momentum": comparison,
              "limitations": ["Today's handpicked surviving stocks; selection/survivorship bias",
                              "Yahoo adjusted data downloaded today, not point-in-time vintages",
                              "No historical fundamental/Mimi replay; not a full scanner comparison",
                              "157 features, not the complete Alpha158; no real VWAP",
                              "Open-to-open execution; no capacity or liquidity simulation",
                              "Drawdown measured at rebalance boundaries, not daily/intraday",
                              "Annual returns partitioned by entry year; last year may be partial",
                              "Cost assumes full liquidation/re-entry each period except SPY_buy_hold"]}
    write_json(out / "results.json", report)
    print(json.dumps(report, indent=2, default=str), flush=True)
    print(f"Artifacts: {out}", flush=True)


if __name__ == "__main__":
    main()
