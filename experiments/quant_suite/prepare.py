# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pyqlib==0.9.7", "pytest==9.0.2"]
# ///
"""Freeze/download the full current equity universe and cache causal features."""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.analysis.quant_factors import factor_history  # noqa: E402


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, default=str, allow_nan=False) + "\n")
    temporary.replace(path)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze_universe(config_path):
    for node in ast.parse(config_path.read_text()).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "STOCK_LIST" for target in node.targets
        ):
            sectors = ast.literal_eval(node.value)
            result = {}
            for sector, tickers in sectors.items():
                if sector != "ETF":
                    for ticker in tickers:
                        result.setdefault(ticker, []).append(sector)
            return dict(sorted(result.items()))
    raise ValueError("STOCK_LIST literal not found")


def parse_yahoo(payload):
    chart = payload["chart"]
    if chart.get("error") or not chart.get("result"):
        raise ValueError(f"Yahoo response: {chart.get('error')}")
    result = chart["result"][0]
    meta = result.get("meta", {})
    if meta.get("currency") != "USD" or meta.get("instrumentType") != "EQUITY":
        # SPY is the explicit ETF benchmark, not part of equity selection.
        if meta.get("symbol") != "SPY" or meta.get("currency") != "USD":
            raise ValueError("Not a USD equity: " + str({k: meta.get(k) for k in ("symbol", "currency", "instrumentType")}))
    quote = result["indicators"]["quote"][0]
    frame = pd.DataFrame({c: quote[c.lower()] for c in ("Open", "High", "Low", "Close", "Volume")},
                         index=pd.to_datetime(result["timestamp"], unit="s", utc=True))
    adj = np.asarray(result["indicators"]["adjclose"][0]["adjclose"], dtype=float)
    ratio = adj / frame.Close.to_numpy()
    frame.loc[:, ["Open", "High", "Low", "Close"]] = frame[["Open", "High", "Low", "Close"]].mul(ratio, axis=0)
    frame.index = frame.index.tz_convert("America/New_York").tz_localize(None).normalize()
    frame.index.name = "date"
    return frame, meta


def download(ticker, cache, protocol):
    raw, csv = cache / f"{ticker}.json", cache / f"{ticker}.csv"
    if not raw.exists():
        p1 = int(pd.Timestamp(protocol["data_start"], tz="UTC").timestamp())
        p2 = int(pd.Timestamp(protocol["data_end_exclusive"], tz="UTC").timestamp())
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
               f"?period1={p1}&period2={p2}&interval=1d&includeAdjustedClose=true&events=div%2Csplits")
        tmp = raw.with_suffix(".tmp")
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "1",
                        "--max-time", "20", "-A", "Mozilla/5.0", url, "-o", str(tmp)],
                       check=True, capture_output=True, timeout=50)
        json.loads(tmp.read_text())  # Reject truncated JSON before moving into cache.
        tmp.replace(raw)
    frame, meta = parse_yahoo(json.loads(raw.read_text()))
    frame = frame.loc[(frame.index >= protocol["data_start"]) & (frame.index < protocol["data_end_exclusive"])]
    if frame.empty or frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError("Empty, duplicate or unsorted dates")
    finite = np.isfinite(frame.to_numpy()).all(axis=1)
    positive = (frame[["Open", "High", "Low", "Close"]] > 0).all(axis=1) & (frame.Volume >= 0)
    consistent = (frame.High >= frame[["Open", "Close", "Low"]].max(axis=1) * (1 - 1e-6)) & (
        frame.Low <= frame[["Open", "Close", "High"]].min(axis=1) * (1 + 1e-6))
    invalid = ~(finite & positive & consistent)
    invalid_dates = list(frame.index[invalid].strftime("%Y-%m-%d"))
    frame = frame.loc[~invalid].copy()
    if len(frame) < 253:
        raise ValueError(f"Only {len(frame)} valid bars; need 253")
    frame.to_csv(csv)
    return frame, {"rows": len(frame), "first": str(frame.index[0].date()),
                   "last": str(frame.index[-1].date()), "invalid_dates": invalid_dates,
                   "raw_sha256": sha256(raw), "csv_sha256": sha256(csv),
                   "currency": meta.get("currency"), "exchange": meta.get("exchangeName")}


def cache_features(prices, output, batch_size=20):
    import qlib
    from qlib.data import D
    from qlib.contrib.data.loader import Alpha158DL
    sys.path.insert(0, str(ROOT / "experiments/qlib_pilot"))
    from pilot import dump_provider

    calendar = dump_provider(prices, output / "provider")
    qlib.init(provider_uri=str(output / "provider"), region="us", kernels=1,
              expression_cache=None, dataset_cache=None, logging_level="ERROR",
              mem_cache_size_limit=100)
    fields, names = Alpha158DL.get_feature_config({
        "kbar": {}, "price": {"windows": [0], "feature": ["OPEN", "HIGH", "LOW"]}, "rolling": {},
    })
    assert len(names) == 157
    tickers = sorted(set(prices) - {"SPY"})
    (output / "features").mkdir(exist_ok=True)
    meta = []
    for first in range(0, len(tickers), batch_size):
        batch = tickers[first:first + batch_size]
        features = D.features(batch, fields, start_time=str(calendar[0].date()),
                              end_time=str(calendar[-1].date()))
        features.columns = names
        features = features.rename_axis(index={"datetime": "date", "instrument": "ticker"})
        features = features.reorder_levels(["date", "ticker"]).sort_index().astype("float32")
        parts = []
        for ticker in batch:
            daily = prices[ticker].reindex(calendar)
            factors = factor_history(daily)
            factors["Close"], factors["Open"] = daily.Close, daily.Open
            factors["ticker"] = ticker
            parts.append(factors.reset_index(names="date").set_index(["date", "ticker"]))
        features = features.join(pd.concat(parts)).replace([np.inf, -np.inf], np.nan)
        eligible = ((features.observations_253 == 253) & (features.dollar_volume_20 >= 5e6)
                    & (features[names].notna().sum(axis=1) >= 150))
        # Eligibility uses only signal-day data. Future labels are added later.
        features["eligible"] = eligible
        features.to_parquet(output / "features" / f"batch-{first:04}.parquet")
        meta.append({"batch": first, "tickers": batch, "rows": len(features), "eligible": int(eligible.sum())})
        print(f"features {first + len(batch)}/{len(tickers)}: {int(eligible.sum())} eligible rows", flush=True)
    write_json(output / "feature_manifest.json", {"names": names, "batches": meta,
               "factor_source_sha256": sha256(ROOT / "src/analysis/quant_factors.py")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    protocol_path = Path(__file__).with_name("protocol.json")
    protocol = json.loads(protocol_path.read_text())
    if (output / "protocol.json").exists():
        if json.loads((output / "protocol.json").read_text()) != protocol:
            raise ValueError("Protocol differs from frozen run; use a new output directory")
        universe = json.loads((output / "universe.json").read_text())
    else:
        universe = freeze_universe(ROOT / "src/config.py")
        write_json(output / "protocol.json", protocol)
        write_json(output / "universe.json", universe)
        write_json(output / "provenance.json", {"created_at": datetime.now(timezone.utc),
                   "config_sha256": sha256(ROOT / "src/config.py"), "prepare_sha256": sha256(Path(__file__)),
                   "protocol_sha256": sha256(protocol_path)})
    cache = output / "prices"
    cache.mkdir(exist_ok=True)
    prices, metadata, failures = {}, {}, {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {pool.submit(download, t, cache, protocol): t for t in ["SPY", *universe]}
        for number, future in enumerate(as_completed(tasks), 1):
            ticker = tasks[future]
            try:
                prices[ticker], metadata[ticker] = future.result()
            except Exception as exc:
                failures[ticker] = f"{type(exc).__name__}: {str(exc)[:300]}"
            if number % 20 == 0 or number == len(tasks):
                print(f"download {number}/{len(tasks)}, valid {len(prices)}, unavailable {len(failures)}", flush=True)
    write_json(output / "data_manifest.json", {"valid": metadata, "failures": failures,
               "requested_equities": len(universe), "usable_equities": len(prices) - int("SPY" in prices)})
    if "SPY" not in prices or len(prices) < 50:
        raise RuntimeError("Insufficient source coverage; see data_manifest.json")
    cache_features(prices, output)
    print(f"Prepared {output}", flush=True)


if __name__ == "__main__":
    main()
