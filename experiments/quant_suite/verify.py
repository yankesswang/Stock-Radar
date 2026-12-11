# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pandas", "numpy", "pyarrow"]
# ///
"""Audit actual source/data hashes, temporal boundaries and matrix coverage."""
import argparse
import ast
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    directory = args.data
    protocol = json.loads((directory / "protocol.json").read_text())
    manifest = json.loads((directory / "data_manifest.json").read_text())
    features = json.loads((directory / "feature_manifest.json").read_text())
    for ticker, item in manifest["valid"].items():
        assert digest(directory / f"prices/{ticker}.csv") == item["csv_sha256"], ticker
        assert digest(directory / f"prices/{ticker}.json") == item["raw_sha256"], ticker
    assert digest(directory / "source/quant_factors.py") == features["factor_source_sha256"]
    # prepare.py serializes frozen JSON; formatting/newline bytes may differ.
    assert json.loads((directory / "source/protocol.json").read_text()) == protocol
    # Verify that production additions did not change the factors used in training.
    root = Path(__file__).resolve().parents[2]
    original = ast.parse((directory / "source/quant_factors.py").read_text())
    current = ast.parse((root / "src/analysis/quant_factors.py").read_text())
    imports = (ast.Import, ast.ImportFrom)
    old_nodes = [n for n in original.body if not isinstance(n, imports)]
    new_nodes = [n for n in current.body if not isinstance(n, imports)
                 and not (isinstance(n, ast.FunctionDef) and n.name == "daily_snapshot")]
    assert [ast.dump(n) for n in old_nodes] == [ast.dump(n) for n in new_nodes]
    # Round-trip a representative official Qlib feature against original CSVs.
    checked = 0
    for path in sorted((directory / "features").glob("*.parquet"))[:3]:
        frame = pd.read_parquet(path)
        ticker = frame.index.get_level_values("ticker")[0]
        source = pd.read_csv(directory / f"prices/{ticker}.csv", index_col=0, parse_dates=True)
        stock = frame.xs(ticker, level="ticker")
        expected = source.Open / source.Close
        actual = stock.OPEN0.reindex(expected.index)
        finite = np.isfinite(expected) & np.isfinite(actual)
        assert finite.sum() >= 253
        np.testing.assert_allclose(actual[finite], expected[finite], rtol=1e-5)
        checked += 1
    horizons = {}
    for horizon in protocol["horizons"]:
        folder = directory / f"h{horizon}"
        if not folder.exists():
            horizons[str(horizon)] = {"complete": False, "completed_years": []}
            continue
        signature = json.loads((folder / "signature.json").read_text())
        assert signature["run_sha256"] == digest(directory / "source/run.py")
        assert signature["protocol_sha256"] == digest(directory / "protocol.json")
        assert signature["data_manifest_sha256"] == digest(directory / "data_manifest.json")
        years = []
        for fold_path in sorted(folder.glob("fold-*.json")):
            fold = json.loads(fold_path.read_text())
            year = fold["year"]
            assert pd.Timestamp(fold["train_last_outcome"]) < pd.Timestamp(year - 1, 7, 1)
            assert pd.Timestamp(fold["validation_last_outcome"]) < pd.Timestamp(year, 1, 1)
            predictions = pd.read_parquet(folder / f"predictions-{year}.parquet")
            assert predictions.index.is_unique and np.isfinite(predictions.to_numpy()).all()
            dates = predictions.index.get_level_values("date")
            assert dates.min() >= pd.Timestamp(year, 1, 1) and dates.max() < pd.Timestamp(year + 1, 1, 1)
            years.append(year)
        summary = folder / "summary.json"
        complete = summary.exists()
        if complete:
            results = json.loads(summary.read_text())
            assert all(r["horizon"] == horizon for r in results)
            cells = {(r["universe"], r["top_k"], r["cost_bps"]) for r in results}
            assert len(cells) == 2 * len(protocol["top_k"]) * len(protocol["cost_bps_per_side"])
            assert not any(r.get("ranking_approved", False) for r in results)
            expected_methods = set(protocol["factor_baselines"] + protocol["controls"] + protocol["models"])
            expected_methods |= {"validation_selected_model"}
            expected_methods |= {f"{m}_s{s}" for m in protocol["models"]
                                 for s in (protocol["seeds"] if m.startswith("lgbm") else [42])}
            expected_methods |= {f"blend_{m}" for m in [*protocol["models"], "validation_selected_model"]}
            for status_file in folder.glob("*/status.json"):
                status = json.loads(status_file.read_text())
                if status["status"] == "complete":
                    returns = pd.read_parquet(status_file.parent / "returns.parquet")
                    observed_methods = set(returns.method) | {"SPY_buy_hold"}
                    assert observed_methods == expected_methods
                    assert (returns.date < returns.entry_date).all()
                    assert (returns.entry_date < returns.exit_date).all()
                    for _, group in returns.groupby("method"):
                        assert list(group.exit_date.iloc[:-1]) == list(group.entry_date.iloc[1:])
                    wealth = pd.read_parquet(status_file.parent / "daily_wealth.parquet")
                    assert not wealth.duplicated(["date", "method"]).any()
                    assert (wealth.nav > 0).all()
        horizons[str(horizon)] = {"complete": complete, "completed_years": years}
    result = {"audit_passed": True, "all_horizons_complete": all(v["complete"] for v in horizons.values()),
              "hashed_source_histories": len(manifest["valid"]), "qlib_roundtrip_batches_checked": checked,
              "horizons": horizons}
    (directory / "audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
