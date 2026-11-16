"""一輪盤中巡邏的編排 + 什麼時候該巡。

時段（美東，週一～五）：
- 04:00–09:30 盤前：每 30 分鐘（新聞為主，盤前財報、評等多半在這時候出）
- 09:30–16:00 盤中：每 10 分鐘
- 16:00–20:00 盤後：每 30 分鐘（盤後財報）
（2026-11-14 從 10／3／10 分放寬：使用者不需要這麼密的觀察，只在大幅波動時叫經理人）
- 其餘：不巡（週末新聞留給晨報）
假日：盤中時段若 SPY 報價 market_state 仍是 CLOSED，當作休市，只看新聞不看漲跌。
"""
from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import agent, market, news, triage

ET = ZoneInfo("America/New_York")

_state: dict = {"last_cycle": None, "last_result": None, "running": False, "last_snapshot": None}
_SNAP_FILE = None


def _snap_path():
    from . import store
    return store.DIR / "last_cycle.json"


def last_snapshot() -> dict | None:
    """記憶體裡沒有（backend --reload 重啟、或是別的行程跑的那一輪）就讀磁碟上的最後一份。"""
    if _state.get("last_snapshot"):
        return _state["last_snapshot"]
    try:
        import json
        d = json.loads(_snap_path().read_text())
        _state["last_snapshot"] = d.get("snapshot")
        _state["last_cycle"] = _state["last_cycle"] or d.get("ts")
        _state["last_result"] = _state["last_result"] or d.get("result")
        return _state["last_snapshot"]
    except Exception:
        return None


def _persist(snap: dict, result: dict) -> None:
    import json
    try:
        _snap_path().write_text(json.dumps({"ts": time.time(), "snapshot": snap, "result": result},
                                           ensure_ascii=False, default=str))
    except OSError:
        pass


def session(now: datetime | None = None) -> tuple[str, int]:
    """回 (時段名, 巡邏間隔秒)；不巡回 ("closed", 0)。"""
    n = (now or datetime.now(ET)).astimezone(ET)
    if n.weekday() >= 5:
        return "closed", 0
    hm = n.hour * 60 + n.minute
    if 4 * 60 <= hm < 9 * 60 + 30:
        return "pre", 1800
    if 9 * 60 + 30 <= hm < 16 * 60:
        return "regular", 600
    if 16 * 60 <= hm < 20 * 60:
        return "post", 1800
    return "closed", 0


def due(now: float | None = None) -> bool:
    name, interval = session()
    if not interval:
        return False
    last = _state.get("last_cycle")
    return last is None or (now or time.time()) - last >= interval


def cycle(force_agent: bool = False, call_agent: bool = True) -> dict:
    """抓盤 → 抓新聞 → 偵測事件 → （預算內）叫經理人。"""
    if _state["running"]:
        return {"skipped": "running"}
    _state["running"] = True
    t0 = time.time()
    try:
        cfg = agent.load_config()
        snap = market.snapshot()
        _state["last_snapshot"] = snap
        names = {t: None for t in snap["stocks"]}
        try:
            from backend.app.database import SessionLocal
            from backend.app.models import Stock
            db = SessionLocal()
            try:
                for s in db.query(Stock).filter(Stock.ticker.in_(list(names))).all():
                    names[s.ticker.upper()] = getattr(s, "company_name", None) or getattr(s, "name", None)
            finally:
                db.close()
        except Exception:
            pass
        quotes = {t: {"price": s["price"], "change_percent": s["change_pct"]} for t, s in snap["stocks"].items()}
        fresh = news.poll(names, quotes)
        events = triage.detect(snap, fresh)
        result: dict = {"session": session()[0], "stocks": len(snap["stocks"]), "fresh_news": len(fresh),
                        "high_news": sum(1 for n in fresh if n["severity"] == "high"),
                        "events": [e["summary"] for e in events]}

        todo = triage.wake_set(triage.pending())   # 只有沒反應的新聞（low）就不叫人
        if call_agent and todo and cfg["enabled"] and cfg["agent_enabled"]:
            ok, why = (True, "") if force_agent else agent.budget_ok(todo, cfg)
            if ok:
                r = agent.run(todo, snap, cfg)
                result["agent"] = {k: r.get(k) for k in ("status", "run_id", "market_view", "seconds", "cost_usd")}
                result["decisions"] = [f"{d['ticker']} {d.get('action')}：{d.get('headline')}"
                                       for d in r.get("decisions", [])]
            else:
                result["agent"] = {"status": "deferred", "reason": why}
        elif todo and not cfg["agent_enabled"] and cfg.get("push"):
            agent._push_fallback(todo, "經理人已關閉，只推規則偵測")
            agent._mark(todo, 0)
        result["seconds"] = round(time.time() - t0, 1)
        _state["last_result"] = result
        _persist(snap, result)
        return result
    finally:
        _state["last_cycle"] = time.time()
        _state["running"] = False
