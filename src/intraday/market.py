"""盤勢快照：持倉/觀察名單的即時報價，換算成經理人在意的數字。

「NVDA 跌 4%」本身不是資訊；「大盤 -0.3%、半導體 -0.8%，NVDA 獨跌 4%（2.6σ）」才是。
所以每檔都算：
- excess_spy：相對 SPY 的超額漲跌
- excess_sector：相對所屬板塊 ETF（半導體 → SMH，其餘依 GICS 板塊）
- z：超額漲跌 ÷ 這檔 60 日日報酬標準差 —— 波動大的股票跌 4% 很平常，台積電跌 4% 不平常
- 晨報（war_room journal）的 trigger_price / stop 有沒有在盤中被穿越
"""
from __future__ import annotations

import csv
import json
import math
import time
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA = PROJECT_ROOT / "data"

INDEXES = ["SPY", "QQQ", "IWM", "DIA", "^VIX", "TLT", "UUP", "GLD"]
SECTOR_ETF = {
    "Technology": "XLK", "Communication Services": "XLC", "Consumer Cyclical": "XLY",
    "Consumer Defensive": "XLP", "Healthcare": "XLV", "Financial Services": "XLF",
    "Industrials": "XLI", "Energy": "XLE", "Basic Materials": "XLB", "Real Estate": "XLRE",
    "Utilities": "XLU",
}
SECTOR_ETFS = sorted(set(SECTOR_ETF.values()) | {"SMH", "IGV"})
_SEMI_BUCKETS = ("半導體", "ai半導體", "記憶體")
_SOFTWARE_BUCKETS = ("SaaS", "軟體", "資安")

_vol_cache: dict[str, tuple[str, float | None]] = {}

_YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{t}?interval=5m&range=1d&includePrePost=true"


def et_session() -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    n = datetime.now(ZoneInfo("America/New_York"))
    if n.weekday() >= 5:
        return "closed"
    hm = n.hour * 60 + n.minute
    if 4 * 60 <= hm < 9 * 60 + 30:
        return "pre"
    if 9 * 60 + 30 <= hm < 16 * 60:
        return "regular"
    if 16 * 60 <= hm < 20 * 60:
        return "post"
    return "closed"


def ext_quotes(tickers: list[str]) -> dict[str, dict]:
    """盤前／盤後最新成交（Yahoo chart includePrePost 的最後一根 5 分 K）。

    chart 端點的 meta.regularMarketPrice 在盤前還是昨天收盤 —— 實測 04:20 ET NVDA meta 173.73、
    盤前實際 161.81（-6.9%）。不補這個，經理人會拿一個已經不存在的價格下「現價減碼」。
    """
    import requests
    from concurrent.futures import ThreadPoolExecutor

    def one(t):
        try:
            r = requests.get(_YAHOO_CHART.format(t=t), headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            d = r.json()["chart"]["result"][0]
            reg = d["meta"]["currentTradingPeriod"]["regular"]
            ts = d.get("timestamp") or []
            closes = ((d.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            ext = [(tt, c) for tt, c in zip(ts, closes) if c is not None and not (reg["start"] <= tt < reg["end"])]
            if not ext:
                return t, None
            tt, c = ext[-1]
            return t, {"price": round(c, 4), "ts": tt}
        except Exception:
            return t, None

    with ThreadPoolExecutor(max_workers=8) as pool:
        return {t: v for t, v in pool.map(one, tickers) if v}


def _is_us(t: str) -> bool:
    return bool(t) and t.replace(".", "").isalpha() and not t.endswith(".TW") and t != "CASH"


# ── 持倉 ─────────────────────────────────────────────────────────────────────

def load_positions() -> dict[str, dict]:
    """{ticker: {shares, cost, portfolios:{name: shares}}}，同代號跨帳戶合併。另回現金。"""
    pos: dict[str, dict] = {}
    try:
        with open(DATA / "portfolio.csv", newline="") as fh:
            for r in csv.DictReader(fh):
                t = (r.get("ticker") or "").strip().upper()
                if not t:
                    continue
                sh, cost = float(r.get("shares") or 0), float(r.get("avg_cost") or 0)
                pf = r.get("portfolio") or ""
                p = pos.setdefault(t, {"ticker": t, "shares": 0.0, "cost_basis": 0.0, "portfolios": {}})
                p["shares"] += sh
                p["cost_basis"] += sh * cost
                p["portfolios"][pf] = p["portfolios"].get(pf, 0) + sh
                if t == "CASH":
                    cb = p.setdefault("cash_by_pf", {})
                    cb[pf] = cb.get(pf, 0) + sh * cost
    except OSError:
        pass
    return pos


def load_watchlist() -> set[str]:
    try:
        wl = json.loads((DATA / "watchlists.json").read_text())
        return {t.upper() for v in wl.values() for t in v}
    except Exception:
        return set()


def load_morning_decisions(day: date | None = None) -> dict[str, dict]:
    """最近一份 war_room journal 的決策（今天的沒有就拿最近一份）。"""
    jdir = DATA / "agent" / "journal"
    files = sorted(jdir.glob("*.json")) if jdir.exists() else []
    if day:
        files = [f for f in files if f.stem <= day.isoformat()]
    if not files:
        return {}
    try:
        j = json.loads(files[-1].read_text())
    except Exception:
        return {}
    out = {}
    for d in j.get("decisions") or []:
        t = (d.get("ticker") or "").upper()
        if t:
            out[t] = {**d, "journal_date": files[-1].stem, "market_regime": j.get("market_regime")}
    return out


_pfw_cache: dict = {"ts": 0.0, "data": {}}


def portfolio_weights() -> dict[str, dict[str, float]]:
    """{ticker: {組合: 權重%}}，跟 war_room 同一個來源（get_csv_portfolio），數字才對得上。

    自己從 CSV 算會把 Mom 的台股帳戶算進分母（TSLA 28.7% → 15.6%），經理人盤中就會跟
    晨報的 25% 上限判斷互相矛盾。10 分鐘快取（一次 ~2 秒）。
    """
    if time.time() - _pfw_cache["ts"] < 600 and _pfw_cache["data"]:
        return _pfw_cache["data"]
    out: dict[str, dict[str, float]] = {}
    try:
        from backend.app.database import SessionLocal
        from backend.app.routers.portfolio import get_csv_portfolio
        db = SessionLocal()
        try:
            payload = get_csv_portfolio(name=None, db=db)
        finally:
            db.close()
        for name in payload.get("portfolio_names", []):
            pdata = payload["portfolios"].get(name, {})
            tv = float((pdata.get("summary") or {}).get("total_value") or 0)
            if not tv:
                continue
            for h in pdata.get("holdings", []):
                t = (h.get("ticker") or "").upper()
                if t and t != "CASH":
                    w = out.setdefault(t, {})
                    w[name] = round(w.get(name, 0) + float(h.get("market_value") or 0) / tv * 100, 2)
        _pfw_cache.update({"ts": time.time(), "data": out})
    except Exception:
        return _pfw_cache["data"]
    return out


def sector_etf_for(ticker: str) -> str:
    try:
        from src.config import STOCK_LIST
        for b in _SEMI_BUCKETS:
            if ticker in STOCK_LIST.get(b, []):
                return "SMH"
        for b in _SOFTWARE_BUCKETS:
            if ticker in STOCK_LIST.get(b, []):
                return "IGV"
    except Exception:
        pass
    try:
        sectors = json.loads((DATA / "ticker_sectors.json").read_text())
        return SECTOR_ETF.get((sectors.get(ticker) or {}).get("sector") or "", "SPY")
    except Exception:
        return "SPY"


def daily_vol(ticker: str) -> float | None:
    """60 日日報酬標準差（%）。一天算一次。"""
    today = date.today().isoformat()
    hit = _vol_cache.get(ticker)
    if hit and hit[0] == today:
        return hit[1]
    vol = None
    try:
        from backend.app.routers.chart import _fetch_yahoo_chart_df
        df = _fetch_yahoo_chart_df(ticker, "6mo", "1d")
        closes = df["Close"].dropna().astype(float).tail(61).tolist()
        rets = [(b / a - 1) * 100 for a, b in zip(closes, closes[1:]) if a]
        if len(rets) >= 20:
            m = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
    except Exception:
        vol = None
    _vol_cache[ticker] = (today, vol)
    return vol


# ── 快照 ─────────────────────────────────────────────────────────────────────

def snapshot() -> dict:
    """一次抓齊：指數、板塊 ETF、持倉、觀察名單、晨報有決策的代號。"""
    from src.quotes import get_quotes

    positions = load_positions()
    cash_pos = positions.pop("CASH", {})
    cash = cash_pos.get("cost_basis", 0.0)
    cash_by_pf = cash_pos.get("cash_by_pf", {})
    morning = load_morning_decisions()
    held = {t for t in positions if _is_us(t)}
    watch = (load_watchlist() | {t for t, d in morning.items() if d.get("action") == "open"}) - held
    watch = {t for t in watch if _is_us(t)}
    universe = sorted(held | watch)

    quotes = get_quotes(INDEXES + SECTOR_ETFS + universe, use_cache=False)
    spy = (quotes.get("SPY") or {}).get("change_percent")
    session = et_session()
    ext = ext_quotes(["SPY", "QQQ"] + universe) if session in ("pre", "post") else {}

    def ext_chg(t):
        e, q = ext.get(t), quotes.get(t) or {}
        if e and q.get("price"):
            return round((e["price"] / q["price"] - 1) * 100, 2)
        return None

    spy_ext = ext_chg("SPY")

    # 持倉市值（台股與現金只用來算分母）。權重以「各組合」為準 —— 25% 上限是逐組合的規則，
    # 用三個組合合併的總值算，Mom 裡 28.7% 的 TSLA 會變成看起來無害的 5.4%。
    tw_quotes = get_quotes([t for t in positions if t.endswith(".TW")])
    pf_value: dict[str, float] = dict(cash_by_pf)
    total_value = cash
    for t, p in positions.items():
        q = quotes.get(t) or tw_quotes.get(t) or {}
        price = q.get("price")
        p["market_value"] = p["shares"] * price if price else p["cost_basis"]
        total_value += p["market_value"]
        for pf, sh in p["portfolios"].items():
            pf_value[pf] = pf_value.get(pf, 0) + (sh * price if price else p["cost_basis"] * sh / (p["shares"] or 1))

    if universe and sum(1 for t in universe if quotes.get(t)) < len(universe) * 0.3:
        # Yahoo 偶爾整批 429（yfinance 後備也一起被擋），快照會是空的 —— 讓這輪明確失敗，
        # 不要拿空資料去跑偵測（「沒事件」跟「看不到」是兩回事）
        raise RuntimeError(f"報價只拿到 {sum(1 for t in universe if quotes.get(t))}/{len(universe)} 檔，疑似 Yahoo 限流")
    pf_weights = portfolio_weights()
    stocks: dict[str, dict] = {}
    for t in universe:
        q = quotes.get(t)
        if not q:
            continue
        chg = q.get("change_percent")
        etf = sector_etf_for(t)
        sec_chg = (quotes.get(etf) or {}).get("change_percent")
        vol = daily_vol(t)
        ex_spy = chg - spy if chg is not None and spy is not None else None
        ex_sec = chg - sec_chg if chg is not None and sec_chg is not None else None
        z = round(ex_spy / vol, 2) if ex_spy is not None and vol else None
        e_chg = ext_chg(t)
        e_ex = e_chg - spy_ext if e_chg is not None and spy_ext is not None else None
        live = (ext.get(t) or {}).get("price") or q.get("price")
        row = {"ticker": t, "price": q.get("price"), "change_pct": chg, "session": session,
               "live_price": live,
               "ext_price": (ext.get(t) or {}).get("price"), "ext_change_pct": e_chg,
               "ext_excess_spy": round(e_ex, 2) if e_ex is not None else None,
               "ext_z": round(e_ex / vol, 2) if e_ex is not None and vol else None,
               "previous_close": q.get("previous_close"), "market_state": q.get("market_state"),
               "as_of": q.get("as_of"), "sector_etf": etf, "sector_change_pct": sec_chg,
               "excess_spy": round(ex_spy, 2) if ex_spy is not None else None,
               "excess_sector": round(ex_sec, 2) if ex_sec is not None else None,
               "daily_vol": round(vol, 2) if vol else None, "z": z,
               "held": t in held}
        if t in positions:
            p = positions[t]
            row.update({
                "shares": p["shares"], "avg_cost": p["cost_basis"] / p["shares"] if p["shares"] else None,
                "weight_pct": round(p["market_value"] / total_value * 100, 2) if total_value else None,
                "unrealized_pct": round((p["market_value"] / p["cost_basis"] - 1) * 100, 2) if p["cost_basis"] else None,
                "portfolios": p["portfolios"],
                "portfolio_weights": pf_weights.get(t, {}),
            })
        m = morning.get(t)
        if m:
            row["morning"] = {k: m.get(k) for k in ("action", "trigger", "trigger_price", "direction",
                                                     "stop", "risk_level", "confidence", "thesis", "journal_date")}
            # 晨報看的是「最近一次正規盤收盤」：盤前那就是 meta 的 regularMarketPrice（還沒開盤），
            # 盤中／盤後則是前一日收盤
            ref = row["price"] if session == "pre" else row["previous_close"]
            row["crossings"] = _crossings(live, ref, m)
        stocks[t] = row

    return {
        "ts": time.time(),
        "indexes": {s: quotes.get(s) for s in INDEXES if quotes.get(s)},
        "sectors": {s: (quotes.get(s) or {}).get("change_percent") for s in SECTOR_ETFS},
        "stocks": stocks,
        "total_value": round(total_value, 2),
        "market_state": (quotes.get("SPY") or {}).get("market_state"),
        "session": session,
        "ext_indexes": {t: {**ext[t], "change_pct": ext_chg(t)} for t in ("SPY", "QQQ") if t in ext},
    }


def _crossings(price: float | None, ref: float | None, m: dict) -> list[dict]:
    """晨報設的價格條件在盤中「新被」穿越了沒。

    晨報是看前一日收盤（ref）寫的。收盤時就已經在條件另一邊的（FSLY 收 $17、停損設 $26，
    晨報本身就是 stop_loss），不是盤中新事件 —— 不然每天一開盤就把早上已知的事再叫一次。
    """
    out = []
    if not price:
        return out
    tp, dirn = m.get("trigger_price"), m.get("direction")
    if tp and dirn in ("above", "below"):
        hit = price >= tp if dirn == "above" else price <= tp
        was = ref is not None and (ref >= tp if dirn == "above" else ref <= tp)
        if hit and not was:
            out.append({"kind": "trigger", "level": tp, "direction": dirn, "action": m.get("action"),
                        "text": f"晨報觸發價 ${tp:g}（{'漲破' if dirn == 'above' else '跌破'}）已穿越，原建議：{m.get('action')}"})
    stop = m.get("stop")
    if stop and price <= stop and not (ref is not None and ref <= stop):
        out.append({"kind": "stop", "level": stop,
                    "text": f"跌破晨報停損 ${stop:g}"})
    return out
