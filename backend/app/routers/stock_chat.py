"""個股問答 —— 在個股頁直接問技術面 / 財報 / 估值，答案踩在 stock-radar 自己的資料上。

跟 ai_analysis 的「決策卡」不同：那張卡是固定格式、每日一張；這裡是自由問答，
問什麼就餵什麼資料。核心是一張**資料區塊路由表**（SECTIONS）：問題裡出現
「毛利率」就去撈三大財報，出現「支撐」就去撈技術面與 S/R，沒點到的區塊不撈
也不進 prompt —— 個股頁十幾個資料源全塞給模型，既慢又貴，還會稀釋重點。

續問走 `claude --resume`：第一問把資料包送進去，之後只送新問題（外加這輪才點到
的新區塊）。同一條對話的脈絡由 claude 自己保存，我們不重送。

所有問答（不分 ticker）寫進 chat_messages 一張表，`/qa` 頁面直接查它 ——
「統一紀錄問過的問題」不需要另一份儲存。

範圍（scope）有三種，同一套管線都吃：
  單檔    ticker=NVDA           → 逐檔區塊（技術面/財報/…）＋需要時的大盤背景
  跨標的  問句點名多個代號       → 每檔各撈一份，prompt 裡照 ticker 分段
  大盤    ticker 留空            → 指數/總經/板塊/市場新聞/我的組合曝險
  族群    問句點名產業主題       → 那組股票的漲跌排行＋主題新聞（「資安股為什麼跌」）
  個股頁問大盤                    → 看問句的主詞決定（classify_intent）：只問大盤就不撈這檔，
                                     「Fed 降息對這檔的影響」這種兩邊都講的就兩邊都撈
          （產業分組來自 DB 的 industries 表，跟上面兩種範圍疊加，不另開 session 範圍）

Endpoints（ticker 一律是可選參數，不在路徑上）:
  GET    /api/stock-chat/stream?q=&ticker=      — SSE 串流問答（前端用）
  POST   /api/stock-chat/ask                    — 同上但一次回完（腳本 / curl 用）
  GET    /api/stock-chat/suggestions?ticker=    — 建議問題
  GET    /api/stock-chat/sessions?ticker=       — 這個範圍的歷史對話
  GET    /api/stock-chat/sessions/{sid}         — 單一對話的全部訊息
  DELETE /api/stock-chat/sessions/{sid}         — 刪一整條對話
  GET    /api/stock-chat/log                    — 統一問答紀錄（依對話收合）
  GET    /api/stock-chat/log/facets             — 紀錄頁的側欄統計
  PATCH  /api/stock-chat/messages/{mid}         — 標星 / 加註記
"""
import json
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterator
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, func, or_
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal, get_db
from ..models import ChatMessage, ChatSession, Industry, Stock

_LIB_DIR = settings.PROJECT_ROOT.parent / "scripts" / "lib"
if _LIB_DIR.exists() and str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))
if str(settings.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(settings.PROJECT_ROOT))
try:
    import claude_guard as _guard  # noqa: E402
except ModuleNotFoundError:
    from src import claude_guard as _guard  # noqa: E402

router = APIRouter()

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
_TICKER_RE = re.compile(r"[A-Z0-9.\-]{1,12}")

# 一則回答最多等這麼久。claude -p 打 sonnet 的問答通常 5-25 秒，
# 逾時多半代表它跑去用工具而不是卡住。
_TIMEOUT_S = 180
_MODEL = "sonnet"


# ══ 資料區塊 ══════════════════════════════════════════════════════════════════
# 每個 builder 回一段 markdown（沒資料就回 None，prompt 裡會標「無資料」）。
# builder 在 thread pool 裡跑，要 DB 的自己開 session —— Session 不是 thread-safe。

def _fmt(v, unit: str = "", nd: int = 2) -> str:
    if v is None:
        return "—"
    if isinstance(v, str):
        return v
    a = abs(v)
    if unit == "money":
        for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
            if a >= div:
                return f"{v / div:.2f}{suf}"
        return f"{v:.2f}"
    return f"{v:.{nd}f}"


def _last_two_closes(symbol: str) -> tuple[float, float | None] | None:
    """最新收盤與前一收盤。

    Yahoo chart API 優先、yfinance 當後備：yfinance 的 `.info` / `download` 這陣子
    動不動回 YFRateLimitError，撞到時它內部還會重試（實測一輪指數報價要 11 秒）。
    chart API 這條路穩定且快一個量級，只拿最後兩根收盤也用不到 yfinance 的加值。
    """
    from .chart import _fetch_yahoo_chart_df
    import yfinance as yf

    for fetch in (lambda: _fetch_yahoo_chart_df(symbol, "5d", "1d"),
                  lambda: yf.Ticker(symbol).history(period="5d", auto_adjust=True)):
        try:
            df = fetch()
        except Exception:
            continue
        if df.empty:
            continue
        closes = df["Close"].dropna().astype(float)
        if len(closes) >= 1:
            return float(closes.iloc[-1]), (float(closes.iloc[-2]) if len(closes) >= 2 else None)
    return None


def _last_two_closes_dated(symbol: str) -> tuple[float, float | None, str | None] | None:
    """最新兩個收盤與最後一根 K 線日期，讓不同來源能先對齊時間再解讀。"""
    from .chart import _fetch_yahoo_chart_df
    import yfinance as yf

    for fetch in (lambda: _fetch_yahoo_chart_df(symbol, "5d", "1d"),
                  lambda: yf.Ticker(symbol).history(period="5d", auto_adjust=True)):
        try:
            df = fetch()
        except Exception:
            continue
        if df.empty:
            continue
        closes = df["Close"].dropna().astype(float)
        if len(closes) < 1:
            continue
        raw_date = closes.index[-1]
        as_of = raw_date.strftime("%Y-%m-%d") if hasattr(raw_date, "strftime") else str(raw_date)[:10]
        return (float(closes.iloc[-1]),
                float(closes.iloc[-2]) if len(closes) >= 2 else None,
                as_of)
    return None


def _sec_quote(ticker: str) -> str | None:
    from src.quotes import get_quotes

    labels = {ticker: ticker, "SPY": "S&P 500", "QQQ": "Nasdaq 100", "^VIX": "VIX"}
    quotes = get_quotes(list(labels), use_cache=False)

    L = ["## 盤中行情與大盤（Yahoo regularMarketPrice；不是昨日收盤快取）"]
    for sym, label in labels.items():
        q = quotes.get(sym)
        if not q:
            L.append(f"- {label}: 取不到報價")
            continue
        ccy = q.get("currency") or "USD"
        chg = f"（{q['change_percent']:+.2f}%）" if q.get("change_percent") is not None else ""
        L.append(f"- {label}: {q['price']:.2f} {ccy}{chg}｜市場 {q.get('market_state') or 'UNKNOWN'}"
                 f"｜報價時間 {q.get('as_of') or q.get('last_date') or '—'}"
                 f"｜前收 {_fmt(q.get('previous_close'))}｜來源 Yahoo {q.get('source')}")
    return "\n".join(L)


def _sec_technical(ticker: str) -> str | None:
    """技術面：均線/動能/量能/支撐壓力，外加 chart 頁那套 TradingView 式綜合評級。"""
    from .chart import get_chart
    from .portfolio import _fetch_technicals

    t = _fetch_technicals(ticker)
    chart = None
    try:
        chart = get_chart(ticker, period="1y")
    except Exception:
        pass
    if not t and not chart:
        return None

    L = ["## 技術面（近一年日線）"]
    if t:
        r = t.get("returns") or {}
        L.append(f"- 收盤 ${t.get('price')}｜1日 {_fmt(r.get('1d'))}%｜1週 {_fmt(r.get('1w'))}%"
                 f"｜1月 {_fmt(r.get('1m'))}%｜3月 {_fmt(r.get('3m'))}%")
        L.append(f"- RSI-14 {t.get('rsi_14')}｜MA5/20/50 {t.get('ma5')}/{t.get('ma20')}/{t.get('ma50')}"
                 f"｜現價相對 MA20 {_fmt(t.get('price_vs_ma20_pct'))}%")
        if t.get("ma_cross"):
            L.append(f"- 均線交叉：{'黃金交叉' if t['ma_cross'] == 'golden' else '死亡交叉'}")
        if t.get("volume_ratio"):
            L.append(f"- 量能 {t['volume_ratio']}× 20 日均量")
        if t.get("vol_regime"):
            L.append(f"- 波動狀態 {t['vol_regime']}（年化 EWMA {_fmt(t.get('ewma_vol'))}%"
                     f"，一年百分位 {t.get('vol_pct_rank')}）")
        for lvl in t.get("near_support", []):
            L.append(f"- 近支撐 ${lvl['price']}（距 {lvl['dist_pct']}%，強度 {lvl['strength']}）")
        for lvl in t.get("near_resistance", []):
            L.append(f"- 近壓力 ${lvl['price']}（距 {lvl['dist_pct']}%，強度 {lvl['strength']}）")
        for b in t.get("breakouts", []):
            L.append(f"- 昨日突破壓力 ${b['price']}（{b['move_pct']:+.2f}%）")
        for b in t.get("breakdowns", []):
            L.append(f"- 昨日跌破支撐 ${b['price']}（{b['move_pct']:+.2f}%）")

    if chart:
        bars = chart.get("bars") or []
        last = bars[-1] if bars else {}
        keys = [("macd", "MACD"), ("signal", "MACD Signal"), ("hist", "MACD 柱"),
                ("k", "KD-K"), ("d", "KD-D"), ("bb_upper", "布林上"),
                ("bb_mid", "布林中"), ("bb_lower", "布林下"), ("atr", "ATR"),
                ("adx", "ADX"), ("ema20", "EMA20"), ("ema50", "EMA50"), ("ema200", "EMA200")]
        vals = [f"{lab} {_fmt(last.get(k))}" for k, lab in keys if last.get(k) is not None]
        if vals:
            L.append("- 指標最新值：" + "｜".join(vals))
        rating = ((chart.get("analytics") or {}).get("rating") or {})
        if rating.get("overall"):
            o, ma, osc = rating["overall"], rating.get("moving_averages", {}), rating.get("oscillators", {})
            L.append(f"- 綜合評級 {o['label']}（{o['score']}）｜均線 {ma.get('label')}"
                     f"（買{ma.get('buy')}/中{ma.get('neutral')}/賣{ma.get('sell')}）"
                     f"｜擺盪 {osc.get('label')}（買{osc.get('buy')}/中{osc.get('neutral')}/賣{osc.get('sell')}）")
        stats = ((chart.get("analytics") or {}).get("stats") or {})
        pos = [(f"{lab} {stats[k]}") for k, lab in
               (("high_52w", "52週高"), ("low_52w", "52週低"), ("pct_from_high", "距高點%"),
                ("pct_from_low", "距低點%"), ("current_drawdown", "目前回檔%"),
                ("max_drawdown", "最大回檔%")) if stats.get(k) is not None]
        if pos:
            L.append("- 位置：" + "｜".join(pos))
        risk = [(f"{lab} {stats[k]}") for k, lab in
                (("atr", "ATR"), ("atrp", "ATR%"), ("hv20", "20日歷史波動%"), ("rvol", "相對量能"),
                 ("beta", "Beta"), ("alpha", "Alpha%"), ("sharpe", "Sharpe"),
                 ("rs_mansfield", "Mansfield RS"), ("stop_2atr", "2ATR 停損參考"),
                 ("target_3r", "3R 目標參考")) if stats.get(k) is not None]
        if risk:
            L.append("- 風險統計：" + "｜".join(risk))
        fib = ((chart.get("analytics") or {}).get("fib") or {})
        if fib.get("levels"):
            lv = "｜".join(f"{x.get('label')} ${_fmt(x.get('price'))}" for x in fib["levels"][:7])
            L.append(f"- 斐波那契（{fib.get('direction')}，"
                     f"波段 ${fib.get('swing_low')}–${fib.get('swing_high')}）：{lv}")
        vp = ((chart.get("analytics") or {}).get("volume_profile") or {})
        if vp.get("poc"):
            L.append(f"- 成交量分布：POC ${_fmt(vp.get('poc'))}"
                     f"｜價值區 ${_fmt(vp.get('val'))}–${_fmt(vp.get('vah'))}")
    return "\n".join(L)


def _sec_valuation(ticker: str) -> str | None:
    from .ai_analysis import _valuation_context

    db = SessionLocal()
    try:
        company, v = _valuation_context(ticker, db)
    finally:
        db.close()
    if not v:
        return None
    L = [f"## 估值（stock-radar DB，{company}；快照日 {v.get('snapshot_date') or '—'}）"]
    if v.get("industry"):
        L.append(f"- 產業分組：{v['industry']}")
    if v.get("pe_median_price") is not None:
        L.append(f"- 5 年中位 PE {v.get('pe_median_5y')} → 合理價 ${v['pe_median_price']}")
    if v.get("next_year_fair_price") is not None:
        L.append(f"- 明年 EPS ${v.get('next_year_eps')} → 合理價 ${v['next_year_fair_price']}")
    if v.get("current_year_eps") is not None:
        L.append(f"- 今年 EPS ${v['current_year_eps']}")
    if v.get("valuation_status"):
        diff = v.get("valuation_diff_pct")
        L.append(f"- 估值狀態：{v['valuation_status']}"
                 + (f"（{diff:+.1f}%）" if diff is not None else ""))
    if v.get("eps_growth_5y") is not None:
        L.append(f"- 5 年 EPS 成長 {v['eps_growth_5y']}%｜營收成長 {v.get('revenue_growth_5y')}%")
    return "\n".join(L)


def _sec_pe_history(ticker: str) -> str | None:
    from .pe import get_pe

    try:
        data = get_pe(ticker)
    except HTTPException:
        return None
    hist = data.get("pe_history") or data.get("history") or []
    L = ["## PE 歷史（fullratio）"]
    for k in ("current_pe", "median_pe", "min_pe", "max_pe", "median_5y", "average_pe"):
        if data.get(k) is not None:
            L.append(f"- {k}: {data[k]}")
    rows = hist[-12:] if isinstance(hist, list) else []
    for r in rows:
        if isinstance(r, dict):
            year = r.get("year") or r.get("date") or r.get("period")
            pe = r.get("pe") or r.get("pe_ratio") or r.get("value")
            if year is not None and pe is not None:
                L.append(f"- {year}: PE {pe}")
    return "\n".join(L) if len(L) > 1 else None


def _sec_dcf(ticker: str) -> str | None:
    from .dcf import get_dcf

    try:
        d = get_dcf(ticker)
    except Exception:
        return None
    L = ["## DCF 估值（stock-radar 自算）"]
    for k, label in (("fair_value", "每股內在價值"), ("current_price", "現價"),
                     ("upside_pct", "上檔空間 %"), ("wacc", "WACC"),
                     ("terminal_growth", "永續成長率"), ("fcf_growth", "FCF 成長假設"),
                     ("scenario", "情境")):
        if d.get(k) is not None:
            L.append(f"- {label}: {d[k]}")
    # 不同版本的 DCF JSON 欄位名不完全一樣，其餘純量欄位一併帶上（避免漏掉關鍵假設）
    for k, v in d.items():
        if k not in {"fair_value", "current_price", "upside_pct", "wacc", "terminal_growth",
                     "fcf_growth", "scenario"} and isinstance(v, (int, float, str)):
            L.append(f"- {k}: {v}")
    return "\n".join(L) if len(L) > 1 else None


_FIN_MAX_ROWS = 22
_FIN_MAX_PERIODS = 6


def _fin_block(ticker: str, statement: str, freq: str) -> list[str]:
    from .financials import statement as fin_statement

    try:
        data = fin_statement(ticker, statement, freq=freq, limit=_FIN_MAX_PERIODS)
    except HTTPException:
        return []
    periods = data.get("periods") or []
    if not periods:
        return []
    rows = [r for r in data["line_items"] if not r.get("is_header")]
    # 小計列（營收、毛利、營業利益、淨利…）本來就是要看的；其餘按申報順序補到上限
    picked = [r for r in rows if r.get("is_total")][:_FIN_MAX_ROWS]
    if len(picked) < _FIN_MAX_ROWS:
        seen = {r["concept"] for r in picked}
        picked += [r for r in rows if r["concept"] not in seen][: _FIN_MAX_ROWS - len(picked)]
        picked.sort(key=lambda r: rows.index(r))
    label = data["label"] + ("（年度）" if freq == "annual" else "（單季）")
    out = [f"### {label}　期間：{' | '.join(periods)}"]
    for r in picked:
        unit = "money" if (r.get("unit") or "").upper() in {"USD", "TWD", "EUR", "JPY"} else ""
        vals = " | ".join(_fmt(r["values"].get(p), unit) for p in periods)
        out.append(f"- {r['label']}（{r.get('unit') or ''}）: {vals}")
    return out


# derived metrics 的 pct 存的是比率（0.71），不是百分數 —— 這裡要 ×100 才不會
# 把「毛利率 71%」印成「0.7%」餵給模型
_METRIC_FMT = {"pct": lambda v: f"{v * 100:.1f}%", "money": lambda v: _fmt(v, "money"),
               "per_share": lambda v: f"{v:.2f}", "shares": lambda v: _fmt(v, "money"),
               "ratio": lambda v: f"{v:.2f}"}


def _metrics_block(ticker: str, freq: str) -> list[str]:
    """derive_metrics.py 算好的基本面指標（毛利率、ROE、FCF…）—— 比原始科目好讀。"""
    from .financials import metrics as fin_metrics

    try:
        d = fin_metrics(ticker, freq=freq, limit=_FIN_MAX_PERIODS)
    except HTTPException:
        return []
    periods = d.get("periods") or []
    if not periods:
        return []
    out = [f"### 基本面指標（{'年度' if freq == 'annual' else '單季'}）"
           f"　期間：{' | '.join(periods)}"]
    for g in d.get("groups") or []:
        out.append(f"**{g['group']}**")
        for item in g["items"]:
            fmt = _METRIC_FMT.get(item.get("format"), lambda v: _fmt(v))
            vals = " | ".join(fmt(item["values"][p]) if item["values"].get(p) is not None else "—"
                              for p in periods)
            out.append(f"- {item['label']}: {vals}")
    return out


def _sec_financials(ticker: str) -> str | None:
    L = ["## 財報（SEC XBRL；數字新到舊，橫向對齊期間）"]
    body: list[str] = []
    body += _metrics_block(ticker, "annual")
    body += _metrics_block(ticker, "quarterly")
    if not body:      # 沒跑過 derive_metrics.py 時退回原始三大表
        for stmt in ("income", "balance", "cashflow"):
            body += _fin_block(ticker, stmt, "annual")
        body += _fin_block(ticker, "income", "quarterly")
    if not body:
        return None
    return "\n".join(L + body)


def _sec_segments(ticker: str) -> str | None:
    from .segments import latest as seg_latest

    try:
        d = seg_latest(ticker, months=3)
    except HTTPException:
        try:
            d = seg_latest(ticker, months=12)
        except HTTPException:
            return None
    segs = d.get("segments") or []
    if not segs:
        return None
    L = [f"## 分部門（{d.get('report_name')}；本期 {d.get('period_end')}"
         f"，去年同期 {d.get('prior_period_end')}，幣別 {d.get('currency')}）"]
    for s in segs:
        bits = [f"- {s['segment']}：營收 {_fmt(s.get('revenue'), 'money')}"]
        if s.get("revenue_yoy_pct") is not None:
            bits.append(f"YoY {s['revenue_yoy_pct']:+.1f}%")
        if s.get("profit") is not None:
            bits.append(f"利潤 {_fmt(s['profit'], 'money')}")
        if s.get("profit_yoy_pct") is not None:
            bits.append(f"利潤 YoY {s['profit_yoy_pct']:+.1f}%")
        L.append("｜".join(bits))
    return "\n".join(L)


def _sec_peers(ticker: str) -> str | None:
    from .compare import compare_with_peers

    db = SessionLocal()
    try:
        d = compare_with_peers(ticker, db)
    except HTTPException:
        return None
    finally:
        db.close()
    L = [f"## 同業比較（{d.get('industry')}，{d.get('peer_count')} 檔）"]
    imp = d.get("implied") or {}
    if imp.get("peer_median_pe"):
        L.append(f"- 同業中位 PE {imp['peer_median_pe']}（n={imp.get('peer_n')}）"
                 f"｜本檔自己 5 年中位 PE {imp.get('own_pe_median_5y')}")
        for k, label in (("current_year", "今年 EPS 推算"), ("next_year", "明年 EPS 推算")):
            b = imp.get(k)
            if b:
                L.append(f"- 用同業中位 PE 的{label}合理價 ${b['fair_price']}"
                         f"（現價偏離 {b.get('diff_pct')}%）")
    for s in d.get("stats") or []:
        if s.get("target") is None or not s.get("n"):
            continue
        unit = "x" if s.get("unit") == "x" else (s.get("unit") or "")
        line = (f"- {s['label']}：本檔 {_fmt(s['target'])}{unit}"
                f"｜同業中位 {_fmt(s.get('median'))}{unit}"
                f"（p25 {_fmt(s.get('p25'))} / p75 {_fmt(s.get('p75'))}）")
        if s.get("rank") and s.get("rank_total"):
            line += f"｜排名 {s['rank']}/{s['rank_total']}"
        L.append(line)
    return "\n".join(L) if len(L) > 1 else None


def _sec_news(ticker: str) -> str | None:
    from .news import _fetch_news

    try:
        news = _fetch_news(f"{ticker.split('.')[0]} stock", limit=12)
    except HTTPException:
        return None
    if not news:
        return None
    L = ["## 近期新聞標題（Google News）"]
    for i, n in enumerate(news, 1):
        meta = " · ".join(x for x in [n.get("source"), (n.get("published_at") or "")[:10]] if x)
        L.append(f"- [新聞{i}] {n['title']}" + (f"（{meta}）" if meta else ""))
    return "\n".join(L)


_NOTE_MAX_CHARS = 6000


def _sec_earnings_notes(ticker: str) -> str | None:
    """最近一季的財報筆記全文（Obsidian，我自己寫的）＋前一季的摘要。"""
    from .earnings_notes import get_note, list_notes

    try:
        quarters = (list_notes(ticker) or {}).get("quarters") or []
    except Exception:
        return None
    if not quarters:
        return None
    L = ["## 我的財報筆記（Obsidian 投資/財報筆記；這是我自己寫的，不是外部研報）"]
    budget = _NOTE_MAX_CHARS
    for q in quarters[:2]:
        try:
            note = get_note(ticker, q["quarter"])
        except HTTPException:
            continue
        md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", note.get("markdown") or "")  # 圖片對模型無意義
        md = re.sub(r"\n{3,}", "\n\n", md).strip()
        if len(md) > budget:
            md = md[:budget] + "\n…（後略）"
        budget -= len(md)
        L.append(f"### {q['quarter']}（報告日 {q.get('report_date') or '—'}）\n{md}")
        if budget <= 0:
            break
    return "\n".join(L)


def _sec_my_notes(ticker: str) -> str | None:
    """Obsidian 投資筆記裡跟這檔有關的論點（vault_notes 索引）。"""
    root = str(settings.PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from src.analysis import vault_notes
    except Exception:
        return None
    try:
        hits = vault_notes.notes_for_tickers([ticker], days=180, per_ticker=3)
    except Exception:
        return None
    notes = hits.get(ticker.upper()) or []
    if not notes:
        return None
    L = ["## 我的投資筆記論點（Obsidian，近 180 天）"]
    for n in notes:
        bits = [f"- [{n['date']}] {n['title']}"]
        if n.get("action"):
            bits.append(f"當時動作：{n['action']}")
        if n.get("stop_loss"):
            bits.append(f"停損 ${n['stop_loss']}")
        L.append("｜".join(bits) + f"\n  └ 論點：{n.get('thesis', '')}")
    return "\n".join(L)


def _sec_position(ticker: str) -> str | None:
    from .earnings_notes import _positions

    try:
        pos = _positions().get(ticker.upper())
    except Exception:
        return None
    if not pos:
        return None
    return ("## 我的持倉\n"
            f"- 股數 {pos.get('shares')}｜平均成本 ${pos.get('avg_cost')}"
            f"｜帳戶 {', '.join(pos.get('accounts') or []) or '—'}")




# ══ 大盤 / 總經資料區塊 ═════════════════════════════════════════════════════════
# 這些不吃 ticker：問「今天大盤怎樣」「殖利率倒掛了嗎」「我的部位曝險在哪」時用。

_INDEX_SYMBOLS = {"SPY": "S&P 500", "QQQ": "Nasdaq 100", "DIA": "Dow 30",
                  "IWM": "Russell 2000", "^VIX": "VIX"}


def _sec_market_quote() -> str | None:
    from src.quotes import get_quotes

    quotes = get_quotes(list(_INDEX_SYMBOLS), use_cache=False)
    L = ["## 指數盤中快照（Yahoo regularMarketPrice；不是昨日收盤快取）"]
    for sym, label in _INDEX_SYMBOLS.items():
        q = quotes.get(sym)
        if not q:
            L.append(f"- {label}: 取不到報價")
            continue
        chg = f"（{q['change_percent']:+.2f}%）" if q.get("change_percent") is not None else ""
        L.append(f"- {label}: {q['price']:.2f} {q.get('currency') or 'USD'}{chg}"
                 f"｜市場 {q.get('market_state') or 'UNKNOWN'}"
                 f"｜報價時間 {q.get('as_of') or q.get('last_date') or '—'}"
                 f"｜前收 {_fmt(q.get('previous_close'))}｜來源 Yahoo {q.get('source')}")
    return "\n".join(L)


def _sec_macro() -> str | None:
    """利率 / 匯率 / 原物料快照 + 殖利率利差（macro 頁那一整排）。"""
    from .macro import get_macro_overview

    try:
        d = get_macro_overview()
    except Exception:
        return None
    items = d.get("items") or []
    if not items:
        return None
    L = ["## 總經指標"]
    for it in items:
        if it.get("price") is None:
            continue
        chg = f"（{it['change_pct']:+.2f}%）" if it.get("change_pct") is not None else ""
        L.append(f"- {it.get('label') or it.get('symbol')}: {it['price']}{chg}")
    yc = d.get("yield_curve") or {}
    if yc.get("spread_10y_3m") is not None:
        L.append(f"- 殖利率利差 10Y-3M: {yc['spread_10y_3m']}"
                 f"（{'倒掛' if yc.get('inverted_10y_3m') else '正斜率'}）"
                 f"｜10Y-5Y: {yc.get('spread_10y_5y')}")
    return "\n".join(L)


def _sec_sector_rs() -> str | None:
    """11 個板塊 ETF 相對 SPY 的強弱排名（RS rating 新到舊）。"""
    from .sectors import get_sector_rs

    try:
        d = get_sector_rs()
    except Exception:
        return None
    items = d.get("items") or []
    if not items:
        return None
    br = d.get("benchmark_returns") or {}
    L = [f"## 板塊相對強弱（基準 {d.get('benchmark')}：1週 {br.get('1w')}% / 1月 {br.get('1m')}%"
         f" / 3月 {br.get('3m')}% / 6月 {br.get('6m')}%）"]
    for it in items:
        r, rs = it.get("returns") or {}, it.get("rs") or {}
        L.append(f"- {it.get('zh') or it.get('label')}（{it['symbol']}，{it.get('group')}）"
                 f"：RS評分 {it.get('rs_rating')}｜報酬 1週 {r.get('1w')}% / 1月 {r.get('1m')}%"
                 f" / 3月 {r.get('3m')}%｜超額 1月 {rs.get('1m')}% / 3月 {rs.get('3m')}%")
    return "\n".join(L)


def _sec_sector_exposure() -> str | None:
    """我的持股與觀察清單按板塊分組 —— 問「我壓太多在哪」時用。"""
    from .sectors import get_sector_exposure

    try:
        d = get_sector_exposure()
    except Exception:
        return None
    groups = d.get("sectors") or {}
    if not groups:
        return None
    L = ["## 我的板塊曝險（依成本權重）"]
    for etf, g in sorted(groups.items(), key=lambda kv: -(kv[1].get("cost_weight_pct") or 0)):
        held = [t["symbol"] for t in g.get("tickers", []) if t.get("held")]
        L.append(f"- {etf}: 成本權重 {g.get('cost_weight_pct')}%｜持有 {g.get('held_count')} 檔"
                 + (f"（{', '.join(held[:8])}）" if held else ""))
    return "\n".join(L)


def _sec_market_news() -> str | None:
    """每日市場新聞（scripts 產的那份，含我自己的持倉視角摘要）。"""
    from .market_news import latest_news

    try:
        d = latest_news()
    except HTTPException:
        return None
    L = [f"## 今日市場新聞（{d.get('date')}，{d.get('count')}/{d.get('total')} 則經篩選）"]
    if d.get("market_summary"):
        L.append(f"- 大盤主線：{d['market_summary']}")
    for i, it in enumerate((d.get("items") or [])[:12], 1):
        title = it.get("title") or ""
        why = it.get("why") or it.get("summary") or ""
        tick = ",".join(it.get("tickers") or []) if isinstance(it.get("tickers"), list) else ""
        L.append(f"- [新聞{i}] {title}" + (f"（{tick}）" if tick else "")
                 + (f" — {why[:120]}" if why else ""))
    return "\n".join(L)


def _sec_my_portfolio() -> str | None:
    """整個持倉組合（不是單一檔）—— 問「我現在整體部位如何」時用。"""
    from .earnings_notes import _positions

    try:
        pos = _positions()
    except Exception:
        return None
    if not pos:
        return None
    rows = sorted(pos.items(), key=lambda kv: -(kv[1].get("shares") or 0) * (kv[1].get("avg_cost") or 0))
    L = [f"## 我的持倉組合（{len(rows)} 檔，成本口徑）"]
    for t, p in rows[:40]:
        cost = (p.get("shares") or 0) * (p.get("avg_cost") or 0)
        currency = "TWD" if t.upper().endswith(".TW") else "USD"
        money = "NT$" if currency == "TWD" else "$"
        L.append(f"- {t}: {p.get('shares')} 股｜幣別 {currency}｜均價 {money}{p.get('avg_cost')}"
                 f"｜成本 {money}{_fmt(cost, 'money')}")
    if len(rows) > 40:
        L.append(f"- （其餘 {len(rows) - 40} 檔略）")
    return "\n".join(L)


_PORTFOLIO_DECISION_TTL = 300
_portfolio_decision_cache: tuple[float, str] | None = None
_portfolio_decision_lock = threading.Lock()


def _sane_fair_value(value: object, price: float | None) -> float | None:
    """擋掉拆股、幣別或欄位錯置造成的荒謬合理價，不交給 LLM 自行猜。"""
    try:
        fair = float(value)
    except (TypeError, ValueError):
        return None
    if fair <= 0:
        return None
    # 操作建議採保守門檻：低於現價 40% 或高於 2.5 倍通常是拆股未回溯、
    # EPS 單位或幣別錯置。寧可標成缺資料，也不要拿極端髒值產生加減碼結論。
    if price and not 0.40 <= fair / price <= 2.50:
        return None
    return fair


def _portfolio_decision_row(item: tuple[str, dict]) -> dict:
    """抓一檔持倉的決策欄位；刻意只留跨股比較需要的摘要，避免 prompt 爆量。"""
    from .ai_analysis import _valuation_context
    from .portfolio import _fetch_technicals

    ticker, position = item
    try:
        technical = _fetch_technicals(ticker) or {}
    except Exception:
        technical = {}
    db = SessionLocal()
    try:
        _, valuation = _valuation_context(ticker, db)
    except Exception:
        valuation = {}
    finally:
        db.close()
    return {"ticker": ticker, "position": position, "technical": technical,
            "valuation": valuation}


def _sec_portfolio_decisions() -> str | None:
    """全持倉逐檔的成本、權重、技術點位與估值，供加減碼問題直接比較。"""
    global _portfolio_decision_cache
    with _portfolio_decision_lock:
        hit = _portfolio_decision_cache
        if hit and time.time() - hit[0] < _PORTFOLIO_DECISION_TTL:
            return hit[1]

        from .earnings_notes import _positions

        try:
            positions = _positions()
        except Exception:
            return None
        if not positions:
            return None

        items = sorted(positions.items())
        with ThreadPoolExecutor(max_workers=min(8, len(items))) as ex:
            rows = list(ex.map(_portfolio_decision_row, items))

        # 技術指標用完成的日 K；「現在多少」另外抓 regularMarketPrice，避免開盤後仍拿昨收操作。
        from src.quotes import _chart_one
        with ThreadPoolExecutor(max_workers=min(12, len(items))) as ex:
            live_quotes = dict(zip((t for t, _ in items), ex.map(_chart_one, (t for t, _ in items))))
        for row in rows:
            row["live_quote"] = live_quotes.get(row["ticker"]) or {}

        fx_quote = _last_two_closes_dated("TWD=X")
        twd_per_usd = fx_quote[0] if fx_quote and fx_quote[0] > 0 else None

        # 有行情用最新市值，行情缺漏才退回成本；台股先換成 USD，不能把 TWD 與 USD 直接相加。
        for row in rows:
            p, t, q = row["position"], row["technical"], row["live_quote"]
            shares = p.get("shares") or 0
            price = q.get("price") if q.get("price") is not None else t.get("price")
            local_value = shares * (price if price is not None else (p.get("avg_cost") or 0))
            is_twd = row["ticker"].upper().endswith(".TW")
            row["value"] = local_value / twd_per_usd if is_twd and twd_per_usd else local_value
        total_value = sum(r["value"] for r in rows)
        rows.sort(key=lambda r: -r["value"])

        benchmark = _chart_one("SPY")
        market_date = benchmark.get("as_of") or benchmark.get("last_date") if benchmark else None
        technical_count = sum(bool(r["technical"]) for r in rows)
        valuation_count = sum(any(
            _sane_fair_value(r["valuation"].get(k), r["technical"].get("price")) is not None
            for k in ("pe_median_price", "next_year_fair_price")
        ) for r in rows)
        L = [f"## 持倉逐檔決策資料（{len(rows)} 檔；行情基準日 {market_date or '最新可得收盤'}）",
             f"- 覆蓋率：技術面 {technical_count}/{len(rows)}｜估值 {valuation_count}/{len(rows)}；"
             "權重以最新收盤估算，缺報價時才用成本替代。"
             + (f"台股按 1 USD = {twd_per_usd:.2f} TWD 換算。" if twd_per_usd else "台股匯率缺失，相關權重僅供參考。"),
             "- 欄位：現價/成本/未實現報酬/估算權重｜趨勢與動能｜支撐/壓力｜估值快照與合理價。"]

        for row in rows:
            ticker, p, t, v, q = (row["ticker"], row["position"], row["technical"],
                                  row["valuation"], row["live_quote"])
            price = q.get("price") if q.get("price") is not None else t.get("price")
            avg = p.get("avg_cost")
            currency = "TWD" if ticker.upper().endswith(".TW") else "USD"
            money = "NT$" if currency == "TWD" else "$"
            pnl = ((price - avg) / avg * 100) if price is not None and avg else None
            weight = row["value"] / total_value * 100 if total_value else None
            support = (t.get("near_support") or [{}])[0].get("price")
            resistance = (t.get("near_resistance") or [{}])[0].get("price")
            trend_bits = [f"RSI {t.get('rsi_14') if t.get('rsi_14') is not None else '—'}",
                          f"MA20 {money}{_fmt(t.get('ma20'))}", f"MA50 {money}{_fmt(t.get('ma50'))}"]
            if t.get("breakdowns"):
                trend_bits.append(f"剛跌破 {money}{t['breakdowns'][0].get('price')}")
            elif t.get("breakouts"):
                trend_bits.append(f"剛突破 {money}{t['breakouts'][0].get('price')}")

            fair_values = []
            for key, label in (("pe_median_price", "5Y PE合理價"),
                               ("next_year_fair_price", "明年合理價")):
                fair = _sane_fair_value(v.get(key), price)
                if fair is not None:
                    upside = (fair - price) / price * 100 if price else None
                    fair_values.append(f"{label} {money}{_fmt(fair)}"
                                       + (f"（相對現價 {upside:+.1f}%）" if upside is not None else ""))
            valuation_text = "｜".join(fair_values) or "無可用合理價"
            raw_fairs = [v.get(k) for k in ("pe_median_price", "next_year_fair_price")]
            if any(x is not None for x in raw_fairs) and not fair_values:
                valuation_text += "（來源值未通過合理性檢查）"

            L.append(
                f"- {ticker}: {p.get('shares'):g}股｜幣別 {currency}｜現價 {money}{_fmt(price)}｜成本 {money}{_fmt(avg)}"
                f"｜報酬 {f'{pnl:+.1f}%' if pnl is not None else '—'}"
                f"｜權重 {f'{weight:.1f}%' if weight is not None else '—'}"
                f"｜盤況 {q.get('market_state') or 'UNKNOWN'}｜報價時間 {q.get('as_of') or q.get('last_date') or '—'}"
                f"；{' / '.join(trend_bits)}｜支撐 {money}{_fmt(support)}｜壓力 {money}{_fmt(resistance)}"
                f"；估值日 {v.get('snapshot_date') or '—'}｜{valuation_text}"
            )

        text = "\n".join(L)
        _portfolio_decision_cache = (time.time(), text)
        return text


def _sec_macro_notes() -> str | None:
    """Obsidian 裡我自己寫的總經 / 大盤筆記。"""
    root = str(settings.PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from src.analysis import vault_notes
        notes = vault_notes.macro_notes(days=45, limit=4)
    except Exception:
        return None
    if not notes:
        return None
    L = ["## 我的總經筆記（Obsidian，近 45 天；我自己寫的）"]
    for n in notes:
        L.append(f"- [{n.get('date')}] {n.get('title')}\n  └ {n.get('thesis', '')}")
    return "\n".join(L)


# ══ 主題 / 產業族群 ═══════════════════════════════════════════════════════════
# 「網路安全股為什麼跌」這種問題既沒點名代號、也不是 11 個 SPDR 板塊之一，
# 以前只會拿到指數/總經/市場新聞，模型只能回「資料裡沒有」。族群的成分股其實
# 已經在 stocks 表裡分好組（industries：資安、記憶體、國防航太…），這裡把口語
# 對到那些組名，再撈整組的漲跌排行與新聞。


# ── 選擇權大單（src/options_flow.py）──────────────────────────────────────────

_OPTIONS_FLOW_NOTE = ("> 資料是 CBOE 延遲報價的每口合約當日累計（不是逐筆成交）；買賣方向是收盤成交"
                      "位置推估。標「新倉確認」的是隔日 OI 結算比對過的，可信度最高。")


def _sec_options_flow(ticker: str) -> str | None:
    from src import options_flow as of
    r = of.analyze_ticker(ticker)
    if not r:
        return None
    L = [f"## 選擇權大單（交易日 {r['trade_date']}）", _OPTIONS_FLOW_NOTE,
         f"- 現價 {r['spot']}｜到期 ≥7 天總權利金 {of.fmt_money(r['total_premium'])}"
         f"（call {of.fmt_money(r['call_premium'])}／put {of.fmt_money(r['put_premium'])}）"
         f"｜P/C 量比 {r['pc_volume_ratio']}｜週內到期 {of.fmt_money(r['short_dated_premium'])}"
         f"｜IV30 {r.get('iv30') or '—'}"]
    L.extend(of.render_ticker_md(r, max_lines=8))
    for c in r["flags"][3:10]:
        vo = f"{c['vol_oi']:.1f}" if c["vol_oi"] is not None else "新"
        L.append(f"  - {of.contract_label(c)}｜{c['volume']:,} 口｜{of.fmt_money(c['premium'])}"
                 f"｜量/OI {vo}｜{of.SIDE_ZH[c['side']]}｜Δ {c['delta']}")
    conf = r.get("confirmations") or []
    if conf:
        L.append(f"- 前一交易日（{r.get('confirmations_date')}）大單的 OI 結算：")
        for c in conf[:8]:
            L.append(f"  - {c['label']}｜量 {c['volume']:,}｜OI {c['oi_before']:,}→{c['oi_after']:,}"
                     f"｜{ {'opened': '新倉確認', 'closed': '平倉', 'unclear': '不明'}[c['verdict']] }")
    return "\n".join(L)


def _sec_market_options_flow() -> str | None:
    from src import options_flow as of
    snap = of.load_snapshot()
    if not snap:
        return None
    rows = sorted((r for r in snap["tickers"].values() if r.get("flags")),
                  key=lambda r: -(r.get("flagged_premium") or 0))
    L = [f"## 選擇權大單全掃描（交易日 {snap['trade_date']}，{len(snap['tickers'])} 檔）",
         _OPTIONS_FLOW_NOTE]
    for r in rows[:12]:
        tag = {"holding": "持倉", "watchlist": "觀察", "mimi": "Mimi", "core": "權值"}.get(r.get("source"), "")
        L.append(f"- **{r['ticker']}**（{tag}）{r['insight']['headline']}")
    return "\n".join(L)

@dataclass(frozen=True)
class ThemeDef:
    token: str                  # 拿去比對 industries.name 的字（完全相同優先，否則子字串）
    aliases: tuple[str, ...]    # 問句裡可能的講法（比對時問句已轉小寫）
    query: str                  # Google News 查這個主題用的英文關鍵字


_THEMES: tuple[ThemeDef, ...] = (
    ThemeDef("資安", ("資安", "網路安全", "網安", "資訊安全", "cyber", "零信任", "防火牆"),
             "cybersecurity stocks"),
    ThemeDef("ai半導體", ("ai半導體", "ai 半導體", "ai晶片", "ai 晶片", "算力"), "AI chip stocks"),
    ThemeDef("半導體", ("半導體", "晶片股", "semiconductor", "晶圓"), "semiconductor stocks"),
    ThemeDef("記憶體", ("記憶體", "dram", "nand", "hbm", "儲存股"), "memory chip stocks"),
    ThemeDef("光通訊", ("光通訊", "矽光子", "cpo", "光模組"), "optical networking stocks"),
    ThemeDef("SaaS", ("saas", "軟體股", "雲端股", "software stock"), "software stocks"),
    ThemeDef("國防航太", ("國防", "軍工", "航太", "defense"), "defense stocks"),
    ThemeDef("太空", ("太空", "衛星", "space stock"), "space stocks"),
    ThemeDef("無人機", ("無人機", "drone"), "drone stocks"),
    ThemeDef("機器人", ("機器人", "robot"), "robotics stocks"),
    ThemeDef("液冷", ("液冷", "散熱", "電源", "儲能"), "AI data center power cooling stocks"),
    ThemeDef("加密", ("加密", "幣股", "比特幣", "bitcoin", "crypto", "礦企"), "crypto stocks"),
    ThemeDef("支付", ("支付", "payment", "金流"), "payments stocks"),
    ThemeDef("銀行", ("銀行", "bank"), "bank stocks"),
    ThemeDef("券商", ("券商", "資管", "broker"), "brokerage asset manager stocks"),
    ThemeDef("保險", ("保險", "insurance"), "insurance stocks"),
    ThemeDef("生技", ("生技", "醫藥", "藥廠", "biotech", "pharma"), "biotech pharma stocks"),
    ThemeDef("原油", ("原油", "石油", "油股", "oil stock"), "oil stocks"),
    ThemeDef("原物料", ("原物料", "礦業", "mining"), "mining stocks"),
    ThemeDef("電力", ("電力", "公用事業", "utility", "utilities"), "utility stocks"),
    ThemeDef("REIT", ("reit", "不動產"), "REIT stocks"),
    ThemeDef("旅遊", ("旅遊", "travel"), "travel stocks"),
    ThemeDef("航空郵輪", ("航空", "郵輪", "airline", "cruise"), "airline cruise stocks"),
    ThemeDef("電信媒體", ("電信", "媒體", "telecom"), "telecom media stocks"),
    ThemeDef("零售", ("零售", "retail"), "retail stocks"),
    ThemeDef("食品", ("食品", "消費必需", "staples"), "consumer staples food stocks"),
    ThemeDef("中概", ("中概", "中國股", "china adr"), "China ADR stocks"),
    ThemeDef("大科技", ("大科技", "七巨頭", "mag7", "mag 7", "巨頭"), "Magnificent Seven stocks"),
)

# 組名太籠統、問句裡出現也不代表在問那組
_THEME_NAME_SKIP = {"其他", "傳統", "成長股", "工業", "宏觀 / 事件交易 / 大盤"}
_THEME_MAX_TICKERS = 20
_THEME_TTL = 300                       # 族群報價快取秒數；movers 與 news 兩塊共用一份
_theme_cache: dict[str, tuple[float, list[dict]]] = {}
_theme_lock = threading.Lock()


def _industry_names() -> list[str]:
    db = SessionLocal()
    try:
        return [n for (n,) in db.query(Industry.name).join(Stock).distinct().all()]
    except Exception:
        return []
    finally:
        db.close()


def _match_industries(token: str, names: list[str]) -> list[str]:
    t = token.lower()
    exact = [n for n in names if n.lower() == t]
    return exact or [n for n in names if t in n.lower()]


_OWN_GROUP_WORDS = ("族群", "同族群", "同類股", "類股", "同產業")


def _industry_of(ticker: str) -> str | None:
    db = SessionLocal()
    try:
        row = (db.query(Industry.name).join(Stock)
               .filter(func.upper(Stock.ticker) == ticker.upper()).first())
        return row[0] if row else None
    except Exception:
        return None
    finally:
        db.close()


def detect_themes(question: str, page_ticker: str | None = None) -> list[str]:
    """問句點到哪些產業族群 → industries.name 清單（最多兩組，再多 prompt 就太長）。

    在個股頁只說「族群」沒講名字（「族群今天怎麼了」「這檔在同族群裡算強嗎」），
    指的就是這檔自己所屬的那組。
    """
    q = question.lower()
    names = _industry_names()
    if not names:
        return []
    out: list[str] = []
    for th in _THEMES:
        if any(a in q for a in th.aliases):
            out += [n for n in _match_industries(th.token, names) if n not in out]
    # 別名表沒收、但問句直接寫了組名（例如新加的組）也要認
    for n in names:
        if n not in _THEME_NAME_SKIP and len(n) >= 2 and n.lower() in q and n not in out:
            out.append(n)
    if not out and page_ticker and any(w in q for w in _OWN_GROUP_WORDS):
        if (own := _industry_of(page_ticker)) and own not in _THEME_NAME_SKIP:
            out.append(own)
    return out[:2]


def _theme_query(theme: str) -> str | None:
    for th in _THEMES:
        if th.token.lower() == theme.lower() or th.token.lower() in theme.lower():
            return th.query
    return None


def _daily_closes(symbol: str):
    """近三個月日收盤；跟 _last_two_closes 同樣 chart API 優先、yfinance 後備。"""
    from .chart import _fetch_yahoo_chart_df
    import yfinance as yf

    for fetch in (lambda: _fetch_yahoo_chart_df(symbol, "3m", "1d"),
                  lambda: yf.Ticker(symbol).history(period="3mo", auto_adjust=True)):
        try:
            df = fetch()
        except Exception:
            continue
        if df is None or df.empty:
            continue
        closes = df["Close"].dropna().astype(float)
        if len(closes):
            return closes
    return None


def _chg(closes, back: int) -> float | None:
    if closes is None or len(closes) <= back:
        return None
    base = float(closes.iloc[-1 - back])
    return (float(closes.iloc[-1]) - base) / base * 100 if base else None


def _theme_rows(theme: str) -> list[dict]:
    """族群成分股的價格與 1日/5日/1月 漲跌，照今日漲跌由弱到強排。"""
    with _theme_lock:        # 同一題的 movers / news 兩塊平行跑，鎖住讓第二塊直接吃快取
        hit = _theme_cache.get(theme)
        if hit and time.time() - hit[0] < _THEME_TTL:
            return hit[1]

        db = SessionLocal()
        try:
            members = (db.query(Stock.ticker, Stock.company_name).join(Industry)
                       .filter(Industry.name == theme).order_by(Stock.ticker).all())
        finally:
            db.close()
        members = members[:_THEME_MAX_TICKERS]
        if not members:
            return []

        with ThreadPoolExecutor(max_workers=8) as ex:
            series = list(ex.map(_daily_closes, [t for t, _ in members]))
        rows = []
        for (t, name), c in zip(members, series):
            rows.append({
                "ticker": t, "name": name,
                "price": float(c.iloc[-1]) if c is not None and len(c) else None,
                "d1": _chg(c, 1), "d5": _chg(c, 5), "m1": _chg(c, 21),
            })
        rows.sort(key=lambda r: (r["d1"] is None, r["d1"] if r["d1"] is not None else 0))
        _theme_cache[theme] = (time.time(), rows)
        return rows


def _pct(v: float | None) -> str:
    return f"{v:+.2f}%" if v is not None else "—"


def _sec_theme_movers(theme: str) -> str | None:
    rows = _theme_rows(theme)
    quoted = [r for r in rows if r["price"] is not None]
    if not quoted:
        return None
    try:
        from .earnings_notes import _positions
        pos = _positions()
    except Exception:
        pos = {}

    d1s = sorted(r["d1"] for r in quoted if r["d1"] is not None)
    median = d1s[len(d1s) // 2] if d1s else None
    down = sum(1 for v in d1s if v < 0)
    spy = _daily_closes("SPY")
    L = [f"## {theme} 族群漲跌（我 stocks 表裡的分組，{len(quoted)} 檔，依今日漲跌由弱到強）",
         f"- 族群今日中位數 {_pct(median)}｜下跌 {down} 檔 / 上漲 {len(d1s) - down} 檔"
         f"｜同期 SPY 今日 {_pct(_chg(spy, 1))}、5日 {_pct(_chg(spy, 5))}、1月 {_pct(_chg(spy, 21))}"]
    for r in quoted:
        p = pos.get(r["ticker"].upper())
        mine = f"｜我持有 {p['shares']:g} 股（均價 ${p['avg_cost']}）" if p else ""
        L.append(f"- {r['ticker']}{' ' + r['name'] if r['name'] else ''}: ${r['price']:.2f}"
                 f"｜今日 {_pct(r['d1'])}｜5日 {_pct(r['d5'])}｜1月 {_pct(r['m1'])}{mine}")
    missing = [r["ticker"] for r in rows if r["price"] is None]
    if missing:
        L.append(f"- 取不到報價：{', '.join(missing)}")
    return "\n".join(L)


def _sec_theme_news(theme: str) -> str | None:
    """主題新聞：族群層級一次 + 跌最多的三檔各一次（Google News）。"""
    from .news import _fetch_news

    queries: list[tuple[str, str, int]] = []
    if q := _theme_query(theme):
        queries.append((f"{theme}（{q}）", q, 8))
    for r in [r for r in _theme_rows(theme) if r["d1"] is not None][:3]:
        queries.append((f"{r['ticker']}（今日 {_pct(r['d1'])}）", f"{r['ticker']} stock", 4))
    if not queries:
        return None

    def fetch(item):
        try:
            return _fetch_news(item[1], limit=item[2])
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(fetch, queries))
    L = [f"## {theme} 族群新聞（Google News）"]
    n = 0
    for (label, _, _), news in zip(queries, results):
        if not news:
            continue
        L.append(f"### {label}")
        for it in news:
            n += 1
            meta = " · ".join(x for x in [it.get("source"), (it.get("published_at") or "")[:10]] if x)
            L.append(f"- [新聞{n}] {it['title']}" + (f"（{meta}）" if meta else ""))
    return "\n".join(L) if n else None


# ══ 區塊登記表 ═════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class SectionDef:
    key: str
    label: str
    keywords: tuple[str, ...]
    build: Callable[..., str | None]   # scope=stock 吃 ticker；theme 吃產業名；market 不吃參數
    topic: str                          # 歸到哪個主題（問答紀錄頁的分類）
    scope: str = "stock"                # stock（逐檔）| market（大盤共用）| theme（逐族群）
    default: bool = False               # 問題沒點到任何區塊時要不要帶


# 給前端的 context manifest。這不是裝飾性文案：使用者要能在送出前知道 LLM
# 究竟「可以讀什麼」，也要分清楚資料來源與更新節奏。builder 仍是唯一真實來源，
# 這張表只描述能力，不在這裡重複資料抓取邏輯。
_SECTION_META: dict[str, dict[str, str]] = {
    "quote": {"description": "個股、SPY、QQQ、VIX 盤中價格、前收、即時漲跌與市場狀態", "freshness": "每次提問重抓盤中快照", "source": "Yahoo Finance chart"},
    "technical": {"description": "均線、RSI、MACD、KD、量能、波動、支撐壓力與趨勢評級", "freshness": "近一年日線", "source": "價格與技術指標"},
    "valuation": {"description": "EPS 推估、合理價、歷史 PE 與目前估值偏離", "freshness": "最新資料快照", "source": "Stock Radar DB"},
    "pe_history": {"description": "歷史本益比區間與目前所在分位", "freshness": "最新資料快照", "source": "Stock Radar DB"},
    "dcf": {"description": "現金流折現假設、內在價值與敏感度", "freshness": "最新模型", "source": "DCF 模型"},
    "financials": {"description": "損益表、資產負債表、現金流與成長率", "freshness": "最新季／年報", "source": "財報資料庫"},
    "segments": {"description": "產品、業務與地區營收拆分", "freshness": "最新揭露期間", "source": "公司分部資料"},
    "peers": {"description": "同業估值、獲利能力、成長與排名", "freshness": "最新資料快照", "source": "同業比較引擎"},
    "news": {"description": "個股近期新聞標題、來源與時間", "freshness": "即時查詢", "source": "Google News"},
    "earnings_notes": {"description": "法說重點、管理層指引與財報觀察", "freshness": "最新筆記", "source": "財報筆記"},
    "my_notes": {"description": "你在 Obsidian 寫下的投資論點與觀察", "freshness": "近 180 天", "source": "Obsidian"},
    "position": {"description": "這檔的股數、平均成本與部位資訊", "freshness": "目前持倉檔", "source": "Portfolio"},
    "market_quote": {"description": "主要指數與 VIX 的盤中價格、前收、即時漲跌與報價時間", "freshness": "每次提問重抓盤中快照", "source": "Yahoo Finance chart"},
    "macro": {"description": "殖利率曲線、美元、原油、黃金與總經狀態", "freshness": "最新市場資料", "source": "總經資料源"},
    "sector_rs": {"description": "美股板塊漲跌、相對強弱與輪動排序", "freshness": "最新交易日", "source": "Sector ETF"},
    "sector_exposure": {"description": "你的組合在各板塊的集中度與曝險", "freshness": "目前持倉檔", "source": "Portfolio"},
    "market_news": {"description": "影響市場的最新頭條與事件", "freshness": "即時查詢", "source": "Google News"},
    "my_portfolio": {"description": "全部持股、股數、均價與成本口徑", "freshness": "目前持倉檔", "source": "Portfolio"},
    "portfolio_decisions": {"description": "全部持倉逐檔的現價、成本、權重、技術點位與估值，可比較加減碼優先序", "freshness": "行情 5 分鐘快取／估值最新快照", "source": "Portfolio＋技術指標＋Stock Radar DB"},
    "options_flow": {"description": "這檔的選擇權大單、多空權利金、集中的到期日，以及前一日大單的 OI 新倉確認", "freshness": "CBOE 延遲 15 分鐘，10 分鐘快取", "source": "CBOE delayed quotes"},
    "market_options_flow": {"description": "持倉＋觀察名單＋權值股的選擇權大單排行", "freshness": "每日盤後快照（台北 05:15）", "source": "CBOE delayed quotes"},
    "macro_notes": {"description": "你自己寫的總經判斷與市場筆記", "freshness": "近 45 天", "source": "Obsidian"},
    "theme_movers": {"description": "指定族群成分股的 1 日、5 日、1 月強弱排行", "freshness": "5 分鐘快取", "source": "產業分組＋行情"},
    "theme_news": {"description": "指定族群與領跌／領漲個股的近期新聞", "freshness": "即時查詢", "source": "Google News"},
}


STOCK_SECTIONS: tuple[SectionDef, ...] = (
    SectionDef("quote", "即時報價", (), _sec_quote, "行情", default=True),
    SectionDef(
        "technical", "技術面", (
            "技術", "均線", "ma", "rsi", "macd", "kd", "布林", "支撐", "壓力", "壓力位",
            "突破", "跌破", "量能", "成交量", "型態", "趨勢", "動能", "超買", "超賣",
            "波動", "beta", "回檔", "斐波", "atr", "adx", "訊號", "買點", "賣點",
            "進場", "出場", "停損", "區間", "背離",
        ), _sec_technical, "技術面", default=True,
    ),
    SectionDef(
        "valuation", "估值", (
            "估值", "合理價", "貴", "便宜", "pe", "本益比", "目標價", "eps", "溢價", "折價",
            "值不值", "多少錢", "評價",
        ), _sec_valuation, "估值", default=True,
    ),
    SectionDef("pe_history", "PE 歷史", ("pe", "本益比", "歷史區間", "估值區間", "評價區間"),
               _sec_pe_history, "估值"),
    SectionDef("dcf", "DCF", ("dcf", "現金流折現", "內在價值", "wacc", "折現"), _sec_dcf, "估值"),
    SectionDef(
        "financials", "三大財報", (
            "財報", "營收", "毛利", "毛利率", "營益", "營業利益", "淨利", "獲利", "利潤率",
            "現金流", "自由現金流", "fcf", "資產", "負債", "存貨", "應收", "股東權益",
            "資本支出", "capex", "折舊", "eps", "roe", "roa", "利息", "稅",
            "損益表", "資產負債表", "現金流量表", "季報", "年報", "yoy", "qoq", "成長",
        ), _sec_financials, "財報",
    ),
    SectionDef("segments", "分部門", ("部門", "分部", "segment", "產品線", "業務線", "地區", "營收結構"),
               _sec_segments, "財報"),
    SectionDef("peers", "同業比較", ("同業", "競爭", "對手", "peer", "產業", "比較", "相對", "誰比較"),
               _sec_peers, "估值"),
    SectionDef("news", "新聞", ("新聞", "消息", "事件", "催化", "利多", "利空", "為什麼跌", "為什麼漲"),
               _sec_news, "新聞"),
    SectionDef("earnings_notes", "財報筆記", ("財報筆記", "筆記", "法說", "逐字稿", "電話會議", "guidance", "指引", "展望"),
               _sec_earnings_notes, "財報"),
    SectionDef("my_notes", "我的論點", ("我的", "論點", "當初", "之前", "看法", "觀點", "我寫"),
               _sec_my_notes, "我的觀點", default=True),
    SectionDef("position", "我的持倉", ("持倉", "部位", "成本", "加碼", "減碼", "賣掉", "抱", "套牢", "獲利了結"),
               _sec_position, "我的觀點", default=True),
    SectionDef("options_flow", "選擇權大單", ("選擇權", "期權", "大單", "權利金", "未平倉", "put", "call", "聰明錢", "主力", "smart money", "options", "異常交易"),
               _sec_options_flow, "籌碼"),
)

MARKET_SECTIONS: tuple[SectionDef, ...] = (
    SectionDef("market_options_flow", "選擇權大單排行", ("選擇權", "期權", "大單", "權利金", "未平倉", "put", "call", "聰明錢", "主力", "smart money", "options", "異常交易"),
               _sec_market_options_flow, "籌碼", scope="market"),
    SectionDef("market_quote", "指數快照", ("大盤", "指數", "spy", "qqq", "nasdaq", "標普", "道瓊",
                                            "羅素", "vix", "恐慌", "市場"),
               _sec_market_quote, "大盤", scope="market", default=True),
    SectionDef("macro", "總經指標", ("總經", "經濟", "利率", "殖利率", "公債", "聯準會", "fed", "升息",
                                     "降息", "通膨", "cpi", "匯率", "美元", "油價", "黃金", "曲線",
                                     "倒掛", "景氣", "衰退"),
               _sec_macro, "總經", scope="market", default=True),
    SectionDef("sector_rs", "板塊強弱", ("板塊", "類股", "族群", "sector", "輪動", "強勢", "弱勢", "rs", "相對強弱",
                                         "科技股", "金融股", "能源", "醫療", "防禦"),
               _sec_sector_rs, "大盤", scope="market"),
    SectionDef("sector_exposure", "我的板塊曝險", ("曝險", "集中", "分散", "壓太多", "配置", "權重", "組合"),
               _sec_sector_exposure, "我的觀點", scope="market"),
    SectionDef("market_news", "市場新聞", ("新聞", "消息", "今天發生", "昨天發生", "事件", "頭條", "為什麼跌", "為什麼漲"),
               _sec_market_news, "新聞", scope="market", default=True),
    SectionDef("my_portfolio", "我的持倉組合", ("我的持倉", "我的部位", "組合", "整體部位", "全部持股",
                                                "資產配置", "曝險", "風險"),
               _sec_my_portfolio, "我的觀點", scope="market"),
    SectionDef("portfolio_decisions", "持倉決策資料", (
        "我的部位", "我的持倉", "整體部位", "全部持股", "投資組合", "組合該調整",
        "調整部位", "配置建議", "部位分析", "持倉裡", "持倉中",
    ), _sec_portfolio_decisions, "我的觀點", scope="market"),
    SectionDef("macro_notes", "我的總經筆記", ("我的", "筆記", "觀點", "看法", "當初", "之前"),
               _sec_macro_notes, "我的觀點", scope="market"),
)

# 族群區塊不靠關鍵字觸發：detect_themes 認出族群就兩塊一起帶（問族群幾乎都是在問「誰跌、為什麼」）
THEME_SECTIONS: tuple[SectionDef, ...] = (
    SectionDef("theme_movers", "族群漲跌", (), _sec_theme_movers, "大盤", scope="theme"),
    SectionDef("theme_news", "族群新聞", (), _sec_theme_news, "新聞", scope="theme"),
)

SECTIONS: tuple[SectionDef, ...] = STOCK_SECTIONS + MARKET_SECTIONS + THEME_SECTIONS
_BY_KEY = {s.key: s for s in SECTIONS}

MARKET = "MARKET"          # 沒有個股範圍時的 session scope 標記


# ══ 問題 → 範圍與資料區塊 ═══════════════════════════════════════════════════════

# 看起來像代號、其實不是的常見大寫詞。DB 比對已經擋掉大部分，這些是真的有同名
# 股票、但在問句裡幾乎都不是在講那檔的（ON=ON Semi、IT=Gartner、ALL=Allstate…）。
_NOT_TICKERS = {
    "AI", "IT", "ON", "ALL", "IS", "AT", "BE", "BY", "GO", "SO", "OR", "AN", "AS", "AM",
    "PE", "PS", "PB", "EPS", "ROE", "ROA", "ROI", "DCF", "FCF", "EV", "CEO", "CFO", "IPO",
    "GDP", "CPI", "PPI", "PMI", "FED", "ETF", "USD", "TWD", "YOY", "QOQ", "RSI", "MACD",
    "KD", "MA", "ADX", "ATR", "VIX", "US", "TW", "Q1", "Q2", "Q3", "Q4", "FY", "AND", "THE",
}
# 不用 \b：Python 的 \b 把中文字也當成字元，「對比amd」「NVDA跟AMD」這種中英緊貼的
# 寫法會整個抓不到代號。改成「前後不是英數」就好。
_CAND_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,5}(?:\.[A-Za-z]{2})?)(?![A-Za-z0-9])")


def resolve_tickers(question: str, page_ticker: str | None) -> list[str]:
    """問題裡點名了哪些股票。

    「NVDA 跟 AMD 誰便宜」要能同時撈兩檔的資料，所以代號從問句裡抽，再拿 DB 的
    stocks 表驗證 —— 純靠正則會把「PE」「CEO」當成股票，靠 DB 驗證就只剩真的
    有在追蹤的標的。頁面上那檔永遠排第一（問題沒點名時它就是唯一範圍）。
    """
    cands: list[str] = []
    for raw in _CAND_RE.findall(question):
        t = raw.upper()
        # 小寫寫法（nvda）也認，但太短的小寫詞（is、on）不認，免得誤判
        if t in _NOT_TICKERS or (raw.islower() and len(raw) < 3):
            continue
        if t not in cands:
            cands.append(t)
    known: list[str] = []
    if cands:
        db = SessionLocal()
        try:
            rows = db.query(Stock.ticker).filter(func.upper(Stock.ticker).in_(cands)).all()
            found = {r[0].upper() for r in rows}
            known = [c for c in cands if c in found]
        except Exception:
            known = []
        finally:
            db.close()

    out = [page_ticker.upper()] if page_ticker and page_ticker != MARKET else []
    for t in known:
        if t not in out:
            out.append(t)
    return out[:4]          # 四檔已經是一個很長的 prompt 了


def _kw_hit(keyword: str, q: str) -> bool:
    """關鍵字命中。英數短詞要有字母邊界 —— 不然 ma 會吃到 market、pe 吃到 peer、
    rs 吃到 rsi、fed 吃到 feed。中文照舊子字串比對。"""
    if keyword.isascii() and keyword.replace(" ", "").isalnum():
        return re.search(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])", q) is not None
    return keyword in q


# 問句的「主詞」是大盤 / 總經 / 族群的講法。刻意不拿區塊關鍵字表來判斷：那張表裡
# 「支撐」「為什麼跌」「新聞」兩邊都能用，主詞得看這些不會拿來講單一個股的詞。
_MARKET_SUBJECTS = (
    "大盤", "指數", "市場", "美股", "台股", "股市", "總經", "經濟", "景氣", "衰退",
    "利率", "殖利率", "公債", "美債", "聯準會", "fed", "fomc", "升息", "降息", "通膨",
    "cpi", "ppi", "pce", "非農", "就業", "失業", "gdp", "匯率", "美元", "油價", "黃金",
    "vix", "恐慌", "spy", "qqq", "nasdaq", "那斯達克", "標普", "s&p", "道瓊", "羅素",
    "板塊", "類股", "族群", "輪動", "資金流", "風險偏好", "關稅", "地緣", "選舉",
    "market", "macro", "economy", "sector", "index",
)
# 含大盤字眼、其實在講個股的詞（毛利率裡有「利率」、黃金交叉裡有「黃金」…），比對主詞前先拿掉
_NOT_MARKET_RE = re.compile(r"毛利率|淨利率|營利率|營益率|黃金交叉|死亡交叉|護城河|市場份額|市占|市值")
# 把話題拉回這檔的講法（代號本身另外判斷）
# 「公司」「個股」在大盤問句裡多半是泛指（「哪些公司受惠於降息」），不算
_STOCK_REFS = ("這檔", "這支", "這隻", "這家", "這間", "該股", "我的部位", "我的成本")
_IT_RE = re.compile(r"(?<!其)它")      # 「它」要是代名詞，不是「其它」


def classify_intent(question: str, page_ticker: str | None, named: list[str],
                    themes: list[str]) -> str:
    """個股頁上的問題在問誰：stock（這檔）| market（大盤/總經/族群）| both。

    沒有大盤主詞 → stock（跟以前一樣）。有大盤主詞時，要有把話題拉回這檔的講法
    （點名代號、「這檔」「它」…）才算 both，否則就是單純在個股頁問大盤。
    """
    if not page_ticker:
        return "market"
    q = question.lower()
    bare = _NOT_MARKET_RE.sub(" ", q)
    market = bool(themes) or any(_kw_hit(w, bare) for w in _MARKET_SUBJECTS)
    if not market:
        return "stock"
    about_page = (page_ticker.upper() in named or any(w in q for w in _STOCK_REFS)
                  or _IT_RE.search(q) is not None)
    return "both" if about_page else "market"


def route_sections(question: str, has_ticker: bool,
                   market_context: bool = False) -> tuple[list[str], list[str]]:
    """問題 → (逐檔要撈的區塊, 大盤要撈的區塊)。

    兩張表各自比對：問個股也可能要大盤背景（「這檔在現在的利率環境下…」），
    問大盤也可能點到個股。都沒命中時，有標的就用個股預設組、沒標的就用大盤預設組。
    market_context：有標的、但問題的主詞也包含大盤（classify_intent = both），
    大盤預設組照樣帶上，不然「Fed 降息對這檔影響」只撈得到殖利率一塊。
    """
    q = question.lower()

    def hits(table, text):
        return [s.key for s in table if s.keywords and any(_kw_hit(k, text) for k in s.keywords)]

    stock_keys = hits(STOCK_SECTIONS, q) if has_ticker else []
    market_keys = hits(MARKET_SECTIONS, _NOT_MARKET_RE.sub(" ", q))   # 毛利率不是在問利率

    if has_ticker and not stock_keys:
        stock_keys = [s.key for s in STOCK_SECTIONS if s.default]
    if not has_ticker or market_context:
        # 大盤範圍的預設組（指數 / 總經 / 市場新聞）一律帶上，不是只在沒命中時才帶：
        # 問「今天大盤怎樣」只回指數漲跌是沒用的，得知道今天發生什麼、利率在哪。
        # 逐檔區塊沒這樣做 —— 那邊每一塊都是一次外部抓取，帶多了就慢。
        defaults = [s.key for s in MARKET_SECTIONS if s.default]
        market_keys = defaults + [k for k in market_keys if k not in defaults]

    if has_ticker:
        stock_keys = ["quote"] + [k for k in stock_keys if k != "quote"]
    else:
        market_keys = ["market_quote"] + [k for k in market_keys if k != "market_quote"]
    return stock_keys, market_keys


def plan_sections(question: str, has_ticker: bool, intent: str,
                  page_context: dict[str, str]) -> tuple[list[str], list[str], str]:
    """讓小模型依問題挑 context；規則路由只在 planner 不可用時接手。

    頁面只是一個弱提示，不能限制資料範圍。planner 永遠看得到完整 stock / market
    manifest，因此可以為個股題補總經，也可以在市場題中主動加入持倉與個人筆記。
    """
    fallback = lambda: (*route_sections(
        question, has_ticker, market_context=intent != "stock"
    ), "fallback")
    if _guard.blocked_until():
        return fallback()

    capabilities = [
        {
            "key": s.key,
            "scope": s.scope,
            "label": s.label,
            "description": _SECTION_META.get(s.key, {}).get("description", ""),
        }
        for s in STOCK_SECTIONS + MARKET_SECTIONS
    ]
    prompt = f"""你是 Stock Radar 的 context planner。只規劃資料，不回答投資問題。
根據使用者問題，從 manifest 選出足以產生完整、有依據答案的資料區塊。

規則：
- 頁面是弱提示，不得因為使用者在哪個頁面就限制資料。
- 可以同時選個股與大盤資料；涉及持倉、成本、我的看法時要選個人資料。
- 問整體持倉的加碼、減碼、點位、估值或操作優先序時，必選 portfolio_decisions；
  它已包含全持倉逐檔技術面與估值，不需要單一 ticker。
- 不要只選最表面的單一區塊；需要比較、因果或決策時補齊交叉驗證資料。
- stock scope 只有在問題有個股標的時可選；market scope 隨時可選。
- 每個 scope 最多 10 個。只輸出 JSON，不要 markdown。

問題：{question}
有個股標的：{has_ticker}
已判斷意圖：{intent}
目前頁面（僅輔助）：{page_context['label']}
manifest：{json.dumps(capabilities, ensure_ascii=False)}

格式：{{"stock":["key"],"market":["key"],"reason":"一句短理由"}}"""
    cmd = [
        "claude", "-p", prompt, "--output-format", "json", "--model", "haiku",
        # 精簡旗標：不帶工具／MCP／skills／CLAUDE.md（固定前綴 ~55.8k → 幾百 token）
        *_guard.oneshot_args("你是 Stock Radar 的 context planner。只輸出要求的 JSON。"),
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30,
            cwd=str(settings.PROJECT_ROOT), check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return fallback()
        envelope = json.loads(proc.stdout)
        raw = envelope.get("result", "") if isinstance(envelope, dict) else ""
        if isinstance(raw, dict):
            choice = raw
        else:
            text = str(raw).strip()
            choice = json.loads(text[text.find("{"):text.rfind("}") + 1])
        stock_allowed = {s.key for s in STOCK_SECTIONS}
        market_allowed = {s.key for s in MARKET_SECTIONS}
        stock_keys = [k for k in choice.get("stock", []) if has_ticker and k in stock_allowed][:10]
        market_keys = [k for k in choice.get("market", []) if k in market_allowed][:10]
        if has_ticker and stock_keys and "quote" not in stock_keys:
            stock_keys.insert(0, "quote")
        if (not has_ticker or market_keys or intent != "stock") and "market_quote" not in market_keys:
            market_keys.insert(0, "market_quote")
        if not stock_keys and not market_keys:
            return fallback()
        return stock_keys, market_keys, "ai"
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError):
        return fallback()


def gather(scoped_keys: list[str]) -> dict[str, str]:
    """平行撈區塊。key 是 `TICKER:key`（逐檔）或 `*:key`（大盤），回傳同樣的 key。

    單一區塊掛掉不影響其他 —— 少一段總比整個問答 500 好。
    """
    out: dict[str, str] = {}
    if not scoped_keys:
        return out

    def one(scoped: str) -> tuple[str, str | None]:
        owner, key = scoped.split(":", 1)
        try:
            sec = _BY_KEY[key]
            return scoped, (sec.build() if sec.scope == "market" else sec.build(owner))
        except Exception:
            return scoped, None

    with ThreadPoolExecutor(max_workers=min(8, len(scoped_keys))) as ex:
        for key, text in ex.map(one, scoped_keys):
            if text:
                out[key] = text
    return out


def _key_of(scoped: str) -> str:
    return scoped.split(":", 1)[1]


def _label_of(scoped: str) -> str:
    owner, key = scoped.split(":", 1)
    label = _BY_KEY[key].label if key in _BY_KEY else key
    return label if owner == "*" else f"{owner} {label}"


def _reference_records(blocks: dict[str, str]) -> list[dict]:
    """把實際送進 LLM 的區塊轉成可顯示、可核對的 references；不是讓模型自報來源。"""
    refs = []
    for idx, (scoped, content) in enumerate(blocks.items(), 1):
        owner, key = scoped.split(":", 1)
        meta = _SECTION_META.get(key, {})
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        dates = re.findall(r"20\d{2}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2})?)?", content)
        refs.append({
            "id": f"R{idx}",
            "scoped_key": scoped,
            "label": _label_of(scoped),
            "owner": "大盤 / 共用" if owner == "*" else owner,
            "source": meta.get("source", "Stock Radar"),
            "freshness": meta.get("freshness", ""),
            "as_of": dates[0] if dates else None,
            # UI 顯示的是實際 context 摘要，不是模型事後改寫；限制長度避免 SSE 事件過大。
            "excerpt": "\n".join(lines[:10])[:1800],
        })
    return refs


_PAGE_LABELS = {
    "financials": ("三大財報", "使用者正在檢視損益表、資產負債表或現金流量表"),
    "statistics": ("關鍵統計", "使用者正在檢視公司的關鍵統計數據"),
    "ratios": ("財務比率", "使用者正在檢視獲利、效率、流動性與槓桿比率"),
    "forecast": ("分析師預估", "使用者正在檢視營收與 EPS 預估"),
    "dcf": ("DCF 模型", "使用者正在檢視內在價值與敏感度假設"),
    "pe": ("PE 歷史", "使用者正在檢視歷史本益比區間"),
    "options": ("選擇權", "使用者正在檢視選擇權市場資料"),
    "peers": ("同業比較", "使用者正在比較同產業公司"),
    "segments": ("分部門", "使用者正在檢視產品、業務或地區營收拆分"),
    "earnings-notes": ("財報筆記", "使用者正在檢視法說與財報筆記"),
    "ai": ("AI 分析", "使用者正在檢視既有的決策摘要"),
}


def _page_context(path: str | None, ticker: str | None) -> dict[str, str]:
    """把前端路由轉成可控、不可注入的頁面語境；不把原始 path 直接塞進 prompt。"""
    clean = (path or "").split("?", 1)[0].strip()[:160]
    if ticker:
        parts = [p for p in clean.split("/") if p]
        section = parts[2] if len(parts) > 2 and parts[0] == "stock" else "overview"
        label, hint = _PAGE_LABELS.get(
            section, ("個股總覽", "使用者正在檢視這檔股票的總覽與行情")
        )
        return {"path": clean or f"/stock/{ticker}", "label": f"{ticker} · {label}", "hint": hint}

    market_pages = {
        "/macro": ("總經儀表板", "使用者正在檢視利率、美元與總經環境"),
        "/sectors": ("板塊強弱", "使用者正在檢視市場板塊輪動"),
        "/portfolios": ("投資組合", "使用者正在檢視自己的整體持倉"),
        "/war-room": ("市場戰情室", "使用者正在檢視今日市場摘要與新聞"),
        "/review": ("盤後復盤", "使用者正在檢視盤後結論與機會掃描"),
        "/watchlists": ("觀察清單", "使用者正在檢視追蹤標的"),
        "/signals": ("訊號清單", "使用者正在檢視技術與事件訊號"),
        "/earnings": ("財報日曆", "使用者正在檢視近期財報事件"),
    }
    label, hint = market_pages.get(clean, ("市場總覽", "使用者正在檢視 Stock Radar 的市場資訊"))
    return {"path": clean or "/", "label": label, "hint": hint}


# ══ Prompt ════════════════════════════════════════════════════════════════════

_RULES = """你是 Arthur 的投資研究助理，在 stock-radar 裡回答問題。範圍可能是單一個股、
幾檔股票的比較，或整個大盤與總經。

規則：
1. 只根據下面提供的資料回答。資料裡沒有的數字**絕對不要編**——沒有就直說「這裡沒有這項資料」，
   並指出該去哪找（例如「三大財報要先跑 scripts/earnings/fetch_financials.py」）。
2. 每個數字都要帶單位與期間（例如「FY2025 毛利率 46.2%」而不是「毛利率 46」）。
3. 先給結論，再給依據。用繁體中文、條列為主；一般問題約 600 字內，完整組合操作可到 1200 字。
4. 比較多檔時要直接給排序或勝負，不要每檔各講一段就結束。
5. 提到我自己的筆記／論點／持倉時要標明那是我的，並且明講現在的數據跟當初的判斷是否一致。
6. 不要重述整段資料，我看得到頁面；只講能回答問題的那部分。
7. 結尾用一行「依據：」列出你用到的資料區塊名稱。
8. 不要使用任何工具或讀取檔案，直接根據提供的資料回答。
9. 問某個族群／類股為什麼漲跌時：先點名動最大的幾檔與幅度、族群中位數對比 SPY（是族群自己的事還是大盤拖累），
   再用新聞標題歸納原因；新聞看不出原因就直說，不要把無關新聞硬湊成理由。
10. 所有來源先對齊日期：盤中行情以「報價時間／市場狀態」為準，日線技術指標以最近完成交易日為準，
    估值以「快照日」為準，新聞只能解釋其標示日期的事件。
    若日期不同或內容矛盾，明確指出時間差，不能自行挑一個版本，也不能用舊新聞描述最新一個交易日。
11. 問加減碼或組合調整時，必須輸出「減碼優先／續抱觀察／加碼候選」排序；每個動作都要同時引用
    部位權重、技術條件（支撐/壓力/均線至少一項）與估值。資料足夠時給分批觸發條件，不要只叫使用者去別頁查看。
12. 不把新聞直接當買賣訊號，不把成本權重誤稱市值權重；清楚區分資料事實、你的推論與仍缺少的欄位。
13. 重要事實與每個操作建議後面要引用提供的 Reference ID，例如 [R2]。回答末尾固定輸出：
    「判斷依據」：用 3–6 點寫出可核對的「資料事實 → 解讀 → 操作條件」；
    「References」：列出實際引用的 [R#] 與名稱。這是決策依據摘要，不要聲稱展示內部思維鏈。"""


def _build_prompt(tickers: list[str], themes: list[str], question: str, blocks: dict[str, str],
                  missing: list[str], first_turn: bool, page_ticker: str | None = None,
                  intent: str = "stock", page_context: dict[str, str] | None = None,
                  references: list[dict] | None = None) -> str:
    now = datetime.now(TAIPEI_TZ).strftime("%Y-%m-%d %H:%M 台北時間")
    scope = "、".join(tickers) if tickers else "大盤 / 總經（不限單一個股）"
    if themes:
        scope += f"；族群：{'、'.join(themes)}"
    if page_ticker and intent == "market":
        scope += f"（我人在 {page_ticker} 的頁面上，但這題問的是大盤，直接回答大盤，不必硬扯到 {page_ticker}）"
    elif page_ticker and intent == "both":
        scope += f"（這題同時問大盤與 {page_ticker}：先講大盤/總經面，再落到對 {page_ticker} 的具體影響）"
    L: list[str] = []
    if first_turn:
        # _RULES 改放 system prompt（_stream_claude），每段對話都一樣 → 前綴可吃快取
        L += [f"# 這次的範圍：{scope}", f"資料時間：{now}", ""]
    else:
        # 追問時別讓模型去描述「這輪收到了什麼資料」—— 使用者要的是答案，
        # 不是我們送了什麼進去的說明（實測它真的會拿這件事當回答開頭）
        L += [f"（追問，範圍 {scope}，資料時間 {now}。先前給過的資料與規則仍然有效；"
              "下面若有區塊，是這次才補上的。直接回答問題，不要說明你收到哪些資料。）", ""]

    if page_context:
        L += [f"# 使用者目前頁面：{page_context['label']}",
              page_context["hint"] + "。這只是操作語境，不代表你能看到頁面上未提供的數字。", ""]

    ref_ids = {r["scoped_key"]: r["id"] for r in (references or [])}

    def add_block(scoped: str) -> None:
        rid = ref_ids.get(scoped)
        if rid:
            meta = _SECTION_META.get(_key_of(scoped), {})
            L.append(f"### Reference [{rid}]｜{_label_of(scoped)}｜來源 {meta.get('source', 'Stock Radar')}")
        L.extend([blocks[scoped], ""])

    # 逐檔的資料照 ticker 分段，多檔時標題分隔 —— 不然模型會把兩家的數字混在一起
    for t in tickers:
        mine = [k for k in blocks if k.startswith(f"{t}:")]
        if not mine:
            continue
        if len(tickers) > 1:
            L.append(f"# ══ {t} ══")
        for s in SECTIONS:
            k = f"{t}:{s.key}"
            if k in blocks:
                add_block(k)

    for th in themes:
        if not any(k.startswith(f"{th}:") for k in blocks):
            continue
        L.append(f"# ══ {th} 族群 ══")
        for s in THEME_SECTIONS:
            k = f"{th}:{s.key}"
            if k in blocks:
                add_block(k)

    market = [k for k in blocks if k.startswith("*:")]
    if market:
        if tickers or themes:
            L.append("# ══ 大盤 / 總經背景 ══")
        for s in SECTIONS:
            k = f"*:{s.key}"
            if k in blocks:
                add_block(k)

    if missing:
        L.append("## 沒有資料的區塊")
        L.append("- " + "、".join(_label_of(k) for k in missing)
                 + "（這幾項目前沒有資料，回答時要說明，不要臆測）")
        L.append("")
    L.append("---")
    L.append(f"我的問題：{question}")
    return "\n".join(L)


# ══ claude 串流 ═══════════════════════════════════════════════════════════════

def _stream_claude(prompt: str, resume_id: str | None = None) -> Iterator[tuple[str, object]]:
    """跑 claude -p，逐字吐出。yield ("delta", str) / ("done", dict) / ("error", str)。

    不走 claude_guard.run（那支是阻塞式、一次回完），但共用它的額度 state：
    第一行 rate_limit_event 一樣 record 進去，撞牆一樣照它的判準中止。
    """
    if until := _guard.blocked_until():
        reset = datetime.fromtimestamp(until, TAIPEI_TZ).strftime("%H:%M")
        yield "error", f"claude 額度用罄，{reset} 才恢復（依全系統共用 state 判定）"
        return

    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--include-partial-messages", "--model", _MODEL,
           # 規則第 8 條本來就是「不要用任何工具」→ 直接不載工具；_RULES 當 system prompt。
           # persist=True：續問要 --resume。
           *_guard.oneshot_args(_RULES, persist=True)]
    if resume_id:
        cmd += ["--resume", resume_id]

    started = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, text=True, bufsize=1,
                                cwd=str(settings.PROJECT_ROOT))
    except FileNotFoundError:
        yield "error", "找不到 claude CLI，請確認已安裝並在 PATH 中"
        return

    session_id, cost, got_text, hit_limit = None, None, False, None
    try:
        for line in proc.stdout or []:
            if time.monotonic() - started > _TIMEOUT_S:
                proc.kill()
                yield "error", f"claude 回應逾時（>{_TIMEOUT_S}s）"
                return
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            kind = obj.get("type")
            if kind == "rate_limit_event":
                info = obj.get("rate_limit_info") or {}
                _guard.record(info)
                if info.get("status") not in {"allowed", "allowed_warning"}:
                    hit_limit = info.get("resetsAt")
                    break
            elif kind == "stream_event":
                ev = obj.get("event") or {}
                if ev.get("type") == "content_block_delta":
                    delta = ev.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        got_text = True
                        yield "delta", delta["text"]
            elif kind == "system" and obj.get("session_id"):
                session_id = obj["session_id"]
            elif kind == "result" or "total_cost_usd" in obj:
                session_id = obj.get("session_id") or session_id
                cost = obj.get("total_cost_usd")
    finally:
        if proc.poll() is None:
            proc.kill()
        stderr = (proc.stderr.read() if proc.stderr else "") or ""
        proc.wait()

    if hit_limit:
        reset = datetime.fromtimestamp(hit_limit, TAIPEI_TZ).strftime("%H:%M") if hit_limit else "稍後"
        yield "error", f"claude 額度用罄，{reset} 恢復"
        return
    if not got_text:
        yield "error", f"claude 沒有回應內容{('：' + stderr[:200]) if stderr.strip() else ''}"
        return
    yield "done", {"claude_session_id": session_id, "cost_usd": cost,
                   "duration_ms": int((time.monotonic() - started) * 1000)}


# ══ 對話 / 訊息的存取 ══════════════════════════════════════════════════════════

def _clean_ticker(ticker: str | None) -> str | None:
    """None / 空字串 = 大盤範圍。其餘要長得像代號。"""
    if not ticker:
        return None
    t = ticker.upper().strip()
    if t == MARKET:
        return None
    if not _TICKER_RE.fullmatch(t):
        raise HTTPException(status_code=400, detail="invalid ticker")
    return t


def _topics_for(scoped_keys: list[str]) -> list[str]:
    seen: list[str] = []
    for sk in scoped_keys:
        key = _key_of(sk)
        if key in {"quote", "market_quote"}:
            continue
        topic = _BY_KEY[key].topic if key in _BY_KEY else None
        if topic and topic not in seen:
            seen.append(topic)
    return seen or ["行情"]


def _msg_out(m: ChatMessage) -> dict:
    return {
        "id": m.id, "session_id": m.session_id, "ticker": m.ticker, "role": m.role,
        "content": m.content, "topics": [t for t in (m.topics or "").split(",") if t],
        "tickers": [t for t in (m.tickers or "").split(",") if t],
        "sections": [_label_of(s) for s in (m.sections or "").split(",") if ":" in s],
        "duration_ms": m.duration_ms, "cost_usd": m.cost_usd,
        "starred": bool(m.starred), "note": m.note or "", "error": m.error or "",
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _session_out(s: ChatSession, preview: str = "", count: int = 0) -> dict:
    return {
        "id": s.id, "ticker": s.ticker, "title": s.title,
        "scope": "market" if s.ticker == MARKET else "stock",
        "message_count": count, "preview": preview,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def _prepare(page_ticker: str | None, question: str, session_id: int | None,
             force_sections: list[str] | None, page: str | None = None) -> dict:
    """決定範圍與區塊 → 撈資料 → 組 prompt → 存使用者那則訊息。"""
    db = SessionLocal()
    try:
        scope_label = page_ticker or MARKET
        sess = None
        if session_id:
            sess = db.query(ChatSession).filter_by(id=session_id).first()
            if sess and sess.ticker != scope_label:
                raise HTTPException(status_code=400, detail="session 屬於另一個範圍")
        if sess is None:
            sess = ChatSession(ticker=scope_label, title=question[:60])
            db.add(sess)
            db.commit()
            db.refresh(sess)

        # 族群看的是問句本身，不受手動勾選的區塊影響（勾選列本來就沒有族群區塊）
        themes = detect_themes(question, page_ticker)
        named = resolve_tickers(question, None)          # 問句自己點名的，不含頁面那檔
        intent = classify_intent(question, page_ticker, named, themes)
        # 在個股頁單純問大盤：這檔的技術面/估值/持倉都不撈，不然答案會被拉回這檔
        tickers = named if intent == "market" else resolve_tickers(question, page_ticker)
        page_ctx = _page_context(page, page_ticker)
        forced = [k for k in (force_sections or []) if k in _BY_KEY]
        if forced:
            stock_keys = [k for k in forced if _BY_KEY[k].scope == "stock"]
            market_keys = [k for k in forced if _BY_KEY[k].scope == "market"]
            routing = "custom"
            if stock_keys and not tickers and page_ticker:
                tickers = [page_ticker]              # 手動勾了逐檔區塊，就是要這檔
        else:
            stock_keys, market_keys, routing = plan_sections(
                question, bool(tickers), intent, page_ctx
            )
        if themes and "sector_rs" not in market_keys:
            market_keys.append("sector_rs")      # 族群漲跌要能對照所屬大板塊

        want = ([f"{t}:{k}" for t in tickers for k in stock_keys]
                + [f"{th}:{s.key}" for th in themes for s in THEME_SECTIONS]
                + [f"*:{k}" for k in market_keys])
        already = [k for k in (sess.sent_sections or "").split(",") if k]
        first_turn = not sess.claude_session_id
        # 續問只補這輪新點到的區塊；報價每輪都重撈（價格會動）
        todo = want if first_turn else [
            k for k in want if _key_of(k) in {"quote", "market_quote"} or k not in already]

        blocks = gather(todo)
        missing = [k for k in todo if k not in blocks]
        references = _reference_records(blocks)
        prompt = _build_prompt(tickers, themes, question, blocks, missing, first_turn,
                               page_ticker=page_ticker, intent=intent, page_context=page_ctx,
                               references=references)

        user_msg = ChatMessage(session_id=sess.id, ticker=scope_label, role="user",
                               content=question, topics=",".join(_topics_for(want)),
                               tickers=",".join(tickers), sections=",".join(want))
        db.add(user_msg)
        sess.sent_sections = ",".join(sorted(set(already) | set(blocks)))
        sess.updated_at = datetime.utcnow()
        db.commit()
        return {
            "session_pk": sess.id,
            "scope_label": scope_label,
            "tickers": tickers,
            "themes": themes,
            "intent": intent,
            "page_context": page_ctx,
            "context_mode": "custom" if forced else "auto",
            "context_routing": routing,
            "resume_id": sess.claude_session_id or None,
            "prompt": prompt,
            "keys": want,
            "used": list(blocks),
            "missing": missing,
            "references": references,
            "user_message_id": user_msg.id,
        }
    finally:
        db.close()


def _finish(session_pk: int, scope_label: str, tickers: list[str], keys: list[str],
            used: list[str], answer: str, meta: dict, error: str = "") -> int:
    db = SessionLocal()
    try:
        msg = ChatMessage(
            session_id=session_pk, ticker=scope_label, role="assistant", content=answer,
            topics=",".join(_topics_for(keys)), tickers=",".join(tickers),
            sections=",".join(used), duration_ms=meta.get("duration_ms"),
            cost_usd=meta.get("cost_usd"), error=error,
        )
        db.add(msg)
        sess = db.query(ChatSession).filter_by(id=session_pk).first()
        if sess:
            if meta.get("claude_session_id"):
                sess.claude_session_id = meta["claude_session_id"]
            sess.updated_at = datetime.utcnow()
        db.commit()
        return msg.id
    finally:
        db.close()


# ══ Endpoints ═════════════════════════════════════════════════════════════════

@router.get("/log")
def qa_log(
    q: str | None = Query(None, description="全文搜尋（問題與回答）"),
    ticker: str | None = None,
    topic: str | None = None,
    starred: bool = False,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """統一問答紀錄，**以對話（session）為單位**。

    一段對話是一個問題脈絡：第一問加上追問，拆開看會失去意義（追問「那停損呢」
    離開上下文根本讀不懂）。所以這裡一列 = 一段對話，訊息整串帶回，前端收合。

    篩選一律作用在「整段對話」：搜尋字串命中對話裡任何一則、或該股／該主題／
    有標記過的訊息，整段就進來。ticker=MARKET 只看大盤 / 總經那些對話。
    """
    sess_q = db.query(ChatSession)
    if ticker:
        t = ticker.upper().strip()
        if t == MARKET:
            sess_q = sess_q.filter(ChatSession.ticker == MARKET)
        else:
            # 在大盤對話裡點名過這檔的也算 —— 「NVDA 跟 AMD 誰便宜」開在大盤範圍時
            # session.ticker 是 MARKET，但訊息的 tickers 有它
            named = {r[0] for r in db.query(ChatMessage.session_id)
                     .filter(ChatMessage.tickers.like(f"%{_clean_ticker(t)}%")).all()}
            sess_q = sess_q.filter(or_(ChatSession.ticker == t,
                                       ChatSession.id.in_(named or {-1})))

    def _sessions_where(*conds):
        return {r[0] for r in db.query(ChatMessage.session_id).filter(*conds).all()}

    if q:
        sess_q = sess_q.filter(ChatSession.id.in_(
            _sessions_where(ChatMessage.content.like(f"%{q}%")) or {-1}))
    if topic:
        sess_q = sess_q.filter(ChatSession.id.in_(
            _sessions_where(ChatMessage.topics.like(f"%{topic}%")) or {-1}))
    if starred:
        sess_q = sess_q.filter(ChatSession.id.in_(
            _sessions_where(ChatMessage.starred == 1) or {-1}))

    total = sess_q.count()
    sessions = (sess_q.order_by(desc(ChatSession.updated_at))
                .offset(offset).limit(limit).all())

    by_session: dict[int, list[ChatMessage]] = {s.id: [] for s in sessions}
    if by_session:
        for m in (db.query(ChatMessage)
                  .filter(ChatMessage.session_id.in_(list(by_session)))
                  .order_by(ChatMessage.created_at, ChatMessage.id).all()):
            by_session[m.session_id].append(m)

    items = []
    for s in sessions:
        msgs = by_session.get(s.id, [])
        topics: list[str] = []
        tickers: list[str] = []
        for m in msgs:
            for t in (m.topics or "").split(","):
                if t and t not in topics:
                    topics.append(t)
            for t in (m.tickers or "").split(","):
                if t and t not in tickers:
                    tickers.append(t)
        first_q = next((m for m in msgs if m.role == "user"), None)
        items.append({
            **_session_out(s, count=len(msgs)),
            "title": (first_q.content if first_q else s.title) or "（空對話）",
            "question_count": sum(1 for m in msgs if m.role == "user"),
            "topics": topics,
            "tickers": tickers,
            "starred": any(m.starred for m in msgs),
            "has_error": any(m.error for m in msgs),
            "messages": [_msg_out(m) for m in msgs],
        })
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/log/facets")
def qa_facets(db: Session = Depends(get_db)) -> dict:
    """紀錄頁側欄：每個範圍問過幾次、每個主題幾次、標星幾則。

    範圍計數用訊息實際點名的 tickers（不是 session 的 scope）—— 在大盤對話裡問過
    NVDA，NVDA 的計數就該加一。
    """
    scopes: dict[str, int] = {}
    topics: dict[str, int] = {}
    for raw_t, raw_topic, scope in db.query(
            ChatMessage.tickers, ChatMessage.topics, ChatMessage.ticker
    ).filter(ChatMessage.role == "user").all():
        names = [t for t in (raw_t or "").split(",") if t] or [scope or MARKET]
        for n in names:
            scopes[n] = scopes.get(n, 0) + 1
        for t in (raw_topic or "").split(","):
            if t:
                topics[t] = topics.get(t, 0) + 1
    return {
        "by_ticker": sorted(({"ticker": k, "count": v} for k, v in scopes.items()),
                            key=lambda x: -x["count"]),
        "by_topic": sorted(({"topic": k, "count": v} for k, v in topics.items()),
                           key=lambda x: -x["count"]),
        "total_questions": db.query(ChatMessage).filter(ChatMessage.role == "user").count(),
        "total_sessions": db.query(ChatSession).count(),
        "starred": db.query(ChatMessage).filter(ChatMessage.starred == 1).count(),
    }


@router.patch("/messages/{mid}")
def update_message(mid: int, body: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    m = db.query(ChatMessage).filter_by(id=mid).first()
    if not m:
        raise HTTPException(status_code=404, detail="message not found")
    if "starred" in body:
        m.starred = 1 if body["starred"] else 0
    if "note" in body:
        m.note = str(body["note"])[:2000]
    db.commit()
    return _msg_out(m)


@router.get("/sessions/{sid}")
def get_session(sid: int, db: Session = Depends(get_db)) -> dict:
    sess = db.query(ChatSession).filter_by(id=sid).first()
    if not sess:
        raise HTTPException(status_code=404, detail="session not found")
    msgs = (db.query(ChatMessage).filter_by(session_id=sid)
            .order_by(ChatMessage.created_at, ChatMessage.id).all())
    return {**_session_out(sess, count=len(msgs)), "messages": [_msg_out(m) for m in msgs]}


@router.delete("/sessions/{sid}")
def delete_session(sid: int, db: Session = Depends(get_db)) -> dict:
    db.query(ChatMessage).filter_by(session_id=sid).delete()
    db.query(ChatSession).filter_by(id=sid).delete()
    db.commit()
    return {"deleted": sid}


@router.get("/sessions")
def list_sessions(ticker: str | None = Query(None, description="留空 = 大盤 / 總經那條線"),
                  limit: int = Query(20, ge=1, le=100),
                  db: Session = Depends(get_db)) -> dict:
    scope = _clean_ticker(ticker) or MARKET
    sessions = (db.query(ChatSession).filter_by(ticker=scope)
                .order_by(desc(ChatSession.updated_at)).limit(limit).all())
    counts = dict(db.query(ChatMessage.session_id, func.count(ChatMessage.id))
                  .filter(ChatMessage.ticker == scope).group_by(ChatMessage.session_id).all())
    return {"scope": scope,
            "sessions": [_session_out(s, count=counts.get(s.id, 0)) for s in sessions]}


_STOCK_SUGGESTIONS = [
    ("技術面", ["{T} 現在的技術面位置是偏多還偏空？關鍵價位在哪？",
                "最近的量價結構有沒有異常？",
                "如果要進場，支撐與停損該設在哪？"]),
    ("財報", ["最近一季財報最重要的三個變化是什麼？",
              "毛利率與營益率的趨勢往哪走？原因是什麼？",
              "自由現金流跟淨利的落差在哪？",
              "哪個部門在拉動成長、哪個在拖累？"]),
    ("估值", ["現在的估值相對自己的歷史和同業算貴還是便宜？",
              "要多少 EPS 成長才撐得起現在的價格？"]),
    ("我的觀點", ["我當初的論點現在還成立嗎？哪裡變了？",
                  "以我的成本，現在該加碼、續抱還是減碼？"]),
    ("大盤", ["今天大盤在幹嘛？主線是什麼？",
              "現在的利率與總經環境，對 {T} 是順風還逆風？",
              "{T} 所屬族群今天的強弱排行？它在裡面算強還是弱？",
              "今天市場新聞裡，有哪些會影響到這檔？"]),
]

_MARKET_SUGGESTIONS = [
    ("大盤", ["今天大盤在幹嘛？主線是什麼？",
              "現在哪些板塊在強、哪些在弱？輪動往哪走？",
              "VIX 與指數位置合起來看，風險偏高還偏低？"]),
    ("總經", ["殖利率曲線現在什麼形狀？對股市的意涵是什麼？",
              "利率、美元、油價這三個現在指向什麼情境？"]),
    ("跨標的", ["NVDA 跟 AMD 現在誰的估值比較合理？",
                "我持倉裡哪幾檔的技術面最弱？"]),
    ("族群", ["今天資安股為什麼跌？哪幾檔跌最多？",
              "記憶體族群這個月的強弱排行？"]),
    ("我的部位", ["我的板塊曝險集中在哪？風險是什麼？",
                  "以現在的大盤環境，我的組合該調整什麼？"]),
]


@router.get("/suggestions")
def suggestions(ticker: str | None = None, page: str | None = None) -> dict:
    """建議問題。有 ticker 給個股題目，沒有就給大盤 / 總經題目。"""
    t = _clean_ticker(ticker)
    table = _STOCK_SUGGESTIONS if t else _MARKET_SUGGESTIONS
    return {
        "scope": t or MARKET,
        "groups": [{"topic": topic, "items": [q.replace("{T}", t or "") for q in items]}
                   for topic, items in table],
        "page_context": _page_context(page, t),
        "sections": [{
            "key": s.key, "label": s.label, "topic": s.topic, "scope": s.scope,
            "default": s.default, **_SECTION_META.get(s.key, {}),
        } for s in SECTIONS],
    }


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/stream")
def stream_ask(
    q: str = Query(..., min_length=2, max_length=2000, description="問題"),
    ticker: str | None = Query(None, description="所在個股頁；留空 = 大盤 / 總經"),
    session_id: int | None = Query(None, description="續問既有對話"),
    sections: str | None = Query(None, description="逗號分隔，手動指定資料區塊"),
    page: str | None = Query(None, max_length=160, description="目前前端路由，只用來判斷頁面語境"),
):
    """SSE 問答。事件：meta（範圍與用了哪些資料）→ delta（逐字）→ done / error。"""
    t = _clean_ticker(ticker)
    forced = [s.strip() for s in sections.split(",")] if sections else None
    prep = _prepare(t, q, session_id, forced, page)

    def gen():
        yield _sse("meta", {
            "session_id": prep["session_pk"],
            "question_id": prep["user_message_id"],
            "scope": prep["scope_label"],
            "tickers": prep["tickers"],
            "themes": prep["themes"],
            "intent": prep["intent"],
            "page_context": prep["page_context"],
            "context_mode": prep["context_mode"],
            "context_routing": prep["context_routing"],
            "sections": [_label_of(k) for k in prep["keys"]],
            "used": [_label_of(k) for k in prep["used"]],
            "missing": [_label_of(k) for k in prep["missing"]],
            "references": prep["references"],
        })
        chunks: list[str] = []
        meta: dict = {}
        error = ""
        for kind, payload in _stream_claude(prep["prompt"], prep["resume_id"]):
            if kind == "delta":
                chunks.append(payload)
                yield _sse("delta", {"text": payload})
            elif kind == "error":
                error = str(payload)
            elif kind == "done":
                meta = payload
        answer = "".join(chunks)
        mid = _finish(prep["session_pk"], prep["scope_label"], prep["tickers"],
                      prep["keys"], prep["used"], answer, meta, error)
        if error:
            yield _sse("error", {"detail": error, "message_id": mid})
        else:
            yield _sse("done", {"message_id": mid, "duration_ms": meta.get("duration_ms"),
                                "cost_usd": meta.get("cost_usd")})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",   # 別讓反向代理把 SSE 緩衝起來
    })


@router.post("/ask")
def ask(body: dict = Body(...)) -> dict:
    """一次回完的版本（給腳本 / curl；瀏覽器請用 /stream）。"""
    t = _clean_ticker(body.get("ticker"))
    question = (body.get("question") or "").strip()
    if len(question) < 2:
        raise HTTPException(status_code=400, detail="question 太短")
    prep = _prepare(t, question, body.get("session_id"), body.get("sections"), body.get("page"))

    chunks, meta, error = [], {}, ""
    for kind, payload in _stream_claude(prep["prompt"], prep["resume_id"]):
        if kind == "delta":
            chunks.append(payload)
        elif kind == "error":
            error = str(payload)
        elif kind == "done":
            meta = payload
    answer = "".join(chunks)
    mid = _finish(prep["session_pk"], prep["scope_label"], prep["tickers"],
                  prep["keys"], prep["used"], answer, meta, error)
    if error:
        raise HTTPException(status_code=502, detail=error)
    return {
        "session_id": prep["session_pk"], "message_id": mid,
        "scope": prep["scope_label"], "tickers": prep["tickers"],
        "themes": prep["themes"], "intent": prep["intent"],
        "page_context": prep["page_context"], "context_mode": prep["context_mode"],
        "context_routing": prep["context_routing"],
        "question": question, "answer": answer,
        "sections": [_label_of(k) for k in prep["used"]],
        "missing": [_label_of(k) for k in prep["missing"]],
        "references": prep["references"],
        "duration_ms": meta.get("duration_ms"), "cost_usd": meta.get("cost_usd"),
    }
