#!/usr/bin/env python3
"""TradingAgents 第二意見：對作者新訊號跑多代理人辯論，決策進作者績效帳本評分。

TradingAgents（TauricResearch，0.7.x Python 版）clone 在 ~/Projects/TradingAgents，有自己的
Python 3.12 venv（stock-radar 是 3.10，裝不進來），所以這裡只用子行程呼叫它的
stockradar_run.py。LLM 走本機 Codex CLI（`codex exec`，吃 ~/.codex 的 ChatGPT 登入，
不用 API key）；轉接層在該 repo 的 tradingagents/llm_clients/antigravity_client.py
（也支援 Antigravity `agy -p`，但 Google FAQ 禁止當成外部 agent 迴圈的模型後端，預設不用）。

管線位置：合併晨報送出之後（pipeline_state 的 trading_agents 階段），不拖慢晨報；
結果寫 data/trading-agents/{date}_{T}.json，src/author_recs.py 當成 "TradingAgents"
這位作者讀進帳本，隔天晨報的「🧭 作者訊號」與 /author-recs 頁就看得到。

用法：
    uv run python scripts/trading_agents.py                 # 挑最近的作者買進訊號（最多 TA_MAX 檔）
    uv run python scripts/trading_agents.py --tickers NVDA  # 指定代號
    uv run python scripts/trading_agents.py --dry-run       # 只印會跑哪幾檔
"""
import argparse
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src import author_recs as ar  # noqa: E402

TA_REPO = Path(os.environ.get("TA_REPO", "~/Projects/TradingAgents")).expanduser()
TA_PY = TA_REPO / ".venv" / "bin" / "python"
TA_MAX = int(os.environ.get("TA_MAX", "3"))
TA_TIMEOUT = int(os.environ.get("TA_TIMEOUT", "3600"))       # 一檔約十幾次 codex exec 呼叫


def pick_tickers(days: int = 4, limit: int = TA_MAX) -> list[str]:
    """最近 days 天 Mimi／FOMO 的買進類訊號，去重、排除已跑過的，新的優先。"""
    rep = ar.load_report() or {}
    since = (date.today() - timedelta(days=days)).isoformat()
    done = {p.name.split("_", 1)[1].removesuffix(".json")
            for p in ar.TA_DIR.glob("*.json")} if ar.TA_DIR.exists() else set()
    out = []
    for r in rep.get("recs") or []:
        if (r["source"] in ("MimiVsJames", "FOMO SOC") and r["action"] in ar.BUY_ACTIONS
                and r["date"] >= since and r["ticker"] not in out and r["ticker"] not in done
                and not r["ticker"].endswith((".TW", ".T", ".HK"))):
            out.append(r["ticker"])
    return out[:limit]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", default="")
    ap.add_argument("--date", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if not TA_PY.exists():
        print(f"找不到 TradingAgents venv：{TA_PY}")
        return 1
    tickers = [t.strip().upper() for t in a.tickers.split(",") if t.strip()] or pick_tickers()
    if not tickers:
        print("沒有新的作者買進訊號，今天不跑")
        return 0
    # 分析日＝最近一個美股收盤日（台北早上跑 → 前一天）
    d = a.date or (date.today() - timedelta(days=1)).isoformat()
    print(f"TradingAgents：{','.join(tickers)} @ {d}")
    if a.dry_run:
        return 0
    cmd = [str(TA_PY), str(TA_REPO / "stockradar_run.py"), "--tickers", ",".join(tickers),
           "--date", d, "--out", str(ar.TA_DIR)]
    try:
        proc = subprocess.run(cmd, cwd=TA_REPO, timeout=TA_TIMEOUT, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        print(f"逾時（{TA_TIMEOUT}s），已完成的檔案照樣入帳")
        proc = None
    if proc is not None:
        print((proc.stdout or "")[-3000:])
        if proc.returncode:
            print((proc.stderr or "")[-1500:])
    rep = ar.build_report(refresh_prices=False)
    ta = (rep.get("sources") or {}).get("TradingAgents")
    if ta:
        print(f"帳本：TradingAgents {sum(ta['counts'].values())} 則決策")
    return 0 if proc is not None and proc.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
