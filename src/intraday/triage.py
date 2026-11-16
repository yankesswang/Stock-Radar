"""把新聞與盤勢變成「值得叫經理人起床」的事件。純規則、零成本。

原則：經理人的注意力是貴的（每次叫醒 = 一次 claude）。所以
- 同一檔、同一種事件，一天只叫一次，除非「升級」（σ 再擴大 1 個、大盤再跌 0.75%）。
- 漲跌看 σ 不看 %：60 日波動 4% 的股票跌 4% 是日常，波動 1.5% 的跌 4% 才是事件。
- 晨報設的觸發價／停損被穿越 → 必叫（那是早上自己訂的條件，盤中到了就要重新判斷）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import store

ET = ZoneInfo("America/New_York")

# 門檻
HELD_Z, HELD_MIN_PCT, HELD_ABS_PCT = 2.0, 3.0, 6.0
WATCH_Z, WATCH_MIN_PCT = 2.5, 5.0
MOVE_ESCALATE_Z = 1.0
MARKET_SPY_PCT, MARKET_ESCALATE_PCT, VIX_JUMP_PCT = 1.5, 0.75, 12.0
CLUSTER_N, CLUSTER_WINDOW_MIN, CLUSTER_COOLDOWN_H = 4, 90, 3
NEWS_EVENT_MAX_AGE_H = 4
FOLLOWUP_WINDOW_H = 12      # 這段時間內同一檔已經出現過的重大類別，再來就算後續報導
# 新聞要配上「股價真的有反應」才叫經理人（2026-11-14，使用者：不需要這麼劇烈的觀察，看大幅波動判斷）。
# 沒反應的重大新聞照樣存成事件（urgency=low），之後同檔真的大動時會當背景一起送進資料包。
NEWS_HELD_Z, NEWS_HELD_PCT = 1.5, 3.0
NEWS_WATCH_Z, NEWS_WATCH_PCT = 2.0, 4.0


def _high_tags() -> set[str]:
    from .news import _RULES
    return {tag for tag, _, sev, _ in _RULES if sev == "high"} | {"sec_8k"}


HIGH_TAGS = _high_tags()


def _seen_high_tags(ticker: str, exclude: set[str]) -> set[str]:
    since = (datetime.now(timezone.utc) - timedelta(hours=FOLLOWUP_WINDOW_H)).isoformat(timespec="seconds")
    seen: set[str] = set()
    for r in store.rows("SELECT id, tags FROM news WHERE ticker=? AND severity='high' AND fetched_at>=?",
                        (ticker, since)):
        if r["id"] not in exclude:
            seen |= {x for x in (r["tags"] or []) if x in HIGH_TAGS}
    return seen    # 比這更舊的新聞只當資料包的背景，不叫人（第一次啟動會一口氣收進一兩天的存貨）


def _recent(n: dict, hours: float) -> bool:
    pub = n.get("published_at")
    if not pub:
        return True
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(pub)).total_seconds() <= hours * 3600
    except ValueError:
        return True


def _et_day_start_utc() -> str:
    now_et = datetime.now(ET)
    start = now_et.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).isoformat(timespec="seconds")


def _last_event(ticker: str, kind: str, since: str) -> dict | None:
    r = store.rows("SELECT * FROM events WHERE ticker=? AND kind=? AND created_at>=? "
                   "ORDER BY id DESC LIMIT 1", (ticker, kind, since))
    return r[0] if r else None


def _add(ticker: str, kind: str, urgency: str, level: float | None, summary: str, payload: dict) -> dict:
    with store.conn() as c:
        cur = c.execute(
            "INSERT INTO events (created_at,ticker,kind,urgency,level,summary,payload) VALUES (?,?,?,?,?,?,?)",
            (store.now_iso(), ticker, kind, urgency, level, summary, json.dumps(payload, ensure_ascii=False)))
        eid = cur.lastrowid
    return {"id": eid, "ticker": ticker, "kind": kind, "urgency": urgency, "level": level,
            "summary": summary, "payload": payload}


def _fmt(v, suffix="%", sign=True):
    if v is None:
        return "—"
    return f"{v:+.2f}{suffix}" if sign else f"{v:.2f}{suffix}"


def _move(s: dict, session: str | None) -> tuple[float | None, float | None, str]:
    """(漲跌%, σ, 標籤)。正規盤看當日；盤前／盤後看延長盤相對最近收盤的跳空。"""
    if session == "regular" and s.get("market_state") == "REGULAR":
        return s.get("change_pct"), s.get("z"), "當日"
    if session in ("pre", "post"):
        return s.get("ext_change_pct"), s.get("ext_z"), "盤前" if session == "pre" else "盤後"
    return None, None, ""


def price_reacted(s: dict, session: str | None) -> bool:
    """股價對新聞有沒有明顯反應 —— 有才值得叫經理人。"""
    chg, z, _ = _move(s, session)
    if chg is None:
        return False
    if s.get("held"):
        return (z is not None and abs(z) >= NEWS_HELD_Z) or abs(chg) >= NEWS_HELD_PCT
    return (z is not None and abs(z) >= NEWS_WATCH_Z) and abs(chg) >= NEWS_WATCH_PCT


def detect(snap: dict, fresh_news: list[dict]) -> list[dict]:
    day0 = _et_day_start_utc()
    events: list[dict] = []
    stocks = snap.get("stocks", {})

    # ── 大盤 ────────────────────────────────────────────────────────────────
    spy = (snap["indexes"].get("SPY") or {}).get("change_percent")
    vix = (snap["indexes"].get("^VIX") or {}).get("change_percent")
    if snap.get("market_state") == "REGULAR" and spy is not None:
        level = abs(spy)
        if level >= MARKET_SPY_PCT or (vix or 0) >= VIX_JUMP_PCT:
            last = _last_event("MARKET", "market", day0)
            if not last or level >= (last["level"] or 0) + MARKET_ESCALATE_PCT:
                qqq = (snap["indexes"].get("QQQ") or {}).get("change_percent")
                events.append(_add("MARKET", "market", "high" if level >= 2.5 else "medium", level,
                                   f"大盤 SPY {_fmt(spy)}、QQQ {_fmt(qqq)}、VIX {_fmt(vix)}",
                                   {"spy": spy, "qqq": qqq, "vix": vix}))

    # ── 個股異常漲跌 + 晨報條件穿越 ─────────────────────────────────────────
    # 正規盤看當日漲跌；盤前／盤後看延長盤相對最近收盤的跳空（隔夜新聞就是在這時候被定價的）。
    # 盤前盤後**不能**用 change_percent：那還是前一個正規盤的漲跌（實測 04:00 ET 一口氣叫了 9 檔）。
    session = snap.get("session")
    for t, s in stocks.items():
        if session == "regular" and s.get("market_state") == "REGULAR":
            chg, z, ex, label = s.get("change_pct"), s.get("z"), s.get("excess_spy"), "當日"
        elif session in ("pre", "post"):
            chg, z, ex = s.get("ext_change_pct"), s.get("ext_z"), s.get("ext_excess_spy")
            label = "盤前" if session == "pre" else "盤後"
        else:
            chg = None
        if chg is not None:
            if s["held"]:
                hit = (z is not None and abs(z) >= HELD_Z and abs(ex or 0) >= HELD_MIN_PCT) or abs(chg) >= HELD_ABS_PCT
            else:
                hit = z is not None and abs(z) >= WATCH_Z and abs(chg) >= WATCH_MIN_PCT
            if hit:
                level = abs(z) if z is not None else abs(chg) / 2
                last = _last_event(t, "move", day0)
                if not last or level >= (last["level"] or 0) + MOVE_ESCALATE_Z:
                    extra = (f"、相對 {s.get('sector_etf')} {_fmt(s.get('excess_sector'))}"
                             if label == "當日" else "")
                    events.append(_add(
                        t, "move", "high" if s["held"] and level >= 3 else "medium", level,
                        f"{t} {label} {_fmt(chg)}（${s.get('live_price')}，相對 SPY {_fmt(ex)}{extra}，"
                        f"{_fmt(z, 'σ', sign=True)}）",
                        {"change_pct": chg, "z": z, "price": s.get("live_price"), "session": session}))
        for x in s.get("crossings") or []:
            if not _last_event(t, x["kind"], day0):
                events.append(_add(t, x["kind"], "high", x["level"], f"{t} {x['text']}（現價 ${s.get('live_price')}）",
                                   {**x, "price": s.get("live_price")}))

    # ── 新聞 ────────────────────────────────────────────────────────────────
    by_t: dict[str, list[dict]] = {}
    for n in fresh_news:
        if n["severity"] == "high" and n["ticker"] in stocks and _recent(n, NEWS_EVENT_MAX_AGE_H):
            by_t.setdefault(n["ticker"], []).append(n)
    for t, items in by_t.items():
        titles = "；".join(i["title"][:90] for i in items[:3])
        new_tags = {tag for i in items for tag in (i.get("tags") or []) if tag in HIGH_TAGS}
        seen = _seen_high_tags(t, exclude={i["id"] for i in items})
        if seen and new_tags and new_tags <= seen:
            # 同一個故事的後續報導（2026-11-12 實測：「board weighs ousting Huang」之後 95 分鐘，
            # 「NVDA Turmoil Weighs On Nasdaq」「Affair Scandal」又被判重大，經理人再講一次「延續減碼」
            # 再推一次）。沒有新的事件類別就只當背景，不單獨叫人。
            events.append(_add(t, "followup", "low", len(items), f"{t} 後續報導：{titles}",
                               {"news_ids": [i["id"] for i in items], "tags": sorted(new_tags)}))
            continue
        moved = price_reacted(stocks.get(t) or {}, session)
        chg, _, lbl = _move(stocks.get(t) or {}, session)
        react = f"（{lbl} {_fmt(chg)}）" if chg is not None else ""
        events.append(_add(t, "news", "high" if moved else "low", len(items),
                           f"{t} 重大新聞{react}：{titles}" + ("" if moved else "｜股價未明顯反應"),
                           {"news_ids": [i["id"] for i in items], "tags": sorted(new_tags), "moved": moved}))

    # 先前「股價未反應」的重大新聞：之後股價才動起來（消息慢慢被定價）→ 現在叫人
    for r in store.rows("SELECT DISTINCT ticker FROM events WHERE kind='news' AND urgency='low' "
                        "AND decision_id IS NULL AND created_at>=?", (day0,)):
        t = r["ticker"]
        if t in by_t or t not in stocks or _last_event(t, "news_react", day0):
            continue
        if price_reacted(stocks[t], session):
            chg, z, lbl = _move(stocks[t], session)
            events.append(_add(t, "news_react", "medium", abs(z) if z is not None else None,
                               f"{t} 稍早的重大新聞開始反映在股價：{lbl} {_fmt(chg)}（{_fmt(z, 'σ')}）",
                               {"change_pct": chg, "z": z}))

    # 新聞密集：同一檔短時間被大量報導（單篇不夠 high，但事情正在發酵）
    since = (datetime.now(timezone.utc) - timedelta(minutes=CLUSTER_WINDOW_MIN)).isoformat(timespec="seconds")
    # 用發布時間算密度，不是抓到的時間（否則首次啟動的存貨會被當成「90 分鐘內 N 則」）
    for r in store.rows("SELECT ticker, COUNT(*) n FROM news WHERE COALESCE(published_at, fetched_at)>=? "
                        "AND severity!='low' GROUP BY ticker HAVING n>=?", (since, CLUSTER_N)):
        t = r["ticker"]
        if t not in stocks or t in by_t:
            continue
        cd = (datetime.now(timezone.utc) - timedelta(hours=CLUSTER_COOLDOWN_H)).isoformat(timespec="seconds")
        if not _last_event(t, "cluster", cd):
            moved = price_reacted(stocks.get(t) or {}, session)
            events.append(_add(t, "cluster", "medium" if moved else "low", r["n"],
                               f"{t} {CLUSTER_WINDOW_MIN} 分鐘內 {r['n']} 則新聞，事件正在發酵", {}))
    return events


DECIDED_COOLDOWN_MIN = 60


def wake_set(todo: list[dict]) -> list[dict]:
    """要送給經理人的事件：非 low 的才叫醒；同檔的 low 事件（沒反應的新聞）當背景一起帶。
    沒有任何非 low 事件就回空 —— 不叫人。"""
    wake = {e["ticker"] for e in todo if e["urgency"] != "low"}
    return [e for e in todo if e["ticker"] in wake] if wake else []


def pending(limit_hours: int = 6) -> list[dict]:
    """還沒被經理人處理的事件（新到舊）。

    同一檔 60 分鐘內剛下過決策的話，非緊急事件（新聞密集、小幅升級）直接併入那筆決策，
    不再叫一次 —— 實測 NVDA 剛判完「減碼」，下一輪又因為「90 分鐘 4 則新聞」被叫起來重講一次。
    """
    since = (datetime.now(timezone.utc) - timedelta(hours=limit_hours)).isoformat(timespec="seconds")
    evs = store.rows("SELECT * FROM events WHERE decision_id IS NULL AND created_at>=? ORDER BY id DESC", (since,))
    cd = (datetime.now(timezone.utc) - timedelta(minutes=DECIDED_COOLDOWN_MIN)).isoformat(timespec="seconds")
    recent = {r["ticker"]: r["id"] for r in store.rows(
        "SELECT ticker, MAX(id) id FROM decisions WHERE created_at>=? GROUP BY ticker", (cd,))}
    keep, absorbed = [], []
    cd_follow = (datetime.now(timezone.utc) - timedelta(hours=FOLLOWUP_WINDOW_H)).isoformat(timespec="seconds")
    followed = {r["ticker"]: r["id"] for r in store.rows(
        "SELECT ticker, MAX(id) id FROM decisions WHERE created_at>=? GROUP BY ticker", (cd_follow,))}
    for e in evs:
        if e["kind"] == "followup" and e["ticker"] in followed:
            absorbed.append((followed[e["ticker"]], e["id"]))     # 後續報導：併進已有的決策
        elif e["urgency"] != "high" and e["ticker"] in recent:
            absorbed.append((recent[e["ticker"]], e["id"]))
        else:
            keep.append(e)
    if absorbed:
        with store.conn() as c:
            c.executemany("UPDATE events SET decision_id=? WHERE id=?", absorbed)
    return keep


def manual(ticker: str, question: str | None = None) -> dict:
    return _add(ticker.upper(), "manual", "high", None,
                f"{ticker.upper()} 使用者請經理人看一下" + (f"：{question}" if question else ""),
                {"question": question})
