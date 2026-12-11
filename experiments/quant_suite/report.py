# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pandas", "numpy", "matplotlib", "pyarrow"]
# ///
"""Render complete/partial quant matrix artifacts without choosing test winners."""
import argparse
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path

import pandas as pd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    directory = args.data
    protocol = json.loads((directory / "protocol.json").read_text())
    manifest = json.loads((directory / "data_manifest.json").read_text())
    rows, completed, periods = [], [], []
    for horizon in protocol["horizons"]:
        path = directory / f"h{horizon}/summary.json"
        if path.exists():
            completed.append(horizon)
            rows.extend(json.loads(path.read_text()))
            reference = directory / f"h{horizon}/all-k10-c10/returns.parquet"
            if reference.exists():
                execution = pd.read_parquet(reference)
                periods.append({"horizon": horizon, "first_entry": str(execution.entry_date.min().date()),
                                "last_exit": str(execution.exit_date.max().date()),
                                "holding_periods": int(execution.date.nunique())})
    if not rows:
        raise RuntimeError("No completed horizon evaluations yet")
    expanded = []
    for row in rows:
        record = {k: v for k, v in row.items() if k != "comparison"}
        comparison = row.get("comparison") or {}
        interval = comparison.get("familywise_interval")
        record["mean_period_advantage"] = comparison.get("mean_advantage")
        record["adjusted_ci_lower"] = interval[0] if interval else None
        record["adjusted_ci_upper"] = interval[1] if interval else None
        expanded.append(record)
    table = pd.DataFrame(expanded)
    table.to_csv(directory / "matrix_results.csv", index=False)
    ok = table.loc[table.status == "ok"].copy()
    default = ok.loc[(ok.universe == "all") & (ok.top_k == 10) & (ok.cost_bps == 10)].copy()
    positive_bounds = int((ok.adjusted_ci_lower > 0).sum())
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    methods = ["momentum_63", "risk_adjusted_momentum", "low_volatility", "lgbm_raw", "lgbm_rank", "ridge_rank", "blend_lgbm_rank", "SPY_buy_hold"]
    selected = default.loc[default.method.isin(methods)]
    fig, axes = plt.subplots(1, 2, figsize=(14, 6), constrained_layout=True)
    for ax, field, title in zip(axes, ["net_cagr", "daily_max_drawdown"], ["Net annualized return (%)", "Daily maximum drawdown (%)"]):
        pivot = selected.pivot(index="method", columns="horizon", values=field).reindex(methods) * 100
        pivot.plot.barh(ax=ax)
        ax.set(title=title, ylabel="", xlabel="%")
        ax.get_legend().remove()
        ax.grid(axis="x", alpha=.2)
    fig.suptitle("Quant matrix: all usable tracked equities, top 10, 10 bps per side")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(.5, -.06),
               ncol=3, title="Holding sessions", frameon=False)
    fig.text(.5, -.11, "Research only: current constituents and retrospective Yahoo adjustments; horizon endpoints differ.",
             ha="center", fontsize=9)
    fig.savefig(directory / "matrix_comparison.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    display = default[["horizon", "method", "net_cagr", "daily_max_drawdown", "positive_year_fraction", "adjusted_ci_lower", "adjusted_ci_upper", "ranking_approved"]].sort_values(["horizon", "method"])
    for column in ["net_cagr", "daily_max_drawdown", "adjusted_ci_lower", "adjusted_ci_upper"]:
        display[column] = display[column].map(lambda x: f"{x:.2%}" if pd.notna(x) else "—")
    ready = completed == protocol["horizons"]
    status = "Complete offline matrix" if ready else "Partial offline matrix — calculations remain"
    pending = [h for h in protocol["horizons"] if h not in completed]
    body = [f"<h1>{status}</h1>", f"<p>Generated {datetime.now(timezone.utc).isoformat()}</p>",
            f"<p>Requested equities: {manifest['requested_equities']}; usable histories: {manifest['usable_equities']}. Completed holding periods: {completed}; pending: {pending}.</p>",
            "<p>Only complete holding periods are measured; horizon endpoints can differ. Annual returns are grouped by entry year, and the final year is partial.</p>",
            pd.DataFrame(periods).to_html(index=False, escape=True),
            "<p><strong>No model is approved to change production ranking.</strong> Today's curated constituents and retrospective Yahoo adjustments fail the point-in-time universe requirement. Reported performance is exploratory and may include substantial survivorship and selection bias.</p>",
            f"<p>Alternatives with a positive familywise-adjusted lower confidence bound versus 63-session momentum: {positive_bounds}. A higher estimated CAGR in an individual cell does not establish an incremental advantage.</p>",
            "<p>Entries occur at next open, exits after the specified sessions. Active baskets fully liquidate/re-enter; SPY buy-and-hold pays only initial/final costs. Drawdown uses daily closes between rebalances. Existing valuation/Mimi scanner rules have not been historically reconstructed.</p>",
            '<img src="matrix_comparison.png" alt="Returns and daily drawdowns across completed holding periods" style="width:100%;max-width:1300px">',
            "<h2>Fixed reference configuration</h2><p>All usable equities, top 10, 10 bps each side. Methods remain in alphabetical order; this table is not a test-selected winner list. Confidence bounds concern mean holding-period advantage versus 63-session momentum.</p>",
            display.to_html(index=False, escape=True),
            "<h2>Unavailable histories</h2>", pd.DataFrame(list(manifest["failures"].items()), columns=["ticker", "reason"]).to_html(index=False, escape=True),
            "<h2>Complete reported grid</h2><p>Raw numeric fields and every method/seed are available in <a href='matrix_results.csv'>matrix_results.csv</a>. Annual returns, selections, predictions, daily wealth and model artifacts are in each horizon directory.</p>",
            "<details><summary>All result cells</summary>", table.to_html(index=False, escape=True), "</details>",
            "<h2>RD-Agent</h2>"]
    rd_path = directory / "rdagent_environment.json"
    rd_evidence = {}
    if rd_path.exists():
        rd_evidence = json.loads(rd_path.read_text())
        body.append("<p>" + escape(rd_evidence.get("assessment_summary", rd_evidence.get("status", "Not assessed"))) + "</p>")
        if rd_evidence.get("case_results"):
            body.append(pd.DataFrame(rd_evidence["case_results"]).to_html(index=False, escape=True))
        independent = rd_evidence.get("independent_model_evaluation", {})
        if independent.get("rows"):
            comparison = pd.DataFrame(independent["rows"])[["model", "segment", "cost_bps_each_side", "CAGR", "max_drawdown", "IC"]]
            for column in ("CAGR", "max_drawdown"):
                comparison[column] = comparison[column].map(lambda value: f"{value:.2%}")
            comparison["IC"] = comparison.IC.round(4)
            body.append("<h3>Independent evaluation of unchanged generated MLP</h3><p>Frozen 2015–2020 training, 2021 validation; feedback 2022–2023; holdout 2024-01-02 through 2026-11-25. Daily TopkDropout 10/2, next-open execution. These baskets differ from the matrix above. Both saved models and six physically truncated-provider prediction replays passed. One seed, current surviving universe and retrospective Yahoo adjustments; no ranking promotion and no claim of statistically established alpha.</p>")
            body.append(comparison.to_html(index=False, escape=True))
        body.append("<details><summary>Execution evidence and initial environment audit</summary><pre>" + escape(rd_path.read_text()) + "</pre></details>")
    else:
        body.append("<p>RD-Agent experiment has no recorded completion evidence.</p>")
    html = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Stock Radar quant research</title><style>body{font:15px/1.6 system-ui;margin:32px;color:#222}table{border-collapse:collapse;font-size:12px;max-width:100%;display:block;overflow:auto}th,td{padding:7px;border:1px solid #ddd;text-align:right}th{background:#eee}pre{white-space:pre-wrap}h1,h2{line-height:1.3}p{max-width:1100px}</style><body>' + "\n".join(body) + "</body></html>"
    (directory / "report.html").write_text(html)
    audit = {"offline_matrix_complete": ready, "completed_horizons": completed, "pending_horizons": pending, "periods": periods,
             "result_rows": len(rows), "invalid_cells": int((table.status != "ok").sum()),
             "positive_adjusted_lower_bounds": positive_bounds,
             "ranking_promotions": int(ok.ranking_approved.sum()),
             "rd_agent_complete": bool(rd_evidence.get("framework_evolution_succeeded", False)),
             "rd_agent_assessment_complete": bool(rd_evidence.get("assessment_complete", False))}
    (directory / "report_status.json").write_text(json.dumps(audit, indent=2) + "\n")
    print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    main()
