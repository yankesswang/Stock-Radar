"""CPU/container execution adapter for actual RD-Agent evolution workflows.

The proposal/coder/runner/feedback algorithms stay upstream. This adapter uses
the preinstalled Python environment and adapts the upstream CN/GPU templates
to the frozen US dataset. Run this only inside the experiment container.
"""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import sys
import traceback


def write_json(path, value):
    def clean(item):
        if isinstance(item, dict):
            return {str(k): clean(v) for k, v in item.items()}
        if isinstance(item, (tuple, list)):
            return [clean(v) for v in item]
        if isinstance(item, float) and not math.isfinite(item):
            return None
        if hasattr(item, "item"):
            return clean(item.item())
        return item
    path.write_text(json.dumps(clean(value), indent=2, default=str, allow_nan=False) + "\n")


def adapt_template(content):
    content = content.replace('"~/.qlib/qlib_data/cn_data"', '"/input/provider"')
    content = content.replace("region: cn", "region: us").replace("&market csi300", "&market research")
    content = content.replace("&benchmark SH000300", "&benchmark SPY")
    content = content.replace("Ref($close, -2)/Ref($close, -1) - 1", "Ref($open, -6)/Ref($open, -1) - 1")
    if "seed: 42" not in content:
        content = content.replace("            loss: mse", "            loss: mse\n            seed: 42")
    for old, new in [("topk: 50", "topk: 10"), ("n_drop: 5", "n_drop: 2"),
                     ("limit_threshold: 0.095", "limit_threshold: null"), ("deal_price: close", "deal_price: open"),
                     ("open_cost: 0.0005", "open_cost: 0.001"), ("close_cost: 0.0015", "close_cost: 0.001"),
                     ("min_cost: 5", "min_cost: 0"), ("num_threads: 20", "num_threads: 2"),
                     ("n_jobs: 20", "n_jobs: 2"), ("GPU: 0", "GPU: -1")]:
        content = content.replace(old, new)
    return content


def has_valid_backtest(result):
    if result is None:
        return False
    values = result.to_dict() if hasattr(result, "to_dict") else result
    if not isinstance(values, dict):
        return False
    required = ("IC", "1day.excess_return_with_cost.annualized_return")
    return all(isinstance(values.get(key), (float, int)) and math.isfinite(values[key]) for key in required)


def configure(mode):
    protocol = json.loads(Path("/input/protocol.json").read_text())
    settings = {
        "BACKEND": "local_backend.OllamaBackend", "CHAT_MODEL": protocol["chat_model"],
        "RD_WORKFLOW_MODE": mode,
        "EMBEDDING_MODEL": protocol["embedding_model"], "CHAT_STREAM": "false",
        "CHAT_TOKEN_LIMIT": "11000", "MAX_RETRY": "1", "TIMEOUT_FAIL_LIMIT": "1",
        "EMBEDDING_MAX_LENGTH": "1500", "USE_CHAT_CACHE": "true", "DUMP_CHAT_CACHE": "true",
        "USE_EMBEDDING_CACHE": "true", "DUMP_EMBEDDING_CACHE": "true",
        "PROMPT_CACHE_PATH": "/run/prompt_cache.db", "RD_BACKEND_LOG": "/run/backend_calls.jsonl",
        "RD_MAX_CHAT_CALLS": str(protocol["max_chat_calls_per_workflow"]),
        "FACTOR_COSTEER_DATA_FOLDER": "/input/factor_full", "FACTOR_COSTEER_DATA_FOLDER_DEBUG": "/input/factor_debug",
        "FACTOR_COSTEER_MAX_LOOP": "3", "MODEL_COSTEER_MAX_LOOP": "3", "COSTEER_MAX_LOOP": "3",
        "FACTOR_COSTEER_FAIL_TASK_TRIAL_LIMIT": "3", "MODEL_COSTEER_FAIL_TASK_TRIAL_LIMIT": "3",
        "MODEL_COSTEER_ENV_TYPE": "conda", "MULTI_PROC_N": "1", "STEP_SEMAPHORE": "1",
        "CONDA_DEFAULT_ENV": "preinstalled_cpu_pip_adapter",
        "CUDA_VISIBLE_DEVICES": "", "MLFLOW_TRACKING_URI": "file:/run/mlruns",
        "MLFLOW_DISABLE_AGENT_HINT": "1",
    }
    for prefix in ("QLIB_FACTOR_", "QLIB_MODEL_"):
        settings |= {prefix + "TRAIN_START": protocol["training"][0], prefix + "TRAIN_END": protocol["training"][1],
                     prefix + "VALID_START": protocol["validation"][0], prefix + "VALID_END": protocol["validation"][1],
                     prefix + "TEST_START": protocol["research_feedback_backtest"][0],
                     prefix + "TEST_END": protocol["research_feedback_backtest"][1], prefix + "EVOLVING_N": "3"}
    os.environ.update(settings)
    import rdagent
    import rdagent.utils.env as env

    def bin_path(self):
        self.bin_path = str(Path(sys.executable).parent) + ":" + os.environ["PATH"]

    # This replaces environment provisioning only; the actual native Qlib and
    # generated-code subprocesses run in the enclosing Linux CPU container.
    env.CondaConf._update_bin_path = bin_path
    env.QlibCondaEnv.prepare = lambda self: None
    original_local_run = env.LocalEnv._run

    def cpu_run(self, entry=None, local_path=None, env=None, **kwargs):
        environment = dict(env or {})
        environment["PYTHONPATH"] = "/opt/experiment:" + environment.get("PYTHONPATH", ".")
        environment["NUMEXPR_NUM_THREADS"] = "2"
        return original_local_run(self, entry=entry, local_path=local_path, env=environment, **kwargs)

    env.LocalEnv._run = cpu_run
    import rdagent.utils.qlib as feature_utils
    feature_utils.TEST_FEATURE_CODE = '''import qlib
from qlib.data import D
qlib.init(provider_uri="/input/provider", region="us", kernels=1)
expressions = {experessions}
df = D.features(["AAPL"], expressions, start_time="2019-01-01", end_time="2020-08-31")
assert len(df) > 100
'''
    base = Path("/run/base_features")
    base.mkdir(exist_ok=True)
    write_json(base / "base_factors.json", feature_utils.ALPHA20)
    import rdagent.scenarios.qlib.experiment.workspace as workspace
    upstream_execute = workspace.QlibFBWorkspace.execute

    def bounded_execute(self, qlib_config_name="conf.yaml", run_env=None, *args, **kwargs):
        run_env = dict(run_env or {})
        run_env["n_epochs"] = str(min(10, int(run_env.get("n_epochs", "10"))))
        run_env["early_stop"] = str(min(3, int(run_env.get("early_stop", "3"))))
        run_env["batch_size"] = "512"
        return upstream_execute(self, qlib_config_name, run_env, *args, **kwargs)

    workspace.QlibFBWorkspace.execute = bounded_execute
    templates = Path(next(iter(rdagent.__path__))) / "scenarios/qlib/experiment"
    for folder in ("factor_template", "model_template"):
        for path in (templates / folder).glob("*.yaml"):
            path.write_text(adapt_template(path.read_text()))
    # Default qlib.init() used by result readers points to the same public data.
    default = Path.home() / ".qlib/qlib_data/cn_data"
    default.parent.mkdir(parents=True, exist_ok=True)
    if not default.exists():
        default.symlink_to("/input/provider")
    write_json(Path("/run/environment.json"), {"mode": mode, "protocol": protocol,
               "execution_adapter": "Preinstalled pip interpreter; upstream Conda provisioning replaced by CPU container environment",
               "packages": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()},
               "adapter_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    return protocol, base


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["factor", "model", "preflight", "baseline"], required=True)
    args = parser.parse_args()
    start = datetime.now(timezone.utc).isoformat()
    try:
        protocol, base = configure(args.mode)
        if args.mode == "baseline":
            from rdagent.scenarios.qlib.developer.factor_runner import QlibFactorRunner
            from rdagent.scenarios.qlib.experiment.factor_experiment import QlibFactorExperiment
            control = QlibFactorExperiment(sub_tasks=[])
            control.base_features = json.loads((base / "base_factors.json").read_text())
            evaluated = QlibFactorRunner(scen=None).develop(control)
            if not has_valid_backtest(evaluated.result):
                raise RuntimeError("Official ALPHA20 baseline produced no finite IC and cost-adjusted backtest metrics")
            write_json(Path("/run/status.json"), {"status": "baseline_passed", "mode": args.mode,
                       "started_at": start, "finished_at": datetime.now(timezone.utc).isoformat(),
                       "metrics": evaluated.result.to_dict(),
                       "workspace": str(evaluated.experiment_workspace.workspace_path),
                       "generated_candidate": False, "production_ranking_approved": False})
            return
        if args.mode == "preflight":
            from local_backend import OllamaBackend
            backend = OllamaBackend()
            text = backend.build_messages_and_create_chat_completion(
                user_prompt='Return the JSON object {"ready": true}.', response_format={"type": "json_object"})
            assert json.loads(text)["ready"] is True
            vector = backend.create_embedding(["trailing price momentum", "realized volatility"])
            assert len(vector) == 2 and len(vector[0]) >= 100
            import numpy as np
            assert np.linalg.norm(vector[0]) > 0 and np.linalg.norm(np.array(vector[0]) - vector[1]) > 1e-3
            from rdagent.utils.qlib import validate_qlib_features
            assert validate_qlib_features(["Ref($close,5)/$close"])
            write_json(Path("/run/status.json"), {"status": "preflight_passed", "started_at": start,
                       "chat": True, "embedding_dimensions": len(vector[0]), "qlib_feature_execution": True})
            return
        if args.mode == "factor":
            from rdagent.app.qlib_rd_loop.factor import FactorRDLoop
            from rdagent.app.qlib_rd_loop.conf import FACTOR_PROP_SETTING
            workflow = FactorRDLoop(FACTOR_PROP_SETTING)
            request = "Propose exactly ONE causal OHLCV factor complementary to ALPHA20. US stocks; no VWAP or fundamentals. Use only trailing data. Avoid future shifts and across-time normalization."
        else:
            from rdagent.app.qlib_rd_loop.model import ModelRDLoop
            from rdagent.app.qlib_rd_loop.conf import MODEL_PROP_SETTING
            workflow = ModelRDLoop(MODEL_PROP_SETTING)
            request = "Propose exactly ONE small Tabular PyTorch feed-forward MLP for 20 ALPHA20 features, at most two hidden layers and 64 hidden units. One input vector per instrument/session. No recurrence, GRU, LSTM, attention, or input-size enumeration. CPU only. Keep the exact model_cls interface. Maximum 10 epochs. Keep all prose fields including notes concise, under 100 words each."
        workflow._init_base_features(str(base))
        workflow.plan["user_instruction"] = request + (
            " The actual experiment uses 50 US equities, SPY benchmark, 5-session next-open return target, "
            "daily Top10/2-drop portfolio at next-session open, 10bps each side, and no daily price limits. "
            "Training is 2015-2020, validation 2021, research feedback 2022-2023. "
            "2024-2026 is unavailable to this research loop.")
        asyncio.run(workflow.run(loop_n=1, all_duration="20m"))
        history = workflow.trace.hist
        if not history:
            raise RuntimeError("No completed RD-Agent evolution record")
        experiment, feedback = history[-1]
        result = getattr(experiment, "result", None)
        export = Path("/run/generated")
        export.mkdir(exist_ok=True)
        for i, item in enumerate(getattr(experiment, "sub_workspace_list", [])):
            folder = export / str(i)
            folder.mkdir(exist_ok=True)
            for name, code in getattr(item, "file_dict", {}).items():
                if isinstance(code, str) and Path(name).name == name:
                    (folder / name).write_text(code)
        has_candidate = bool(getattr(experiment, "sub_tasks", [])) and any(export.glob("*/*.py"))
        valid_result = has_valid_backtest(result)
        write_json(Path("/run/status.json"), {"status": "completed" if valid_result and has_candidate else "completed_without_valid_result",
                   "mode": args.mode, "started_at": start, "finished_at": datetime.now(timezone.utc).isoformat(),
                   "evolution_records": len(history), "hypothesis": str(getattr(experiment, "hypothesis", "")),
                   "metrics": result.to_dict() if hasattr(result, "to_dict") else result,
                   "feedback": str(feedback), "agent_accepts_candidate": bool(getattr(feedback, "decision", False)),
                   "production_ranking_approved": False})
    except Exception as exc:
        write_json(Path("/run/status.json"), {"status": "failed", "mode": args.mode, "started_at": start,
                   "error_type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc(),
                   "production_ranking_approved": False})
        raise


if __name__ == "__main__":
    main()
