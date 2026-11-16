"""選擇權大單追蹤 API（邏輯在 src/options_flow.py）。

GET  /api/options-flow/latest            最新一份全 universe 快照（每檔彙總 + 前幾筆大單）
GET  /api/options-flow/ticker/{T}        單檔即時分析（CBOE 延遲 15 分，10 分鐘快取）+ 歷史
GET  /api/options-flow/status            排程狀態
POST /api/options-flow/scan?force=       立刻掃一輪（背景）

排程：backend scheduler_loop 每分鐘呼叫 `scheduled_tick()`，台北 05:15 之後、當天還沒
跑過就掃一次（美股收盤＝台北 04:00／冬令 05:00，CBOE 延遲 15 分）。同一個交易日的
快照不覆寫，所以週日、週一（台北）跑到也只是空轉一次。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException

from ..config import settings

if str(settings.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(settings.PROJECT_ROOT))
from src import options_flow as of  # noqa: E402

router = APIRouter()

SCAN_HOUR, SCAN_MINUTE = 5, 15
STATE_FILE = of.FLOW_DIR / "state.json"
LIVE_TTL = 10 * 60

_live_cache: dict[str, tuple[float, dict]] = {}
_state: dict = {"status": "idle", "last_run": None, "last_run_date": None, "last_result": None}


def _load_state() -> None:
    try:
        _state.update(json.loads(STATE_FILE.read_text()))
        _state["status"] = "idle"
    except Exception:
        pass


def _save_state() -> None:
    try:
        of.FLOW_DIR.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({k: v for k, v in _state.items() if k != "status"},
                                         ensure_ascii=False))
    except Exception:
        pass


_load_state()


async def _do_scan(force: bool = False, scheduled: bool = False) -> None:
    if _state["status"] == "running":
        return
    _state["status"] = "running"
    try:
        res = await asyncio.get_event_loop().run_in_executor(None, lambda: of.run_scan(force=force))
        res = {**res, "missing": len(res.get("missing") or [])}
        _state["last_result"] = res
    except Exception as exc:
        _state["last_result"] = {"error": str(exc)}
    finally:
        now = datetime.now()
        _state["status"] = "idle"
        _state["last_run"] = now.isoformat(timespec="seconds")
        if scheduled:
            _state["last_run_date"] = now.date().isoformat()
        _save_state()


def scheduled_tick(now: datetime) -> None:
    """scheduler_loop 每分鐘叫一次。"""
    if _state["status"] == "running":
        return
    if _state.get("last_run_date") == now.date().isoformat():
        return
    if (now.hour, now.minute) < (SCAN_HOUR, SCAN_MINUTE):
        return
    asyncio.create_task(_do_scan(scheduled=True))


def _slim(r: dict, n_flags: int = 3) -> dict:
    out = {k: v for k, v in r.items() if k not in ("flags", "confirmations")}
    out["flags"] = (r.get("flags") or [])[:n_flags]
    out["n_flags"] = len(r.get("flags") or [])
    conf = r.get("confirmations") or []
    out["confirm_counts"] = {v: sum(1 for c in conf if c["verdict"] == v)
                             for v in ("opened", "closed", "unclear")}
    return out


@router.get("/latest")
def latest(source: str | None = None, only_flagged: bool = True, flags: int = 3):
    snap = of.load_snapshot()
    if not snap:
        return {"trade_date": None, "tickers": [], "scan": _state}
    rows = list(snap["tickers"].values())
    if source:
        wanted = set(source.split(","))
        rows = [r for r in rows if r.get("source") in wanted]
    if only_flagged:
        rows = [r for r in rows if r.get("flags")]
    rows.sort(key=lambda r: -(r.get("flagged_premium") or 0))
    # 全 universe 最大的幾筆，跨股票排
    whales = sorted(
        ({**c, "ticker": r["ticker"], "source": r.get("source")}
         for r in snap["tickers"].values() for c in (r.get("flags") or [])),
        key=lambda c: -c["premium"])[:25]
    return {
        "trade_date": snap["trade_date"],
        "generated_at": snap.get("generated_at"),
        "universe_size": snap.get("universe_size"),
        "covered": len(snap["tickers"]),
        "missing": snap.get("missing", []),
        "thresholds": snap.get("thresholds"),
        "tickers": [_slim(r, flags) for r in rows],
        "whales": whales,
        "scan": {k: _state.get(k) for k in ("status", "last_run", "last_result")},
    }


@router.get("/status")
def status():
    snap = of.load_snapshot()
    return {**_state, "latest_trade_date": snap["trade_date"] if snap else None,
            "next_scan": f"{SCAN_HOUR:02d}:{SCAN_MINUTE:02d}"}


@router.get("/ticker/{ticker}")
def ticker_flow(ticker: str, live: bool = True):
    t = ticker.upper()
    if live:
        hit = _live_cache.get(t)
        if hit and time.time() - hit[0] < LIVE_TTL:
            return hit[1]
        r = of.analyze_ticker(t)
        if r:
            r["mode"] = "live"
            _live_cache[t] = (time.time(), r)
            return r
    snap = of.load_snapshot()
    r = (snap or {}).get("tickers", {}).get(t)
    if not r:
        raise HTTPException(404, f"{t} 沒有選擇權資料（CBOE 不收或無掛牌選擇權）")
    r = {**r, "mode": "snapshot", "history": of.ticker_history(t)["series"]}
    return r


@router.post("/scan")
async def trigger_scan(force: bool = False):
    if _state["status"] == "running":
        raise HTTPException(409, "掃描進行中")
    asyncio.create_task(_do_scan(force=force))
    return {"ok": True, "message": "選擇權大單掃描已在背景開始（約 3–5 分鐘）"}
