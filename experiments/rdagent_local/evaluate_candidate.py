"""Independently evaluate the frozen, executable but agent-rejected MLP.

Host mode freezes source and launches an offline CPU container. Container mode
trains once on 2015–2020, uses 2021 for early stopping, and evaluates 2022–2023
and untouched 2024 onward. No generated source is repaired by this script.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import traceback


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def host(args):
    root = Path(__file__).resolve().parents[2]
    runtime = root / "data/research/rdagent-runtime"
    if not args.attempt.isdigit():
        raise ValueError("Attempt must be numeric")
    case = runtime / f"independent-mlp-v1-attempt{args.attempt}"
    case.mkdir(exist_ok=False)
    frozen = case / "frozen"
    frozen.mkdir()
    source = runtime / "results/model-attempt5/git_ignore_folder/RD-Agent_workspace/20a9d7000345437da75e410714eb56b4/model.py"
    shutil.copyfile(source, frozen / "model.py")
    shutil.copyfile(Path(__file__), frozen / "evaluate_candidate.py")
    manifest = {"started_at": datetime.now(timezone.utc).isoformat(), "candidate_origin": str(source.relative_to(root)),
                "candidate_sha256": digest(source), "evaluator_sha256": digest(Path(__file__)),
                "selection": "Frozen after shape/execution success and agent critic rejection; no holdout results observed",
                "train": ["2015-01-01", "2020-12-22"], "validation": ["2021-01-04", "2021-12-22"],
                "feedback": ["2022-01-03", "2023-12-20"], "holdout_start": "2024-01-02",
                "epochs": 10, "early_stop": 3, "lr": .0002, "batch_size": 512, "weight_decay": .0001,
                "costs_bps_each_side": [10, 25], "seed": 42, "ranking_promotion": False}
    command = ["docker", "--context", "colima-stock-radar-rd"]
    manifest["image_id"] = subprocess.check_output(command + ["image", "inspect", args.image, "--format", "{{.Id}}"], text=True).strip()
    (case / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    invocation = command + ["run", "--rm", "--name", "stock-radar-independent-mlp", "--network", "none",
                            "--cpus", "2", "--memory", "1800m", "--pids-limit", "256",
                            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                            "--env", "RD_WORKFLOW_MODE=model", "--env", "PYTHONPATH=/opt/experiment:/candidate",
                            "--mount", f"type=bind,source={runtime / 'evaluation-input'},target=/input,readonly",
                            "--mount", f"type=bind,source={frozen},target=/candidate,readonly",
                            "--mount", f"type=bind,source={case},target=/run",
                            "--entrypoint", "python", args.image, "/candidate/evaluate_candidate.py", "--container"]
    with (case / "console.log").open("w") as stream:
        try:
            process = subprocess.run(invocation, stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
            manifest["returncode"] = process.returncode
        except subprocess.TimeoutExpired:
            subprocess.run(command + ["rm", "-f", "stock-radar-independent-mlp"], capture_output=True)
            manifest["returncode"] = 124
    manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
    manifest["frozen_source_unchanged"] = digest(frozen / "model.py") == manifest["candidate_sha256"]
    (case / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))
    if manifest["returncode"]:
        raise RuntimeError(f"Independent evaluation failed; inspect {case / 'console.log'}")


def evaluate():
    import ast
    import joblib
    import numpy as np
    import pandas as pd
    import qlib
    import torch
    from qlib.contrib.evaluate import backtest_daily
    from qlib.contrib.model.gbdt import LGBModel
    from qlib.contrib.model.pytorch_general_nn import GeneralPTNN
    from qlib.data.dataset import DatasetH
    from qlib.workflow import R
    from rdagent.utils.qlib import ALPHA20

    torch.manual_seed(42)
    torch.set_num_threads(2)
    np.random.seed(42)
    source = Path("/candidate/model.py").read_text()
    tree = ast.parse(source)
    linear_calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "Linear"]
    assert len(linear_calls) == 3, "Frozen candidate must have two hidden Linear layers and one output"
    assert all(isinstance(n.args[1], ast.Constant) and n.args[1].value == 64 for n in linear_calls[:2])
    manifest = json.loads(Path("/input/manifest.json").read_text())
    assert manifest["purpose"] == "independent_evaluation"
    instruments = manifest["tickers"]
    calendar = Path("/input/provider/calendars/day.txt").read_text().splitlines()
    final = calendar[-7]  # six later opens remain available for the target.
    windows = {"feedback": ["2022-01-03", "2023-12-20"], "holdout": ["2024-01-02", final]}

    def initialize(provider):
        qlib.init(provider_uri=str(provider), region="us", kernels=1, joblib_backend="threading")

    def dataset(end, test):
        handler = {"class": "DataHandlerLP", "module_path": "qlib.data.dataset.handler", "kwargs": {
            "start_time": "2015-01-01", "end_time": end, "instruments": instruments,
            "data_loader": {"class": "QlibDataLoader", "kwargs": {"config": {
                "feature": [list(ALPHA20.values()), list(ALPHA20)],
                "label": [["Ref($open,-6)/Ref($open,-1)-1"], ["LABEL0"]]}}},
            "infer_processors": [{"class": "RobustZScoreNorm", "kwargs": {"fields_group": "feature", "clip_outlier": True,
                "fit_start_time": "2015-01-01", "fit_end_time": "2020-12-22"}}, {"class": "Fillna", "kwargs": {"fields_group": "feature"}}],
            "learn_processors": [{"class": "DropnaLabel"}, {"class": "CSZScoreNorm", "kwargs": {"fields_group": "label"}}]}}
        return DatasetH(handler=handler, segments={"train": ["2015-01-01", "2020-12-22"],
                        "valid": ["2021-01-04", "2021-12-22"], "test": test})

    initialize("/input/provider")
    data = dataset(calendar[-1], windows["feedback"])
    models = {
        "alpha20_lgbm": LGBModel(loss="mse", seed=42, colsample_bytree=.8879, learning_rate=.2, subsample=.8789,
             lambda_l1=205.6999, lambda_l2=580.9768, max_depth=8, num_leaves=210, num_threads=2),
        "generated_mlp": GeneralPTNN(n_epochs=10, lr=.0002, early_stop=3, batch_size=512, weight_decay=.0001,
             metric="loss", loss="mse", n_jobs=2, GPU=-1, seed=42, pt_model_uri="model.model_cls", pt_model_kwargs={"num_features": 20}),
    }
    rows, predictions = [], {}
    for name, model in models.items():
        with R.start(experiment_name=f"independent_{name}"):
            if name == "generated_mlp":
                model.fit(data, save_path=f"/run/{name}.pt")
            else:
                model.fit(data)
            joblib.dump(model, f"/run/{name}.joblib")
            restored = joblib.load(f"/run/{name}.joblib")
            for segment, window in windows.items():
                data.config(segments={"train": ["2015-01-01", "2020-12-22"],
                                      "valid": ["2021-01-04", "2021-12-22"], "test": window})
                prediction = model.predict(data).sort_index()
                replay = restored.predict(data).sort_index()
                assert prediction.index.equals(replay.index) and np.allclose(prediction, replay, equal_nan=True, atol=1e-7)
                assert np.isfinite(prediction.to_numpy()).all()
                predictions[name, segment] = prediction
                prediction.to_frame("score").to_parquet(f"/run/{name}_{segment}_predictions.parquet")
                labels = data.prepare("test", col_set="label", data_key="raw").iloc[:, 0]
                paired = pd.concat([prediction.rename("score"), labels.rename("label")], axis=1).dropna()
                ic = paired.groupby(level="datetime").apply(lambda g: g.score.corr(g.label)).mean()
                rank_ic = paired.groupby(level="datetime").apply(lambda g: g.score.corr(g.label, method="spearman")).mean()
                for bps in [10, 25]:
                    report, _ = backtest_daily(start_time=window[0], end_time=window[1], benchmark="SPY", account=100000000,
                        strategy={"class": "TopkDropoutStrategy", "module_path": "qlib.contrib.strategy", "kwargs": {
                            "signal": prediction, "topk": 10, "n_drop": 2}},
                        exchange_kwargs={"limit_threshold": None, "deal_price": "open", "open_cost": bps / 10000,
                                         "close_cost": bps / 10000, "min_cost": 0})
                    report.to_csv(f"/run/{name}_{segment}_{bps}bps_daily.csv")
                    net = report["return"] - report["cost"]
                    wealth = pd.concat([pd.Series([1.]), (1 + net).cumprod().reset_index(drop=True)], ignore_index=True)
                    rows.append({"model": name, "segment": segment, "first_session": str(report.index.min().date()),
                        "last_session": str(report.index.max().date()), "sessions": len(net), "cost_bps_each_side": bps,
                        "IC": float(ic), "rank_IC": float(rank_ic), "CAGR": float((1 + net).prod() ** (252 / len(net)) - 1),
                        "max_drawdown": float((wealth / wealth.cummax() - 1).min()),
                        "annualized_mean_excess_vs_spy": float((net - report["bench"]).mean() * 252)})
                pd.DataFrame(rows).to_csv("/run/results.csv", index=False)

    prefix_checks = []
    for cutoff in ["2024-12-31", "2025-12-31", "2026-06-30"]:
        provider = Path("/run") / f"prefix-{cutoff}"
        shutil.copytree("/input/provider", provider)
        days = [d for d in calendar if d <= cutoff]
        (provider / "calendars/day.txt").write_text("\n".join(days) + "\n")
        for path in (provider / "features").glob("*/*.day.bin"):
            values = np.fromfile(path, dtype="<f4")
            values[:len(days) + 1].tofile(path)
        for path in (provider / "instruments").glob("*.txt"):
            entries = [line.split("\t") for line in path.read_text().splitlines()]
            path.write_text("\n".join("\t".join([t, start, min(end, cutoff)]) for t, start, end in entries) + "\n")
        initialize(provider)
        truncated = dataset(cutoff, ["2024-01-02", cutoff])
        for name, model in models.items():
            replay = model.predict(truncated).sort_index()
            reference = predictions[name, "holdout"].reindex(replay.index)
            assert reference.notna().all() and np.allclose(reference, replay, rtol=1e-5, atol=1e-6), f"Prefix mismatch: {name} {cutoff}"
            prefix_checks.append({"model": name, "cutoff": cutoff, "prediction_values": len(replay), "passed": True})
        shutil.rmtree(provider)
    status = {"status": "independent_evaluation_completed", "candidate_sha256": digest(Path("/candidate/model.py")),
              "source_unchanged": True, "hidden_layers": 2, "hidden_units": 64,
              "training_epochs_cap": 10, "model_artifact_roundtrip_passed": True, "prefix_replay_checks": prefix_checks,
              "agent_workflow_succeeded": False, "manual_evaluation_of_unmodified_generated_code": True,
              "rows": rows, "ranking_promotions": 0,
              "limitations": ["Current surviving-stock universe", "Retrospectively adjusted Yahoo data", "One model seed and one small local-model candidate", "No claim of statistically established incremental alpha"]}
    Path("/run/status.json").write_text(json.dumps(status, indent=2, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", action="store_true")
    parser.add_argument("--image", default="stock-radar-rd-cpu:3")
    parser.add_argument("--attempt", default="1")
    args = parser.parse_args()
    if args.container:
        try:
            os.chdir("/run")
            evaluate()
        except Exception as exc:
            Path("/run/status.json").write_text(json.dumps({"status": "failed", "error": str(exc), "traceback": traceback.format_exc()}, indent=2) + "\n")
            raise
    else:
        host(args)


if __name__ == "__main__":
    main()
