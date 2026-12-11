# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pyqlib==0.9.7", "pytest==9.0.2"]
# ///
"""Run the frozen quant experiment matrix. Resumes completed horizon models.

All selection is based on signal-time eligibility. Execution failures produce
explicit invalid cells, never hindsight substitutions. No production writes.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from prepare import write_json, sha256  # noqa: E402
from src.analysis.quant_factors import FACTOR_COLUMNS, cross_sectional_scores  # noqa: E402


def load_panel(directory):
    manifest = json.loads((directory / "feature_manifest.json").read_text())
    names = manifest["names"]
    frames = [pd.read_parquet(p) for p in sorted((directory / "features").glob("*.parquet"))]
    panel = pd.concat(frames).sort_index()
    if not panel.index.is_unique:
        raise ValueError("Duplicate cached features")
    # Keep only causal eligible rows; future label availability is not a filter.
    panel = panel.loc[panel.eligible].drop(columns="eligible")
    raw = panel[names].to_numpy(dtype=np.float32)
    ranked = panel[names].groupby(level="date").rank(pct=True).fillna(.5).to_numpy(dtype=np.float32)
    baseline = panel[list(FACTOR_COLUMNS)].groupby(level="date", group_keys=False).apply(cross_sectional_scores)
    prices = {}
    for path in (directory / "prices").glob("*.csv"):
        frame = pd.read_csv(path, index_col=0, parse_dates=True)
        prices[path.stem] = frame
    calendar = prices["SPY"].index
    tickers = sorted(set(panel.index.get_level_values("ticker")))
    opens = pd.DataFrame({t: prices[t].Open.reindex(calendar) for t in ["SPY", *tickers]})
    closes = pd.DataFrame({t: prices[t].Close.reindex(calendar) for t in ["SPY", *tickers]})
    dates = panel.index.get_level_values("date")
    print(f"loaded {len(panel)} eligible observations, {len(tickers)} stocks", flush=True)
    return panel, raw, ranked, baseline, calendar, opens, closes, dates


def labels_for(panel, opens, calendar, horizon):
    labels = opens.shift(-(horizon + 1)) / opens.shift(-1) - 1
    # Keep absent intervening sessions visible instead of bridging suspensions.
    complete = sum(opens.notna().astype(int).shift(-i).fillna(0) for i in range(1, horizon + 2))
    labels = labels.where(complete == horizon + 1)
    stacked = labels.drop(columns="SPY").stack(future_stack=True)
    stacked.index.names = ["date", "ticker"]
    y = stacked.reindex(panel.index)
    ranks = y.groupby(level="date").rank(pct=True)
    exits = pd.Series(calendar, index=calendar).shift(-(horizon + 1))
    return y.to_numpy(), ranks.to_numpy(), exits.reindex(panel.index.get_level_values("date")).to_numpy()


def masks(dates, exits, year, y):
    test_start = pd.Timestamp(year, 1, 1)
    valid_start = test_start - pd.DateOffset(months=6)
    train = (dates < valid_start) & (exits < valid_start.to_datetime64()) & np.isfinite(y)
    valid = (dates >= valid_start) & (dates < test_start) & (exits < test_start.to_datetime64()) & np.isfinite(y)
    test = (dates >= test_start) & (dates < pd.Timestamp(year + 1, 1, 1))
    return np.asarray(train), np.asarray(valid), np.asarray(test)


def rank_ic(index, prediction, labels):
    frame = pd.DataFrame({"p": prediction, "y": labels}, index=index)
    ranks = frame.groupby(level="date").rank()
    scores = ranks.groupby(level="date").apply(lambda g: g.p.corr(g.y))
    return float(scores.mean())


def fit_predictions(directory, panel, raw, ranked, dates, y, y_rank, exits, horizon, protocol):
    import lightgbm as lgb
    from sklearn.linear_model import Ridge

    target = directory / f"h{horizon}"
    target.mkdir(exist_ok=True)
    signature = {"run_sha256": sha256(Path(__file__)), "protocol_sha256": sha256(directory / "protocol.json"),
                 "feature_sha256": sha256(directory / "feature_manifest.json"),
                 "data_manifest_sha256": sha256(directory / "data_manifest.json")}
    signature_file = target / "signature.json"
    if signature_file.exists() and json.loads(signature_file.read_text()) != signature:
        raise ValueError("Runner/inputs changed; use a new run directory, never reuse stale predictions")
    write_json(signature_file, signature)
    pieces, folds = [], []
    for year in range(protocol["first_test_year"], dates.max().year + 1):
        pred_path = target / f"predictions-{year}.parquet"
        fold_path = target / f"fold-{year}.json"
        if pred_path.exists() and fold_path.exists():
            pieces.append(pd.read_parquet(pred_path))
            folds.append(json.loads(fold_path.read_text()))
            print(f"resume horizon {horizon}, year {year}", flush=True)
            continue
        train, valid, test = masks(dates, exits, year, y)
        if not test.any():
            continue
        if train.sum() < 10000 or valid.sum() < 1000:
            raise ValueError(f"Insufficient training rows: h{horizon}/{year}")
        result = pd.DataFrame(index=panel.index[test])
        fold = {"year": year, "horizon": horizon, "train_rows": int(train.sum()),
                "valid_rows": int(valid.sum()), "test_rows": int(test.sum()),
                "train_last_outcome": str(exits[train].max()), "validation_last_outcome": str(exits[valid].max()),
                "models": {}}
        validations = {}
        for model_kind in ["lgbm_raw", "lgbm_rank", "ridge_rank"]:
            x = raw if model_kind == "lgbm_raw" else ranked
            label = y if model_kind == "lgbm_raw" else y_rank
            seeds = protocol["seeds"] if model_kind.startswith("lgbm") else [42]
            seed_predictions = []
            for seed in seeds:
                if model_kind.startswith("lgbm"):
                    model = lgb.LGBMRegressor(n_estimators=250, learning_rate=.03, num_leaves=15,
                                             min_child_samples=100, reg_lambda=10, random_state=seed,
                                             n_jobs=2, verbosity=-1, deterministic=True, force_col_wise=True,
                                             colsample_bytree=.8, subsample=1.)
                    model.fit(x[train], label[train], eval_set=[(x[valid], label[valid])],
                              callbacks=[lgb.early_stopping(30, verbose=False)])
                    model.booster_.save_model(str(target / f"{model_kind}-{year}-{seed}.txt"))
                    best_iteration = model.best_iteration_
                else:
                    # Cross-sectional ranks already share a fixed [0,1] scale;
                    # neutral .5 imputation is independent of future observations.
                    model = Ridge(alpha=100., solver="lsqr")
                    model.fit(x[train], label[train])
                    np.savez(target / f"{model_kind}-{year}.npz", coef=model.coef_, intercept=model.intercept_)
                    best_iteration = None
                prediction = model.predict(x[test])
                seed_predictions.append(prediction)
                result[f"{model_kind}_s{seed}"] = prediction
                validation_ic = rank_ic(panel.index[valid], model.predict(x[valid]), y[valid])
                validations[f"{model_kind}_s{seed}"] = validation_ic
                fold["models"][f"{model_kind}_s{seed}"] = {"best_iteration": best_iteration, "validation_rank_ic": validation_ic}
                print(f"fit h{horizon}/{year}/{model_kind}/{seed}: valid RankIC {validation_ic:.4f}", flush=True)
            # Compare averaged percentile ranks, not arbitrary raw model scales.
            seed_frame = pd.DataFrame(np.array(seed_predictions).T, index=result.index)
            result[model_kind] = seed_frame.groupby(level="date").rank(pct=True).mean(axis=1)
        winner = max(validations, key=validations.get)
        result["validation_selected_model"] = result[winner]
        fold["validation_selected_model"] = winner
        result.to_parquet(pred_path)
        write_json(fold_path, fold)
        pieces.append(result)
        folds.append(fold)
    return pd.concat(pieces).sort_index(), folds


def portfolio_period(prices, closes, calendar, signal, selected, horizon, cost, nav):
    """Equal weights at entry, drift within period, liquidate at next rebalance."""
    entry, exit_ = signal + 1, signal + horizon + 1
    p0 = prices.iloc[entry][selected].to_numpy(float)
    p1 = prices.iloc[exit_][selected].to_numpy(float)
    path = closes.iloc[entry:exit_][selected].to_numpy(float)
    if not (np.isfinite(p0).all() and np.isfinite(p1).all() and np.isfinite(path).all()):
        raise ValueError(f"Missing selected execution/mark price {calendar[signal].date()} {','.join(selected)}")
    if (p0 <= 0).any() or (p1 <= 0).any() or (path <= 0).any():
        raise ValueError("Non-positive execution price")
    daily_nav = nav * np.mean(path / p0, axis=1) / (1 + cost)
    end_nav = nav * np.mean(p1 / p0) * (1 - cost) / (1 + cost)
    return end_nav, daily_nav


def simulate(scores, calendar, opens, closes, horizon, top_k, cost_bps, offset=0):
    """All candidates get the same date schedule, per-side fees and execution."""
    dates = scores.index.get_level_values("date")
    first = calendar.get_indexer([dates.min()])[0] + offset
    last = min(calendar.get_indexer([dates.max()])[0], len(calendar) - horizon - 2)
    costs = cost_bps / 10000
    navs = {c: 1. for c in scores.columns}
    navs |= {"equal_weight": 1., "SPY_roll": 1.}
    rows, daily, picks = [], [], []
    groups = {d: g.droplevel("date") for d, g in scores.groupby(level="date")}
    periods = list(range(first, last + 1, horizon))
    for step, signal in enumerate(periods):
        date = calendar[signal]
        group = groups.get(date)
        if group is None or len(group) < top_k:
            raise ValueError(f"Insufficient signal-day universe {date}")
        for method in navs:
            if method == "equal_weight":
                selected = list(group.index)
            elif method == "SPY_roll":
                selected = ["SPY"]
            else:
                if group[method].isna().any():
                    raise ValueError(f"Missing {method} predictions on {date}")
                selected = list(group.sort_index().sort_values(method, ascending=False, kind="stable").head(top_k).index)
            previous = navs[method]
            navs[method], path = portfolio_period(opens, closes, calendar, signal, selected, horizon, costs, previous)
            rows.append({"date": date, "entry_date": calendar[signal + 1], "exit_date": calendar[signal + horizon + 1],
                         "method": method, "return": navs[method] / previous - 1, "eligible": len(group)})
            daily.extend({"date": d, "method": method, "nav": float(n)} for d, n in zip(calendar[signal + 1:signal + horizon + 1], path))
            if step == len(periods) - 1:
                daily.append({"date": calendar[signal + horizon + 1], "method": method, "nav": navs[method]})
            if method not in ("equal_weight", "SPY_roll"):
                picks.append({"date": date, "method": method, "tickers": selected})
    if not rows:
        raise ValueError("No complete holding periods")
    # Buy-and-hold SPY reference, with one buy and one sell at identical endpoints.
    start, stop = periods[0] + 1, periods[-1] + horizon + 1
    initial = opens.iloc[start]["SPY"]
    spy_nav = closes.iloc[start:stop]["SPY"] / initial / (1 + costs)
    daily.extend({"date": d, "method": "SPY_buy_hold", "nav": float(n)} for d, n in spy_nav.items())
    daily.append({"date": calendar[stop], "method": "SPY_buy_hold",
                  "nav": float(opens.iloc[stop]["SPY"] / initial * (1 - costs) / (1 + costs))})
    returns = pd.DataFrame(rows)
    wealth = pd.DataFrame(daily)
    metrics = {}
    years = (calendar[stop] - calendar[start]).days / 365.25
    for method, group in wealth.groupby("method"):
        nav = group.nav.to_numpy()
        peak = np.maximum.accumulate(np.r_[1., nav])[1:]
        metrics[method] = {"net_cagr": float(nav[-1] ** (1 / years) - 1),
                           "daily_max_drawdown": float(np.min(nav / peak - 1)),
                           "net_total_return": float(nav[-1] - 1)}
    annual = returns.assign(year=returns.entry_date.dt.year).groupby(["year", "method"])["return"].apply(lambda v: (1 + v).prod() - 1).unstack()
    return returns, wealth, metrics, annual, picks


def paired_intervals(deltas, comparison_groups, samples=20000):
    """Simultaneous max-statistic block bootstrap, Bonferroni across grid cells.

    Shared resamples account for dependence among methods in the same cell.
    Cost cells have identical standardized differences and reuse the same draw.
    """
    values = deltas.to_numpy(dtype=float)
    if not np.isfinite(values).all() or len(values) < 12:
        return {c: {"status": "insufficient_periods", "periods": len(values)} for c in deltas}
    rng = np.random.default_rng(42)
    block, n = 4, len(values)
    boot = []
    for first in range(0, samples, 250):
        size = min(250, samples - first)
        starts = rng.integers(0, n, size=(size, int(np.ceil(n / block))))
        idx = ((starts[:, :, None] + np.arange(block)) % n).reshape(size, -1)[:, :n]
        weights = np.zeros((size, n))
        np.add.at(weights, (np.repeat(np.arange(size), n), idx.ravel()), 1 / n)
        boot.append(weights @ values)
    means = np.concatenate(boot)
    center = values.mean(axis=0)
    error = means.std(axis=0, ddof=1)
    standardized = np.abs(means - center) / np.where(error > 1e-15, error, np.inf)
    critical = float(np.quantile(standardized.max(axis=1), 1 - .05 / comparison_groups))
    return {c: {"status": "ok", "mean_advantage": float(center[i]),
                "familywise_interval": [float(center[i] - critical * error[i]), float(center[i] + critical * error[i])],
                "comparison_groups": comparison_groups, "methods_in_group": len(deltas.columns),
                "periods": n, "bootstrap_samples": samples, "block_periods": block,
                "method": "simultaneous_max_stat_block_bootstrap_Bonferroni_grid"}
            for i, c in enumerate(deltas.columns)}


def evaluate_horizon(directory, predictions, baseline, calendar, opens, closes, horizon, protocol):
    subset = baseline.reindex(predictions.index)
    scores = subset.join(predictions)
    for method in ["lgbm_raw", "lgbm_rank", "ridge_rank", "validation_selected_model"]:
        rank = scores[method].groupby(level="date").rank(pct=True)
        scores[f"blend_{method}"] = .5 * rank + .5 * scores.momentum_63
    # Original 50 and its complement are both reported. No test-based membership.
    sys.path.insert(0, str(ROOT / "experiments/qlib_pilot"))
    from pilot import TICKERS
    membership = scores.index.get_level_values("ticker").isin(TICKERS)
    universes = {"all": scores, "outside_pilot50": scores.loc[~membership]}
    summary = []
    # Family covers every reported model/factor blend cell in this matrix,
    # including seed variants and the two universes. Conservative by design.
    comparison_groups = len(protocol["horizons"]) * len(protocol["top_k"]) * len(protocol["cost_bps_per_side"]) * 2
    interval_cache = {}
    for universe, scored in universes.items():
        for k in protocol["top_k"]:
            for cost in protocol["cost_bps_per_side"]:
                key = f"{universe}-k{k}-c{cost}"
                output = directory / f"h{horizon}" / key
                output.mkdir(exist_ok=True)
                try:
                    returns, wealth, metrics, annual, picks = simulate(scored, calendar, opens, closes, horizon, k, cost)
                    returns.to_parquet(output / "returns.parquet")
                    wealth.to_parquet(output / "daily_wealth.parquet")
                    annual.to_csv(output / "annual_returns.csv")
                    write_json(output / "selections.json", picks)
                    wide = returns.pivot(index="date", columns="method", values="return")
                    multiplier = (1 - cost / 10000) / (1 + cost / 10000)
                    if (universe, k) not in interval_cache:
                        delta = wide.drop(columns="momentum_63").sub(wide.momentum_63, axis=0) / multiplier
                        interval_cache[universe, k] = paired_intervals(delta, comparison_groups)
                    for method, stats in metrics.items():
                        row = {"status": "ok", "horizon": horizon, "universe": universe,
                               "top_k": k, "cost_bps": cost, "method": method, **stats}
                        if method in wide and method != "momentum_63":
                            comparison = dict(interval_cache[universe, k][method])
                            if comparison["status"] == "ok":
                                comparison["mean_advantage"] *= multiplier
                                comparison["familywise_interval"] = [v * multiplier for v in comparison["familywise_interval"]]
                            row["comparison"] = comparison
                            row["positive_year_fraction"] = float((annual[method] > annual.momentum_63).mean())
                            row["daily_drawdown_no_worse"] = stats["daily_max_drawdown"] >= metrics["momentum_63"]["daily_max_drawdown"]
                        # No strategy passes the PIT-universe gate with these
                        # retrospectively selected constituents, even if profitable.
                        row["ranking_approved"] = False
                        row["gate_reason"] = "point_in_time_universe_unavailable"
                        summary.append(row)
                    write_json(output / "status.json", {"status": "complete", "periods": len(wide)})
                except ValueError as exc:
                    row = {"status": "invalid_execution", "horizon": horizon, "universe": universe,
                           "top_k": k, "cost_bps": cost, "reason": str(exc)}
                    summary.append(row)
                    write_json(output / "status.json", row)
                print(f"evaluated h{horizon}/{key}", flush=True)
    write_json(directory / f"h{horizon}/summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--horizon", type=int, choices=[5, 20, 60])
    args = parser.parse_args()
    directory = args.data.resolve()
    protocol = json.loads((directory / "protocol.json").read_text())
    package_versions = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()}
    write_json(directory / "runner_environment.json", {"packages": package_versions,
               "source_sha256": sha256(Path(__file__)), "protocol_sha256": sha256(directory / "protocol.json")})
    panel, raw, ranked, baseline, calendar, opens, closes, dates = load_panel(directory)
    horizons = [args.horizon] if args.horizon else protocol["horizons"]
    summaries = []
    for horizon in horizons:
        y, yrank, exits = labels_for(panel, opens, calendar, horizon)
        predictions, folds = fit_predictions(directory, panel, raw, ranked, dates, y, yrank, exits, horizon, protocol)
        summaries.extend(evaluate_horizon(directory, predictions, baseline, calendar, opens, closes, horizon, protocol))
        write_json(directory / f"h{horizon}/folds.json", folds)
    all_summaries = []
    for horizon in protocol["horizons"]:
        path = directory / f"h{horizon}/summary.json"
        if path.exists():
            all_summaries.extend(json.loads(path.read_text()))
    write_json(directory / "summary.json", all_summaries)
    print(f"Completed {len(summaries)} result rows", flush=True)


if __name__ == "__main__":
    main()
