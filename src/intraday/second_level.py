"""第二層思考的證據包：給經理人「市場已經怎麼想、歷史上這種情況之後怎麼走」，而不只是「發生了什麼」。

第一層：「NVDA 爆治理危機、盤前 -7% → 減碼」。
第二層：「-7% 已經反映了多少？過去五年 NVDA 單日落後大盤這麼多之後，5 天後通常怎樣？
        分析師、放空、選擇權站在哪邊？我跟市場哪裡不同？錯的話賠多少、對的話賺多少？」

這裡只算數字（零 claude 成本），判斷留給 agent：
- event_study：這檔過去 5 年「單日相對 SPY 同方向、同量級」的日子，之後 1/5/20 日的超額報酬分布
  —— 回答「這種跌法歷史上是過度反應（會彈）還是開始（會續跌）」
- 事件前的走勢：5/20/60 日漲跌、離 52 週高點多遠 —— 已經跌了 25% 的股票再爆利空，跟在高點爆利空是兩回事
- 共識與擁擠：分析師評等／目標價、放空比例與月變化、forward PE、估值偏離
- 自己的戰績：決策帳本近 30 天各類決策的勝率與 alpha —— 經理人要知道自己整體有沒有 edge
"""
from __future__ import annotations

import json
import statistics as st
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA = PROJECT_ROOT / "data"

_hist_cache: dict[str, tuple[str, list]] = {}


def _closes(ticker: str) -> list[tuple[str, float]]:
    """[(YYYY-MM-DD, close)]，5 年日線，一天抓一次。"""
    today = date.today().isoformat()
    hit = _hist_cache.get(ticker)
    if hit and hit[0] == today:
        return hit[1]
    out: list[tuple[str, float]] = []
    try:
        from backend.app.routers.chart import _fetch_yahoo_chart_df
        df = _fetch_yahoo_chart_df(ticker, "5y", "1d")
        s = df["Close"].dropna().astype(float)
        out = [(str(i)[:10], float(v)) for i, v in s.items()]
    except Exception:
        out = []
    _hist_cache[ticker] = (today, out)
    return out


def _rets(series: list[tuple[str, float]]) -> dict[str, float]:
    return {series[i][0]: (series[i][1] / series[i - 1][1] - 1) * 100
            for i in range(1, len(series)) if series[i - 1][1]}


def event_study(ticker: str, excess_move_pct: float, horizons=(1, 5, 20),
                min_gap_days: int = 5) -> dict | None:
    """過去 5 年相對 SPY 同方向、量級 ≥ 本次 75%（且 ≥2%）的日子，之後的超額報酬。

    超額報酬＝個股報酬 − SPY 報酬（沒做 beta 調整：高 beta 股的「落後大盤」本來就比較常見，
    但這裡比的是「同一檔自己的歷史」，beta 大致抵銷）。
    """
    px, spy = _closes(ticker), _closes("SPY")
    if len(px) < 300 or len(spy) < 300 or not excess_move_pct:
        return None
    spy_map = dict(spy)
    common = [(d, c) for d, c in px if d in spy_map]
    dates = [d for d, _ in common]
    p = [c for _, c in common]
    s = [spy_map[d] for d in dates]
    thr = max(abs(excess_move_pct) * 0.75, 2.0)
    sign = 1 if excess_move_pct > 0 else -1

    events, last_i = [], -10**9
    for i in range(1, len(p) - 1):
        ex = ((p[i] / p[i - 1]) - (s[i] / s[i - 1])) * 100
        if ex * sign >= thr and i - last_i >= min_gap_days:
            events.append((i, ex))
            last_i = i
    if not events:
        return {"n": 0, "threshold": round(thr, 1)}

    out = {"n": len(events), "threshold": round(thr, 1), "direction": "up" if sign > 0 else "down",
           "horizons": {}, "recent": []}
    for h in horizons:
        fwd = []
        for i, _ in events:
            if i + h < len(p):
                fwd.append(((p[i + h] / p[i]) - (s[i + h] / s[i])) * 100)
        if len(fwd) >= 3:
            cont = sum(1 for f in fwd if f * sign > 0) / len(fwd) * 100
            out["horizons"][h] = {"n": len(fwd), "median": round(st.median(fwd), 2),
                                  "mean": round(st.mean(fwd), 2), "continued_pct": round(cont),
                                  "worst": round(min(fwd) if sign < 0 else max(fwd), 2)}
    for i, ex in events[-5:]:
        f5 = ((p[min(i + 5, len(p) - 1)] / p[i]) - (s[min(i + 5, len(s) - 1)] / s[i])) * 100
        out["recent"].append({"date": dates[i], "excess": round(ex, 1), "fwd5_excess": round(f5, 1)})
    return out


def trend_context(ticker: str, live_price: float | None) -> dict | None:
    px = _closes(ticker)
    if len(px) < 260:
        return None
    closes = [c for _, c in px]
    last = live_price or closes[-1]

    def ret(n):
        return round((last / closes[-1 - n] - 1) * 100, 1) if len(closes) > n else None
    hi52 = max(closes[-252:])
    lo52 = min(closes[-252:])
    return {"ret_5d": ret(5), "ret_20d": ret(20), "ret_60d": ret(60),
            "from_52w_high": round((last / hi52 - 1) * 100, 1),
            "from_52w_low": round((last / lo52 - 1) * 100, 1)}


def _stat_ids(ticker: str) -> dict:
    files = sorted((DATA / "statistics").glob(f"{ticker}_statistics_*.json"))
    if not files:
        return {}
    try:
        d = json.loads(files[-1].read_text())
    except Exception:
        return {}
    out: dict = {"_file_date": files[-1].stem.split("_")[-1]}

    def walk(x):
        if isinstance(x, dict):
            if "id" in x and "value" in x:
                out[x["id"]] = x["value"]
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(d)
    return out


def positioning(ticker: str, live_price: float | None) -> dict:
    s = _stat_ids(ticker)
    out: dict = {}
    if s.get("analystRatings"):
        out["analyst"] = {"rating": s.get("analystRatings"), "count": s.get("analystCount"),
                          "target": s.get("priceTarget"),
                          "upside_pct": round((s["priceTarget"] / live_price - 1) * 100, 1)
                          if s.get("priceTarget") and live_price else None,
                          "as_of": s.get("_file_date")}
    if s.get("shortFloat") is not None:
        si, prior = s.get("shortInterest"), s.get("shortPriorMonth")
        out["short"] = {"float_pct": s.get("shortFloat"), "days_to_cover": s.get("shortRatio"),
                        "mom_change_pct": round((si / prior - 1) * 100, 1) if si and prior else None}
    for k in ("peForward", "pe", "beta"):
        if s.get(k) is not None:
            out[k] = s[k]
    try:
        from backend.app.database import SessionLocal
        from backend.app.models import Stock, Valuation
        db = SessionLocal()
        try:
            v = (db.query(Valuation).join(Stock, Stock.id == Valuation.stock_id)
                 .filter(Stock.ticker == ticker).order_by(Valuation.snapshot_date.desc()).first())
            if v is not None:
                fair = v.next_year_fair_price or v.current_year_fair_price or v.pe_median_price
                # 合理價偏離現價 3 倍以上幾乎都是資料問題（NVDA 拆股前 EPS 算出 $3006），寧缺勿錯
                if fair and live_price and 1 / 3 <= fair / live_price <= 3:
                    out["valuation"] = {"fair_value": round(fair, 2),
                                        "diff_pct": round((live_price / fair - 1) * 100, 1),
                                        "as_of": str(v.snapshot_date)}
        finally:
            db.close()
    except Exception:
        pass
    return out


def track_record() -> dict | None:
    files = sorted((DATA / "agent" / "ledger").glob("*.json"))
    if not files:
        return None
    try:
        tr = json.loads(files[-1].read_text()).get("track_record") or {}
    except Exception:
        return None
    return {"window_days": tr.get("window_days"), "fwd_days": tr.get("fwd_trading_days"),
            "by_group": tr.get("by_group"), "confidence": tr.get("confidence_calibration")}


def intraday_track_record(days: int = 30) -> dict | None:
    """盤中決策自己的戰績：決策價 → 隔天收盤，扣 SPY。樣本夠才算。"""
    try:
        from . import store
        from src.quotes import get_quotes
    except Exception:
        return None
    rows = store.rows("SELECT * FROM decisions WHERE created_at >= datetime('now', ?) AND price IS NOT NULL",
                      (f"-{days} days",))
    rows = [r for r in rows if r["ticker"] != "MARKET"]
    if len(rows) < 5:
        return {"n": len(rows), "note": "樣本不足（<5），先不下結論"}
    q = get_quotes(sorted({r["ticker"] for r in rows} | {"SPY"}))
    spy = (q.get("SPY") or {}).get("price")
    sign = {"add": 1, "open": 1, "trim": -1, "exit": -1, "stop_loss": -1, "hedge": -1, "avoid": -1}
    scored = []
    for r in rows:
        sg = sign.get(r["action"])
        now = (q.get(r["ticker"]) or {}).get("price")
        if not sg or not now or not spy or not r.get("spy_price"):
            continue
        ex = (now / r["price"] - 1) * 100 - (spy / r["spy_price"] - 1) * 100
        scored.append(ex * sg)
    if len(scored) < 5:
        return {"n": len(scored), "note": "可計分的交易型決策 <5"}
    return {"n": len(scored), "win_rate_pct": round(sum(1 for x in scored if x > 0) / len(scored) * 100),
            "avg_alpha_pct": round(st.mean(scored), 2)}


# ── 給 brief 用的文字 ────────────────────────────────────────────────────────

def _pct(v):
    return "—" if v is None else f"{v:+.1f}%"


def render_ticker(ticker: str, excess_move: float | None, live_price: float | None) -> list[str]:
    L = ["- **第二層思考的證據**（程式計算，請引用數字，不要憑印象）："]
    tc = trend_context(ticker, live_price)
    if tc:
        L.append(f"  - 事件前走勢：5 日 {_pct(tc['ret_5d'])}、20 日 {_pct(tc['ret_20d'])}、60 日 {_pct(tc['ret_60d'])}"
                 f"｜距 52 週高 {_pct(tc['from_52w_high'])}、距低 {_pct(tc['from_52w_low'])}")
    if excess_move and abs(excess_move) >= 1.5:
        es = event_study(ticker, excess_move)
        if es and es.get("n"):
            d = "落後" if es["direction"] == "down" else "領先"
            hs = "；".join(
                f"{h} 日後超額中位 {_pct(v['median'])}（延續原方向 {v['continued_pct']}%，n={v['n']}）"
                for h, v in es["horizons"].items())
            L.append(f"  - 歷史基準率：過去 5 年 {ticker} 單日{d} SPY ≥{es['threshold']}% 共 {es['n']} 次 → {hs}")
            if es["recent"]:
                L.append("    最近幾次：" + "、".join(f"{r['date']}（{_pct(r['excess'])} → 5 日 {_pct(r['fwd5_excess'])}）"
                                             for r in es["recent"]))
        elif es is not None:
            L.append(f"  - 歷史基準率：過去 5 年沒有單日相對 SPY ≥{es['threshold']}% 的同方向先例（罕見事件，基準率不可用）")
    pos = positioning(ticker, live_price)
    bits = []
    if pos.get("analyst"):
        a = pos["analyst"]
        bits.append(f"分析師 {a['rating']}（{a['count']:.0f} 位，目標價 ${a['target']}，隱含 {_pct(a['upside_pct'])}）")
    if pos.get("short"):
        sh = pos["short"]
        bits.append(f"放空 {sh['float_pct']}% 流通股（回補 {sh['days_to_cover']} 天，月變化 {_pct(sh['mom_change_pct'])}）")
    if pos.get("peForward"):
        bits.append(f"Forward PE {pos['peForward']:.1f}")
    if pos.get("beta"):
        bits.append(f"beta {pos['beta']:.2f}")
    v = pos.get("valuation") or {}
    if v.get("fair_value"):
        bits.append(f"PE 中位合理價 ${v['fair_value']}（現價相對 {_pct(v['diff_pct'])}）")
    if bits:
        L.append("  - 共識與擁擠：" + "｜".join(bits))
    try:   # 晨報戰情官對這檔的已結算決策教訓（scripts/decision_lessons.py）
        from scripts.decision_lessons import lessons_for_ticker
        past = lessons_for_ticker(ticker, n=2)
        if past:
            L.append("  - 你之前對這檔的決策與教訓：")
            L += [f"    {x}" for x in past]
    except Exception:  # noqa: BLE001
        pass
    return L


def render_self_calibration() -> list[str]:
    L = ["### 你自己的戰績（校準用：沒有 edge 的時候，最好的交易是不交易）"]
    tr = track_record()
    if tr and tr.get("by_group"):
        for g, v in tr["by_group"].items():
            L.append(f"- 晨報 {g}：近 {tr['window_days']} 天 {v['count']} 筆、{tr['fwd_days']} 日勝率 {v['win_rate_pct']}%、"
                     f"平均 alpha(vs SPY) {_pct(v['avg_alpha_spy_pct'])}")
    it = intraday_track_record()
    if it:
        if it.get("win_rate_pct") is not None:
            L.append(f"- 盤中決策：{it['n']} 筆交易型決策，勝率 {it['win_rate_pct']}%、平均 alpha {_pct(it['avg_alpha_pct'])}")
        else:
            L.append(f"- 盤中決策：{it.get('note')}")
    L.append("")
    return L if len(L) > 2 else []
