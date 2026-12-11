# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["numpy", "pandas", "tables"]
# ///
"""Prepare public US research inputs without exposing the later holdout to R&D."""
from datetime import datetime, timezone
import argparse
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--include-holdout-for-evaluation", action="store_true")
    args = parser.parse_args()
    source = ROOT / "data/research/qlib-pilot/20261205T175335Z"
    agent_input = ROOT / "data/research/rdagent-runtime/input"
    destination = args.output.resolve() if args.output else agent_input
    if args.include_holdout_for_evaluation and (not args.output or destination == agent_input):
        parser.error("Later data requires a separate explicit evaluation output directory")
    end = "2026-12-04" if args.include_holdout_for_evaluation else "2023-12-29"
    destination.mkdir(parents=True, exist_ok=True)
    protocol_path = Path(__file__).with_name("protocol.json")
    protocol = json.loads(protocol_path.read_text())
    price_cache = ROOT / "data/research/qlib-pilot-cache/2015-01-01_2026-12-05"
    if not price_cache.exists():
        raise RuntimeError("Frozen pilot price cache missing")
    provider = destination / "provider"
    provider.mkdir(exist_ok=True)
    calendar = pd.DatetimeIndex(pd.read_csv(source / "provider/calendars/day.txt", header=None)[0])
    calendar = calendar[calendar <= end]
    for name in ["features", "instruments", "calendars"]:
        (provider / name).mkdir(exist_ok=True)
    (provider / "calendars/day.txt").write_text("\n".join(calendar.strftime("%Y-%m-%d")) + "\n")
    tickers = json.loads((source / "config.json").read_text())["tickers"]
    instruments, parts, hashes = [], [], {}
    for ticker in [*tickers, "SPY"]:
        frame = pd.read_csv(price_cache / f"{ticker}.csv", index_col=0, parse_dates=True).reindex(calendar)
        raw = json.loads((price_cache / f"{ticker}.raw.json").read_text())["chart"]["result"][0]
        dates = pd.to_datetime(raw["timestamp"], unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
        quotes = np.array(raw["indicators"]["quote"][0]["close"], dtype=float)
        adjusted = np.array(raw["indicators"]["adjclose"][0]["adjclose"], dtype=float)
        factor = pd.Series(adjusted / quotes, index=dates).reindex(calendar)
        folder = provider / "features" / ticker.lower()
        folder.mkdir(exist_ok=True)
        for field in ["open", "high", "low", "close", "volume", "factor"]:
            values = factor if field == "factor" else frame[field.title()]
            np.r_[np.float32(0), values.to_numpy(dtype=np.float32)].astype("<f4").tofile(folder / f"{field}.day.bin")
        instruments.append(f"{ticker}\t{calendar[0].date()}\t{calendar[-1].date()}")
        hashes[ticker] = hashlib.sha256((price_cache / f"{ticker}.raw.json").read_bytes()).hexdigest()
        if ticker != "SPY":
            values = frame.rename(columns={c: "$" + c.lower() for c in frame.columns})
            values["$factor"] = factor
            values["instrument"] = ticker
            parts.append(values.reset_index(names="datetime").set_index(["datetime", "instrument"]))
    (provider / "instruments/all.txt").write_text("\n".join(instruments) + "\n")
    (provider / "instruments/research.txt").write_text("\n".join(x for x in instruments if not x.startswith("SPY\t")) + "\n")
    full = pd.concat(parts).sort_index()
    assert full.index.get_level_values("datetime").max() <= pd.Timestamp(end)
    for folder in ["factor_full", "factor_debug"]:
        (destination / folder).mkdir(exist_ok=True)
    full.to_hdf(destination / "factor_full/daily_pv.h5", key="data")
    subset = full.loc[(full.index.get_level_values("datetime") >= "2019-01-01") &
                      full.index.get_level_values("instrument").isin(tickers[:10])]
    subset.to_hdf(destination / "factor_debug/daily_pv.h5", key="data")
    description = ("# US daily research data\n\nMultiIndex: datetime, instrument. Columns: $open, $high, $low, $close, $volume, $factor. "
                   "OHLC are Yahoo-adjusted prices; volume is Yahoo volume; factor is the actual adjclose/close ratio. "
                   f"No VWAP is available. Data ends {end}. Later data is for independent evaluation only, never agent feedback. "
                   "Use only trailing observations; one output per same datetime/instrument. Do not read any other data.\n")
    for folder in ["factor_full", "factor_debug"]:
        (destination / folder / "README.md").write_text(description)
    shutil.copyfile(protocol_path, destination / "protocol.json")
    manifest = {"prepared_at": datetime.now(timezone.utc).isoformat(), "tickers": tickers,
                "purpose": "independent_evaluation" if args.include_holdout_for_evaluation else "agent_research",
                "agent_data_first": str(calendar[0].date()), "agent_data_last": str(calendar[-1].date()),
                "rows": len(full), "debug_rows": len(subset), "source_raw_hashes": hashes,
                "protocol_sha256": hashlib.sha256(protocol_path.read_bytes()).hexdigest()}
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({k: v for k, v in manifest.items() if k != "source_raw_hashes"}, indent=2))


if __name__ == "__main__":
    main()
