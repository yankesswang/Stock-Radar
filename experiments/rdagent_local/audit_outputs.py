"""Summarize real execution evidence and flag obvious future-looking factor code.

Static checks are a rejection aid, not a proof of causality. Successful candidates
still require prefix replay and evaluation on the untouched later period.
"""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path


def negative_literal(node):
    return isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)) and node.operand.value > 0


def source_warnings(source, temporal=True):
    warnings = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"Invalid Python syntax at line {exc.lineno}"]
    if not temporal:
        return warnings
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr in ("shift", "pct_change", "diff"):
            periods = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "periods"), None)
            if negative_literal(periods):
                warnings.append(f"Line {node.lineno}: negative {node.func.attr} period can use future observations")
        if node.func.attr in ("bfill", "backfill"):
            warnings.append(f"Line {node.lineno}: backward fill can use future observations")
        if node.func.attr == "rolling" and any(k.arg == "center" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords):
            warnings.append(f"Line {node.lineno}: centered rolling window can use future observations")
    return warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path("data/research/rdagent-runtime"))
    parser.add_argument("--attempt", default="3")
    parser.add_argument("--model-attempt", default=None)
    args = parser.parse_args()
    cases = {}
    for case in sorted((args.runtime / "results").glob("*-attempt*")):
        status_path = case / "status.json"
        status = json.loads(status_path.read_text()) if status_path.exists() else {"status": "missing_terminal_status"}
        host_path = case / "host_manifest.json"
        if not status_path.exists() and host_path.exists():
            host = json.loads(host_path.read_text())
            if "finished_at" in host:
                status = {"status": host.get("status", "failed_without_status"), "returncode": host.get("returncode")}
        calls_path = case / "backend_calls.jsonl"
        calls = [json.loads(line) for line in calls_path.read_text().splitlines()] if calls_path.exists() else []
        chats = [call for call in calls if call.get("kind") == "chat"]
        sources = list((case / "generated").glob("*/*.py"))
        factor_sources = list((case / "git_ignore_folder/RD-Agent_workspace").glob("*/factor.py"))
        model_sources = list((case / "git_ignore_folder/RD-Agent_workspace").glob("*/model.py")) if case.name.startswith("model-") else []
        files = []
        for path in sorted(set(sources + factor_sources + model_sources)):
            files.append({"path": str(path.relative_to(args.runtime)), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                          "static_warnings": source_warnings(path.read_text(), temporal=case.name.startswith("factor-")),
                          "causality_proven": False})
        metrics = status.get("metrics") or {}
        evaluated = all(isinstance(metrics.get(key), (float, int)) and math.isfinite(metrics[key])
                        for key in ("IC", "1day.excess_return_with_cost.annualized_return"))
        cases[case.name] = {"status": status["status"], "evaluated_backtest": evaluated,
                            "generated_candidate_evaluated": evaluated and bool(sources) and status["status"] == "completed",
                            "chat_calls": len(chats), "truncated_chat_calls": sum(call.get("done_reason") == "length" for call in chats),
                            "failed_chat_calls_recorded": sum(call.get("kind") == "chat_error" for call in calls),
                            "input_tokens": sum(call.get("prompt_eval_count") or 0 for call in chats),
                            "output_tokens": sum(call.get("eval_count") or 0 for call in chats),
                            "files": files, "production_ranking_approved": False}
    selected_names = {mode: f"{mode}-attempt{args.model_attempt if mode == 'model' and args.model_attempt else args.attempt}"
                      for mode in ("preflight", "baseline", "factor", "model")}
    selected = {mode: cases.get(name, {}) for mode, name in selected_names.items()}
    terminal = all(v.get("status") and v["status"] != "missing_terminal_status" for v in selected.values())
    dates = (args.runtime / "input/provider/calendars/day.txt").read_text().splitlines()
    manifest = json.loads((args.runtime / "input/manifest.json").read_text())
    protocol_hash = hashlib.sha256((args.runtime / "input/protocol.json").read_bytes()).hexdigest()
    independent_path = args.runtime / "independent-mlp-v1-attempt1"
    independent_status_path = independent_path / "status.json"
    independent = json.loads(independent_status_path.read_text()) if independent_status_path.exists() else {}
    if independent.get("status") == "independent_evaluation_completed":
        independent_manifest = json.loads((independent_path / "manifest.json").read_text())
        assert independent_manifest["returncode"] == 0 and independent_manifest["frozen_source_unchanged"]
        assert independent["candidate_sha256"] == hashlib.sha256((independent_path / "frozen/model.py").read_bytes()).hexdigest()
        assert independent["model_artifact_roundtrip_passed"] and len(independent["prefix_replay_checks"]) == 6
        assert all(check["passed"] for check in independent["prefix_replay_checks"])
    audit = {"observed_at": datetime.now(timezone.utc).isoformat(), "selected_cases": selected_names,
             "audit_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             "all_selected_cases_terminal": terminal, "agent_input_last_session": max(dates),
             "later_period_excluded_from_agent": max(dates) < "2024-01-01",
             "input_protocol_hash_verified": protocol_hash == manifest["protocol_sha256"],
             "evaluated_generated_candidates": sum(v.get("generated_candidate_evaluated", False) for v in selected.values()),
             "independently_evaluated_generated_models": int(independent.get("status") == "independent_evaluation_completed"),
             "independent_evaluation": independent,
             "cases": cases, "ranking_promotions": 0,
             "limitations": ["Static source warnings are not a full causal replay", "Failed candidates have no held-out performance estimate", "Current surviving-stock universe cannot satisfy the point-in-time promotion gate"]}
    destination = args.runtime / "execution_audit.json"
    destination.write_text(json.dumps(audit, indent=2, allow_nan=False) + "\n")
    print(json.dumps({k: v for k, v in audit.items() if k != "cases"}, indent=2))


if __name__ == "__main__":
    main()
