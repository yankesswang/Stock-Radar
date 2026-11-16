#!/usr/bin/env python3
"""
盤後管線第一段（ai_cards 階段）：Mimi 同步 → 持倉快照 → AI 持倉卡。

2026-11-14 以前這三件事散在兩個 launchd：
  - 05:00 stock-digest-portfolio.sh：快照 + AI 卡（靠「星期幾」決定跑不跑）
  - 07:00 stock-digest.sh：Mimi 同步 + 快照（之後才跑 horizon 新聞摘要）
現在由 backend 的盤後管線（scripts/pipeline_state.STAGES）在交易日統一觸發，
做完 war_room 就接著起跑，不用等固定時間。

用法：
    uv run python scripts/morning_prep.py            # 正常（AI 卡只重產有動靜的持倉）
    uv run python scripts/morning_prep.py --full     # AI 卡全部重跑
    uv run python scripts/morning_prep.py --skip-cards
"""
import argparse
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

BACKEND = "http://127.0.0.1:6000"
DB_PATH = PROJECT_ROOT / "backend" / "stock_valuation.db"


def _snapshot_date() -> str | None:
    try:
        with sqlite3.connect(DB_PATH) as con:
            row = con.execute("SELECT MAX(snapshot_date) FROM portfolio_snapshots").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def mimi_sync() -> None:
    try:
        r = requests.post(f"{BACKEND}/api/mimi/sync", timeout=120)
        print(f"[prep] Mimi 同步：{r.status_code} {r.text[:120]}")
    except requests.RequestException as e:
        print(f"[prep] Mimi 同步失敗（不阻斷）：{e}")


def ensure_snapshot() -> None:
    today = date.today().isoformat()
    if _snapshot_date() == today:
        print("[prep] 今日持倉快照已存在")
        return
    try:
        requests.post(f"{BACKEND}/api/scheduler/report/run", timeout=15)
    except requests.RequestException as e:
        print(f"[prep] 觸發每日報告失敗（不阻斷）：{e}")
        return
    for i in range(60):
        time.sleep(3)
        if _snapshot_date() == today:
            print(f"[prep] 持倉快照已更新（{(i + 1) * 3}s）")
            return
    print(f"[prep] ⚠️ 等快照逾時，沿用 {_snapshot_date()}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="AI 卡全部重跑")
    ap.add_argument("--skip-cards", action="store_true")
    args = ap.parse_args()

    try:
        requests.get(f"{BACKEND}/api/health", timeout=10).raise_for_status()
    except requests.RequestException as e:
        print(f"[prep] backend 不通：{e}")
        return 1

    mimi_sync()
    ensure_snapshot()
    if args.skip_cards:
        return 0

    # AI 卡直接在本行程產（不經 HTTP 輪詢狀態）；額度用罄由 ai_report 自己登記補跑
    from backend.app.routers.ai_report import generate_ai_portfolio_report
    res = generate_ai_portfolio_report(full=args.full)
    print(f"[prep] AI 卡：{res.get('ok')}/{res.get('total')}，錯誤 {len(res.get('errors') or [])}")
    if res.get("deferred_until"):
        print("[prep] claude 額度用罄，AI 卡已登記補跑")
        # 一張都沒產出才算失敗；沿用舊卡的還是能給 war_room 用
        return 0 if res.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
