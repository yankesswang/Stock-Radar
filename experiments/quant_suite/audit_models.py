# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pyqlib==0.9.7", "pytest==9.0.2"]
# ///
"""Reload every finished model and reproduce three complete cross-sections/year.

Only completed fold manifests count. Incomplete live training is not treated
as failed or restarted. Model loading happens only in the research environment.
"""
import argparse
import hashlib
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    directory = args.data
    names = json.loads((directory / "feature_manifest.json").read_text())["names"]
    protocol = json.loads((directory / "protocol.json").read_text())
    folds, witness_dates = [], set()
    for horizon in protocol["horizons"]:
        for fold_path in sorted((directory / f"h{horizon}").glob("fold-*.json")):
            fold = json.loads(fold_path.read_text())
            predictions = pd.read_parquet(fold_path.parent / f"predictions-{fold['year']}.parquet")
            dates = predictions.index.get_level_values("date").unique().sort_values()
            chosen = [dates[0], dates[len(dates) // 2], dates[-1]]
            witness_dates.update(chosen)
            folds.append((fold_path.parent, fold, predictions.loc[predictions.index.get_level_values("date").isin(chosen)]))
    if not folds:
        raise RuntimeError("No finished model folds")
    parts = []
    for path in sorted((directory / "features").glob("*.parquet")):
        frame = pd.read_parquet(path, columns=[*names, "eligible"])
        mask = frame.eligible & frame.index.get_level_values("date").isin(witness_dates)
        parts.append(frame.loc[mask, names])
    raw = pd.concat(parts).sort_index().astype("float32")
    ranked = raw.groupby(level="date").rank(pct=True).fillna(.5).astype("float32")
    evidence, verified_predictions = [], 0
    for folder, fold, expected in folds:
        for method in protocol["models"]:
            x = raw if method == "lgbm_raw" else ranked
            matrix = x.reindex(expected.index).to_numpy(dtype=np.float32)
            seeds = protocol["seeds"] if method.startswith("lgbm") else [42]
            columns = []
            for seed in seeds:
                column = f"{method}_s{seed}"
                if method.startswith("lgbm"):
                    path = folder / f"{method}-{fold['year']}-{seed}.txt"
                    model = lgb.Booster(model_file=str(path))
                    actual = model.predict(matrix, num_threads=2)
                else:
                    path = folder / f"{method}-{fold['year']}.npz"
                    with np.load(path, allow_pickle=False) as parameters:
                        actual = matrix @ parameters["coef"] + parameters["intercept"]
                np.testing.assert_allclose(actual, expected[column], rtol=1e-5, atol=1e-5,
                                           err_msg=str(path))
                evidence.append({"model": str(path.relative_to(directory)),
                                 "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                                 "checked_predictions": len(expected)})
                columns.append(column)
                verified_predictions += len(expected)
            averaged = expected[columns].groupby(level="date").rank(pct=True).mean(axis=1)
            np.testing.assert_allclose(averaged, expected[method])
        selected = fold["validation_selected_model"]
        expected_selected = max(fold["models"], key=lambda k: fold["models"][k]["validation_rank_ic"])
        assert selected == expected_selected
        np.testing.assert_array_equal(expected.validation_selected_model, expected[selected])
        print(f"Verified h{fold['horizon']}/{fold['year']}: {len(expected)} cross-sectional rows", flush=True)
    expected_folds = len(protocol["horizons"]) * (pd.Timestamp(protocol["data_end_exclusive"]).year - protocol["first_test_year"] + 1)
    result = {"audit_passed": True, "complete": len(folds) == expected_folds,
              "verified_folds": len(folds), "expected_folds": expected_folds,
              "verified_models": len(evidence), "reproduced_prediction_values": verified_predictions,
              "scope": "Three full signal-day cross-sections per completed year, every saved model and seed; ensemble and validation selection consistency",
              "models": evidence}
    (directory / "model_audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "models"}, indent=2))


if __name__ == "__main__":
    main()
