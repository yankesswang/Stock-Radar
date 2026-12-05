"""作者建議帳本 + 紀律回測 API（邏輯在 src/author_recs.py）。

GET  /api/author-recs/report               最新報告（盤後管線「🧭 作者訊號」階段產出）
GET  /api/author-recs/recs?source=&ticker=&action=&month=&limit=   建議清單＋結果
GET  /api/author-recs/portfolio?...        調參數重算帳戶模擬（只讀股價快取，不打 yfinance）
GET  /api/author-recs/status               抽取狀態（篇數、最後抽取時間）
POST /api/author-recs/refresh?extract=     背景重算（extract=true 會叫 claude 抽新筆記）
"""
from __future__ import annotations

import asyncio
import json
import sys
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Query

from ..config import settings

if str(settings.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(settings.PROJECT_ROOT))
from src import author_recs as ar  # noqa: E402

router = APIRouter()
_running = {"status": "idle", "last": None}


@router.get("/report")
def get_report(include_recs: bool = False):
    rep = ar.load_report()
    if not rep:
        raise HTTPException(404, "還沒有報告：跑一次 uv run python scripts/author_recs.py --report-only")
    if not include_recs:
        rep = {**rep, "recs": None, "recs_count": len(rep.get("recs") or [])}
    return rep


@router.get("/recs")
def get_recs(source: str = "", ticker: str = "", action: str = "", month: str = "",
             horizon: str = "", limit: int = Query(300, le=3000)):
    rep = ar.load_report() or {}
    rows = rep.get("recs") or []
    if source:
        rows = [r for r in rows if r["source"] == source]
    if ticker:
        rows = [r for r in rows if r["ticker"] == ticker.upper()]
    if action:
        acts = set(action.split(","))
        rows = [r for r in rows if r["action"] in acts]
    if horizon:
        hz = set(horizon.split(","))
        rows = [r for r in rows if (r.get("horizon") or "none") in hz]
    if month:
        rows = [r for r in rows if r["date"].startswith(month)]
    return {"total": len(rows), "recs": rows[:limit], "as_of": rep.get("as_of")}


@lru_cache(maxsize=64)
def _portfolio_cached(key: str, report_stamp: str) -> dict:
    return ar.custom_portfolio(json.loads(key))


@router.get("/portfolio")
def get_portfolio(horizons: str = "short,swing", stop_pct: float = Query(8.0, ge=1, le=50),
                  stop_mode: str = "intraday", use_stop: bool = True, use_target: bool = True,
                  alloc: float = Query(0.05, gt=0, le=1), slots: int = Query(20, ge=1, le=100),
                  max_hold: int = Query(20, ge=1, le=250), source: str = ""):
    if stop_mode not in ("intraday", "close"):
        raise HTTPException(400, "stop_mode 只能是 intraday 或 close")
    params = {"horizons": [h for h in horizons.split(",") if h in ("short", "swing", "long")] or ["short", "swing"],
              "stop_pct": stop_pct, "stop_mode": stop_mode, "use_stop": use_stop,
              "use_target": use_target, "alloc": alloc, "slots": slots, "max_hold": max_hold,
              "sources": [source] if source else list(ar.SOURCES), "runs": 15}
    stamp = (ar.load_report() or {}).get("generated_at", "")
    return _portfolio_cached(json.dumps(params, sort_keys=True), stamp)


@router.get("/status")
def get_status():
    notes = list(ar.NOTES_DIR.glob("*.json")) if ar.NOTES_DIR.exists() else []
    rep = ar.load_report() or {}
    return {"notes": len(notes), "report_generated_at": rep.get("generated_at"),
            "as_of": rep.get("as_of"), "job": _running}


def _refresh_sync(extract: bool) -> dict:
    out = {}
    if extract:
        try:
            out["extract"] = ar.extract_new(limit=40)
        except Exception as e:  # noqa: BLE001
            out["extract_error"] = str(e)
    rep = ar.build_report(refresh_prices=True)
    out["ok"] = "error" not in rep
    _portfolio_cached.cache_clear()
    return out


@router.post("/refresh")
async def refresh(extract: bool = False):
    if _running["status"] == "running":
        return {"status": "running"}
    _running["status"] = "running"

    async def job():
        try:
            _running["last"] = await asyncio.to_thread(_refresh_sync, extract)
        finally:
            _running["status"] = "idle"

    asyncio.create_task(job())
    return {"status": "started", "extract": extract}
