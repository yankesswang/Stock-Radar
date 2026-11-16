"""盤中戰情 API（邏輯在 src/intraday/）。

GET  /api/intraday/feed            決策 + 事件 + 重大新聞 + 盤勢快照（前端 /live 一次拿齊）
GET  /api/intraday/news?ticker=    系統收過的新聞（agent 也會 curl 這支）
GET  /api/intraday/status          時段、上一輪結果、今日叫醒次數、設定
POST /api/intraday/config          {enabled, agent_enabled, push, max_runs_per_day, ...}
POST /api/intraday/run             立刻巡一輪（?agent=false 只跑規則）
POST /api/intraday/ask             {ticker, question} 手動請經理人看一檔（不受預算限制）

背景：main.py lifespan 啟動 intraday_loop()，每 30 秒看一次「該不該巡」，
真正的間隔由 src/intraday/loop.session() 決定（盤中 3 分、盤前盤後 10 分、其餘不巡）。
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..config import settings

if str(settings.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(settings.PROJECT_ROOT))
from src.intraday import agent as ia, loop as il, store, triage  # noqa: E402

router = APIRouter()


async def intraday_loop() -> None:
    await asyncio.sleep(20)   # 讓 backend 先起來
    while True:
        try:
            cfg = ia.load_config()
            if cfg["enabled"] and il.due():
                await asyncio.get_event_loop().run_in_executor(None, il.cycle)
        except Exception as exc:
            il._state["last_result"] = {"error": str(exc)[:300]}
            il._state["last_cycle"] = datetime.now().timestamp()
        await asyncio.sleep(30)


def _scored(d: dict, snap: dict | None) -> dict:
    """決策事後計分：決策價 → 現價，扣掉同期 SPY。方向依 action 判斷對錯。"""
    now_px = spy_now = None
    if snap:
        st_ = snap["stocks"].get(d["ticker"]) or {}
        now_px = st_.get("live_price") or st_.get("price")
        spy_now = ((snap.get("ext_indexes") or {}).get("SPY") or {}).get("price") \
            or (snap["indexes"].get("SPY") or {}).get("price")
    if now_px and d.get("price"):
        move = (now_px / d["price"] - 1) * 100
        spy_move = (spy_now / d["spy_price"] - 1) * 100 if spy_now and d.get("spy_price") else 0
        d["since_pct"] = round(move, 2)
        d["since_excess_pct"] = round(move - spy_move, 2)
        sign = {"add": 1, "open": 1, "hold": 0, "trim": -1, "exit": -1, "stop_loss": -1,
                "hedge": -1, "avoid": -1, "watch": 0}.get(d["action"], 0)
        d["since_verdict"] = None if sign == 0 or abs(move) < 0.3 else ("right" if move * sign > 0 else "wrong")
    return d


@router.get("/feed")
def feed(hours: int = 24):
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    snap = il.last_snapshot()
    decisions = [_scored(d, snap) for d in
                 store.rows("SELECT * FROM decisions WHERE created_at>=? ORDER BY id DESC LIMIT 60", (since,))]
    events = store.rows("SELECT * FROM events WHERE created_at>=? ORDER BY id DESC LIMIT 80", (since,))
    news = store.rows("SELECT * FROM news WHERE fetched_at>=? AND severity!='low' "
                      "ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT 120", (since,))
    runs = store.rows("SELECT * FROM runs WHERE started_at>=? ORDER BY id DESC LIMIT 20", (since,))
    market = None
    if snap:
        market = {
            "indexes": {k: {"price": v.get("price"), "change_percent": v.get("change_percent")}
                        for k, v in snap["indexes"].items()},
            "sectors": snap["sectors"],
            "market_state": snap.get("market_state"),
            "stocks": sorted(
                ({k: s.get(k) for k in ("ticker", "price", "live_price", "change_pct", "ext_change_pct",
                                         "ext_excess_spy", "ext_z", "session", "excess_spy", "excess_sector",
                                         "sector_etf", "z", "held", "portfolio_weights", "unrealized_pct",
                                         "crossings")} for s in snap["stocks"].values()),
                key=lambda s: -abs((s.get("ext_z") if s.get("ext_z") is not None else s.get("z")) or 0)),
            "ext_indexes": snap.get("ext_indexes"), "session": snap.get("session"),
            "as_of": snap.get("ts"),
        }
    return {"decisions": decisions, "events": events, "news": news, "runs": runs, "market": market,
            "status": status()}


@router.get("/news")
def news(ticker: str | None = None, hours: int = 24, severity: str | None = None):
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    sql, args = "SELECT * FROM news WHERE fetched_at>=?", [since]
    if ticker:
        sql += " AND ticker=?"
        args.append(ticker.upper())
    if severity:
        sql += " AND severity=?"
        args.append(severity)
    return store.rows(sql + " ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT 100", tuple(args))


@router.get("/status")
def status():
    name, interval = il.session()
    cfg = ia.load_config()
    il.last_snapshot()   # 重啟後把上一輪的時間與結果從磁碟補回來
    last = il._state.get("last_cycle")
    return {
        "session": name, "interval_seconds": interval, "running": il._state["running"],
        "last_cycle": datetime.fromtimestamp(last).isoformat(timespec="seconds") if last else None,
        "last_result": il._state.get("last_result"),
        "runs_today": len(ia.runs_today()), "config": cfg,
        "pending_events": len(triage.pending()),
    }


class ConfigIn(BaseModel):
    enabled: bool | None = None
    agent_enabled: bool | None = None
    push: bool | None = None
    model: str | None = None
    max_runs_per_day: int | None = None
    min_gap_minutes: int | None = None
    max_tickers_per_run: int | None = None


@router.post("/config")
def set_config(body: ConfigIn):
    return ia.save_config({k: v for k, v in body.model_dump().items() if v is not None})


@router.post("/run")
async def run_now(agent: bool = True):
    if il._state["running"]:
        raise HTTPException(409, "巡邏進行中")
    r = await asyncio.get_event_loop().run_in_executor(None, lambda: il.cycle(call_agent=agent))
    return r


class AskIn(BaseModel):
    ticker: str
    question: str | None = None


@router.post("/ask")
async def ask(body: AskIn):
    """手動請經理人看一檔：建一個 manual 事件、立刻跑（不受每日次數與間隔限制）。"""
    if il._state["running"]:
        raise HTTPException(409, "巡邏進行中，稍後再問")
    triage.manual(body.ticker, body.question)
    return await asyncio.get_event_loop().run_in_executor(None, lambda: il.cycle(force_agent=True))
