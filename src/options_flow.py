"""選擇權大單追蹤（unusual options activity）。

資料源：CBOE delayed quotes（`cdn.cboe.com/api/global/delayed_quotes/options/{T}.json`）
—— 一次請求拿整條鏈（所有到期日），含 volume / OI / bid / ask / last / high / low / IV /
greeks，不走 Yahoo 的 crumb，所以掃幾百檔不會被 `YFRateLimitError` 封。延遲 15 分鐘。

**它只有「每口合約的當日累計」，沒有逐筆成交（tape）。** 所以這裡的「大單」是推估：

- 權利金 = 當日量 × 估計均價（(high+low+last)/3）× 100 —— 不是單筆，是那口合約當天
  的總和。一口合約當天被同一個人一次掃 75,000 口，跟被 300 個人各買 250 口，在這份
  資料裡看起來一樣；vol/OI 高、權利金集中在一兩口合約，才比較像前者。
- 買賣方向：看收盤時最後一筆成交落在 bid–ask 的哪裡（靠 ask＝買方主動、靠 bid＝
  賣方主動）。只反映最後一筆，不是量加權，所以一律標「推估」。
- **真正的確認在隔天**：OCC 每晚結算後 OI 才更新。今天的大單如果是新建倉，明天那口
  合約的 OI 會增加接近當日量；OI 沒動或減少就是平倉／當沖。`confirm_previous()`
  拿前一個交易日的快照比對，這是逐筆資料也給不了的資訊。

快照：`data/options_flow/{trade_date}.json`，只存被標記的合約與每檔彙總，不存整條鏈。
同一個交易日的快照預設不覆寫 —— 收盤後隔天盤前 OI 就換成新的了，晚跑的那一份
vol/OI 會被算錯。
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FLOW_DIR = PROJECT_ROOT / "data" / "options_flow"

CBOE_URL = "https://cdn-api.cboe.com/api/global/delayed_quotes/options/{sym}.json"
_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) StockRadar/1.0"}

# ── 門檻 ─────────────────────────────────────────────────────────────────────
MIN_DTE = 7                 # 週內到期多是當沖 gamma 交易，不代表部位方向
MIN_PREMIUM = 500_000       # 單口合約當日權利金下限（US$）
WHALE_PREMIUM = 5_000_000   # 超過這個就算 vol/OI 不高也列出（可能是換倉/平倉，照樣值得看）
MIN_VOLUME = 300
MIN_VOL_OI = 0.5            # 量/未平倉 —— >1 代表當天成交比既有部位還多，新倉機率高
MAX_FLAGS_PER_TICKER = 12
NEAR_ATM_PCT = 2.0          # 履約價距現價 ±2% 內算價平

_OCC_RX = re.compile(r"^([A-Z0-9]+?)(\d{6})([CP])(\d{8})$")

# 永遠掃的大型權值股 + 指數 ETF（大盤的資金方向）
CORE_TICKERS = ["SPY", "QQQ", "IWM", "NVDA", "TSLA", "AAPL", "MSFT", "AMZN",
                "META", "GOOGL", "AMD", "AVGO", "TSM", "PLTR", "MU", "SMH"]


# ── 小工具 ───────────────────────────────────────────────────────────────────

def _f(v: Any) -> float:
    try:
        x = float(v)
        return 0.0 if (math.isnan(x) or math.isinf(x)) else x
    except (TypeError, ValueError):
        return 0.0


def fmt_money(v: float | None) -> str:
    if v is None:
        return "—"
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e9:
        return f"{sign}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    if a >= 1e3:
        return f"{sign}${a / 1e3:.0f}K"
    return f"{sign}${a:.0f}"


def _is_us_symbol(t: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{1,5}", t or ""))


# ── 抓鏈 ─────────────────────────────────────────────────────────────────────

# CBOE 的 CDN（Cloudflare）有速率限制，而且不是固定配額：實測連發 39 次後 429，
# 鎖 ~58 秒解開，接著又能連發 247 次。降速沒用（1 秒、2 秒一發照樣撞到，只是更慢）。
# 所以策略是正常速度跑、撞到 429 就整個閘一起停 60 秒再接著跑，不要逐次退避。
MIN_INTERVAL = 0.4
RATE_LIMITED = [0]          # 本輪撞到 429 的次數（掃描 log 用）
_throttle_lock = threading.Lock()
_last_request = [0.0]


def _throttle() -> None:
    with _throttle_lock:
        wait = _last_request[0] + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request[0] = time.monotonic()


def fetch_chain(ticker: str, timeout: int = 30, retries: int = 4) -> dict | None:
    """回 CBOE 原始 data（含 options 陣列），抓不到回 None。"""
    sym = ticker.upper().replace(".", "")
    url = CBOE_URL.format(sym=sym)
    for attempt in range(retries + 1):
        _throttle()
        try:
            r = requests.get(url, headers=_UA, timeout=timeout, allow_redirects=True)
            if r.status_code == 429:
                RATE_LIMITED[0] += 1
                # 鎖定約 60 秒；整個閘一起往後推，不讓其他 worker 繼續撞
                back = 60
                with _throttle_lock:
                    _last_request[0] = max(_last_request[0], time.monotonic() + back)
                continue
            if r.status_code in (403, 404):
                return None   # 沒有選擇權（或 CBOE 不收這個代號）
            r.raise_for_status()
            data = r.json().get("data") or {}
            return data if data.get("options") else None
        except Exception:
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    return None


def _trade_date(data: dict) -> date | None:
    ts = data.get("last_trade_time")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts[:19]).date()   # CBOE 給的是美東時間
    except ValueError:
        return None


# ── 單口合約分析 ─────────────────────────────────────────────────────────────

def _side(o: dict) -> tuple[str, float | None]:
    """收盤最後一筆成交在 bid–ask 的位置 → buy / sell / mid / unknown。"""
    bid, ask, last = _f(o.get("bid")), _f(o.get("ask")), _f(o.get("last_trade_price"))
    if last <= 0 or ask <= 0 or ask < bid:
        return "unknown", None
    spread = ask - bid
    if spread <= 0:
        return "mid", 0.5
    # 收盤後報價可能已經移動，最後一筆落在 bid 之下／ask 之上 → 夾到 [0, 1]
    pos = min(1.0, max(0.0, (last - bid) / spread))
    if pos >= 0.65:
        return "buy", round(pos, 2)
    if pos <= 0.35:
        return "sell", round(pos, 2)
    return "mid", round(pos, 2)


def _avg_price(o: dict) -> float:
    hi, lo, last = _f(o.get("high")), _f(o.get("low")), _f(o.get("last_trade_price"))
    if hi > 0 and lo > 0 and last > 0:
        return (hi + lo + last) / 3
    if last > 0:
        return last
    bid, ask = _f(o.get("bid")), _f(o.get("ask"))
    return (bid + ask) / 2 if ask > 0 else 0.0


def _direction(cp: str, side: str) -> str:
    """客戶端方向：買 call / 賣 put = 多；買 put / 賣 call = 空。"""
    if side == "buy":
        return "bull" if cp == "C" else "bear"
    if side == "sell":
        return "bear" if cp == "C" else "bull"
    return "neutral"


def parse_contracts(ticker: str, data: dict, spot: float | None) -> list[dict]:
    """把 CBOE options 陣列轉成分析用的合約列（只留本代號 root、有成交的）。"""
    root = ticker.upper().replace(".", "")
    tdate = _trade_date(data) or date.today()
    out = []
    for o in data.get("options") or []:
        vol = _f(o.get("volume"))
        if vol <= 0:
            continue
        m = _OCC_RX.match(o.get("option") or "")
        if not m:
            continue
        r, ymd, cp, k = m.groups()
        if r != root:          # 調整後合約（如 B1VDA）不算
            continue
        try:
            exp = date(2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:6]))
        except ValueError:
            continue
        strike = int(k) / 1000
        px = _avg_price(o)
        premium = vol * px * 100
        side, pos = _side(o)
        delta = _f(o.get("delta"))
        oi = _f(o.get("open_interest"))
        moneyness = None
        otm_pct = None
        if spot:
            otm_pct = (strike / spot - 1) * 100 if cp == "C" else (1 - strike / spot) * 100
            if abs(strike / spot - 1) * 100 <= NEAR_ATM_PCT:
                moneyness = "ATM"
            else:
                moneyness = "OTM" if otm_pct > 0 else "ITM"
        out.append({
            "symbol": o.get("option"),
            "type": "CALL" if cp == "C" else "PUT",
            "cp": cp,
            "strike": strike,
            "expiry": exp.isoformat(),
            "dte": (exp - tdate).days,
            "volume": int(vol),
            "open_interest": int(oi),
            "vol_oi": round(vol / oi, 2) if oi > 0 else None,
            "avg_price": round(px, 3),
            "last": _f(o.get("last_trade_price")),
            "bid": _f(o.get("bid")),
            "ask": _f(o.get("ask")),
            "iv": round(_f(o.get("iv")) * 100, 1),
            "delta": round(delta, 3),
            "premium": round(premium),
            "delta_notional": round(abs(delta) * vol * 100 * (spot or 0)),
            "side": side,
            "side_pos": pos,
            "direction": _direction(cp, side),
            "moneyness": moneyness,
            "otm_pct": round(otm_pct, 1) if otm_pct is not None else None,
        })
    return out


def _flag_reasons(c: dict) -> list[str]:
    reasons = []
    if c["premium"] >= WHALE_PREMIUM:
        reasons.append("whale")
    if c["vol_oi"] is None or c["vol_oi"] >= 1:
        reasons.append("opening")            # 量 > 既有未平倉 → 新倉機率高
    if c["vol_oi"] is not None and c["vol_oi"] >= 5:
        reasons.append("vol_oi_extreme")
    if c["type"] == "PUT" and (c["otm_pct"] or 0) >= 10 and c["dte"] >= 60 and c["side"] == "buy":
        reasons.append("hedge_like")         # 遠月深價外 put 買進 → 多半是持股避險
    if c["type"] == "CALL" and c["moneyness"] == "ITM" and c["side"] == "buy" and abs(c["delta"]) >= 0.7:
        reasons.append("stock_replacement")  # 深價內 call → 用選擇權替代現股的多單
    if c["dte"] >= 180:
        reasons.append("leaps")
    if c["vol_oi"] is not None and c["vol_oi"] < MIN_VOL_OI:
        reasons.append("existing_oi")        # 量遠小於既有 OI → 換倉／平倉的可能大於新倉
    return reasons


def _signal_weight(c: dict) -> float:
    """這口合約有多像「有人帶方向進場」：新倉、主動成交加分，換倉、中間價減分。"""
    r = c.get("reasons") or []
    wt = 1.0
    if "opening" in r:
        wt *= 1.5
    if "vol_oi_extreme" in r:
        wt *= 1.2
    if "existing_oi" in r:
        wt *= 0.4
    if c["side"] in ("mid", "unknown"):
        wt *= 0.5
    return wt


def is_deep_itm(c: dict) -> bool:
    """深價內：權利金幾乎全是內含價值，多半是 box spread／融資／轉換套利，不是方向單。

    實測 MU（現價 $811）2028-12 到期、履約 $2,050–2,390 的 put，一天 11 口合約就灌了
    $600M「權利金」，把整檔的多空比例跟全 universe 排行都洗掉。
    """
    itm_depth = -(c["otm_pct"] or 0)
    return abs(c["delta"]) >= 0.9 or itm_depth > 25


def is_unusual(c: dict) -> bool:
    if c["dte"] < MIN_DTE or c["volume"] < MIN_VOLUME or is_deep_itm(c):
        return False
    if c["premium"] >= WHALE_PREMIUM:
        return True
    if c["premium"] < MIN_PREMIUM:
        return False
    return c["vol_oi"] is None or c["vol_oi"] >= MIN_VOL_OI


# ── 每檔彙總 + insight ───────────────────────────────────────────────────────

def summarize(ticker: str, contracts: list[dict], spot: float | None) -> dict:
    eligible = [c for c in contracts if c["dte"] >= MIN_DTE]
    short = [c for c in contracts if c["dte"] < MIN_DTE]

    def s(rows, pred=lambda c: True):
        return sum(c["premium"] for c in rows if pred(c))

    # 總量也拿掉深價內（內含價值灌水，會讓「今日權利金是均量幾倍」失真）
    call_prem = s(eligible, lambda c: c["cp"] == "C" and not is_deep_itm(c))
    put_prem = s(eligible, lambda c: c["cp"] == "P" and not is_deep_itm(c))
    call_vol = sum(c["volume"] for c in eligible if c["cp"] == "C")
    put_vol = sum(c["volume"] for c in eligible if c["cp"] == "P")

    deep_itm_prem = s(eligible, lambda c: is_deep_itm(c) and c["premium"] >= MIN_PREMIUM)
    flags = [c for c in eligible if is_unusual(c)]
    for c in flags:
        c["reasons"] = _flag_reasons(c)
        c["score"] = round(c["premium"] * _signal_weight(c))
    # 依「訊號分數」排，不是純權利金：純權利金排前面的常是換倉、中間價的價差腳，
    # 最該看的「主動方向 + 新倉」反而被擠到後面（TSLA 實測前三筆全是這類）
    flags.sort(key=lambda c: -c["score"])
    flags = flags[:MAX_FLAGS_PER_TICKER]

    def w(rows, pred):
        return sum(c["premium"] * (0.5 if "existing_oi" in c["reasons"] else 1.0)
                   for c in rows if pred(c))

    bull = w(flags, lambda c: c["direction"] == "bull")
    bear = w(flags, lambda c: c["direction"] == "bear")
    neutral = s(flags, lambda c: c["direction"] == "neutral")
    flagged_total = bull + bear + neutral
    hedge = w(flags, lambda c: "hedge_like" in c.get("reasons", []))

    # 有方向的部分：避險型 put 不算看空（拿掉後再算一次）
    bear_ex_hedge = bear - hedge
    directional = bull + bear_ex_hedge
    bull_share = bull / directional if directional > 0 else None
    if bull_share is None or directional < MIN_PREMIUM:
        stance = "neutral"
    elif bull_share >= 0.65:
        stance = "bullish"
    elif bull_share <= 0.35:
        stance = "bearish"
    else:
        stance = "mixed"

    # 集中度：大單權利金依到期日、依履約價
    by_exp: dict[str, float] = {}
    for c in flags:
        by_exp[c["expiry"]] = by_exp.get(c["expiry"], 0) + c["premium"]
    top_exp = sorted(by_exp.items(), key=lambda kv: -kv[1])[:3]

    return {
        "ticker": ticker,
        "spot": spot,
        "call_premium": round(call_prem),
        "put_premium": round(put_prem),
        "total_premium": round(call_prem + put_prem),
        "short_dated_premium": round(s(short)),
        "deep_itm_premium": round(deep_itm_prem),
        "call_volume": call_vol,
        "put_volume": put_vol,
        "pc_volume_ratio": round(put_vol / call_vol, 2) if call_vol else None,
        "flagged_premium": round(flagged_total),
        "bull_premium": round(bull),
        "bear_premium": round(bear),
        "hedge_premium": round(hedge),
        "neutral_premium": round(neutral),
        "bull_share": round(bull_share, 3) if bull_share is not None else None,
        "stance": stance,
        "top_expiries": [{"expiry": e, "premium": round(p),
                          "share": round(p / flagged_total, 3) if flagged_total else None}
                         for e, p in top_exp],
        "flags": flags,
    }


STANCE_ZH = {"bullish": "偏多", "bearish": "偏空", "mixed": "多空交錯", "neutral": "無明確方向"}
SIDE_ZH = {"buy": "買方主動", "sell": "賣方主動", "mid": "中間價成交", "unknown": "方向不明"}
REASON_ZH = {
    "whale": "巨鯨", "opening": "新倉機率高", "vol_oi_extreme": "量/OI 極端",
    "hedge_like": "像避險", "stock_replacement": "現股替代", "leaps": "LEAPS",
    "existing_oi": "可能換倉",
}


def contract_label(c: dict) -> str:
    exp = c["expiry"][2:].replace("-", "/")
    return f"{c['type']} ${c['strike']:g} {exp}"


def contract_read(c: dict) -> str:
    """一口合約的白話解讀。"""
    base = _contract_read(c)
    if "existing_oi" in (c.get("reasons") or []):
        base += "；但量只有既有 OI 的一小部分，也可能是舊部位換倉／平倉"
    return base


def _contract_read(c: dict) -> str:
    t, side = c["type"], c["side"]
    reasons = c.get("reasons") or []
    if "hedge_like" in reasons:
        return "遠月深價外 put 買進，較像持股避險，不一定是看空"
    if "stock_replacement" in reasons:
        return "深價內 call 買進，等同用槓桿買現股"
    if t == "CALL" and side == "buy":
        return f"買 call 押上漲（需漲破 ${c['strike'] + c['avg_price']:.1f} 才回本）"
    if t == "PUT" and side == "buy":
        return f"買 put 押下跌（需跌破 ${c['strike'] - c['avg_price']:.1f} 才回本）"
    if t == "PUT" and side == "sell":
        return f"賣 put 收權利金＝認為到期前不會跌破 ${c['strike']:g}（也可能是想在這價位接股）"
    if t == "CALL" and side == "sell":
        return f"賣 call＝認為漲不過 ${c['strike']:g}（常見於持股掩護性賣權）"
    return "成交在中間價，方向不明，可能是價差組合的一腳"


def build_insight(summary: dict, confirmations: list[dict] | None = None,
                  history: dict | None = None) -> dict:
    """規則式 insight：一句結論 + 幾條重點。不叫 LLM（零成本，可進簡報）。"""
    flags = summary["flags"]
    lines: list[str] = []
    stance = summary["stance"]
    if not flags:
        headline = "今日沒有到期 ≥7 天、權利金 ≥$500K 的異常大單"
    else:
        bs = summary.get("bull_share")
        share = f"，多方佔 {bs * 100:.0f}%" if bs is not None else ""
        headline = (f"{STANCE_ZH[stance]}｜大單權利金 {fmt_money(summary['flagged_premium'])}"
                    f"（{len(flags)} 口合約{share}）")
        if summary.get("hedge_premium"):
            lines.append(f"其中 {fmt_money(summary['hedge_premium'])} 是遠月深價外 put 買進，"
                         "較像避險，不計入看空")
        top = summary["top_expiries"]
        if top and top[0]["share"] and top[0]["share"] >= 0.4:
            lines.append(f"資金集中在 {top[0]['expiry']} 到期（佔大單 {top[0]['share'] * 100:.0f}%）")
        for c in flags[:3]:
            vo = f"量/OI {c['vol_oi']:.1f}" if c["vol_oi"] is not None else "新合約"
            lines.append(f"{contract_label(c)}｜{c['volume']:,} 口｜{fmt_money(c['premium'])}｜{vo}"
                         f"｜{SIDE_ZH[c['side']]}（推估）→ {contract_read(c)}")

    pcr = summary.get("pc_volume_ratio")
    if pcr is not None and (pcr >= 1.5 or pcr <= 0.4):
        lines.append(f"Put/Call 成交量比 {pcr:.2f}（{'put 偏重' if pcr >= 1.5 else 'call 偏重'}）")
    dip = summary.get("deep_itm_premium") or 0
    if dip >= WHALE_PREMIUM:
        lines.append(f"另有 {fmt_money(dip)} 深價內合約成交（多為套利／融資組合，不計入大單與多空）")
    sdp, tp = summary.get("short_dated_premium") or 0, summary.get("total_premium") or 0
    if sdp > tp and sdp > 5_000_000:
        lines.append(f"週內到期合約權利金 {fmt_money(sdp)} 大於其餘全部，當沖投機為主")

    if history and history.get("avg_total_premium"):
        ratio = (summary["total_premium"] or 0) / history["avg_total_premium"]
        if ratio >= 2 or ratio <= 0.4:
            lines.append(f"今日權利金是近 {history['days']} 日均量的 {ratio:.1f} 倍")

    if confirmations:
        opened = [c for c in confirmations if c["verdict"] == "opened"]
        closed = [c for c in confirmations if c["verdict"] == "closed"]
        bits = []
        if opened:
            bits.append(f"{len(opened)} 筆 OI 增加＝新倉確認（{fmt_money(sum(c['premium'] for c in opened))}）")
        if closed:
            bits.append(f"{len(closed)} 筆 OI 減少＝平倉")
        if bits:
            lines.append(f"前一交易日大單隔日結算：" + "，".join(bits))

    return {"stance": stance, "stance_zh": STANCE_ZH[stance], "headline": headline, "lines": lines}


# ── 隔日 OI 確認 ─────────────────────────────────────────────────────────────

def confirm_previous(prev_flags: list[dict], oi_now: dict[str, int]) -> list[dict]:
    """前一交易日的大單，拿今天的 OI 判斷是新建倉還是平倉。

    OI 增量 ≥ 當日量的 50% → opened；OI 減少 → closed；其餘 → unclear（多半是
    一邊開一邊平、或當沖）。
    """
    out = []
    for c in prev_flags:
        sym = c.get("symbol")
        if not sym or sym not in oi_now:
            continue
        d_oi = oi_now[sym] - (c.get("open_interest") or 0)
        vol = c.get("volume") or 0
        if vol and d_oi >= 0.5 * vol:
            verdict = "opened"
        elif d_oi < 0:
            verdict = "closed"
        else:
            verdict = "unclear"
        out.append({
            "symbol": sym, "label": contract_label(c), "type": c["type"],
            "direction": c.get("direction"), "premium": c.get("premium"),
            "volume": vol, "oi_before": c.get("open_interest"), "oi_after": oi_now[sym],
            "oi_change": d_oi, "verdict": verdict,
        })
    return out


# ── 快照 ─────────────────────────────────────────────────────────────────────

def _snapshot_files() -> list[Path]:
    if not FLOW_DIR.exists():
        return []
    return sorted(p for p in FLOW_DIR.glob("20??-??-??.json"))


def load_snapshot(trade_date: str | None = None) -> dict | None:
    files = _snapshot_files()
    if not files:
        return None
    if trade_date:
        p = FLOW_DIR / f"{trade_date}.json"
        return json.loads(p.read_text()) if p.exists() else None
    return json.loads(files[-1].read_text())


def previous_snapshot(before: str) -> dict | None:
    for p in reversed(_snapshot_files()):
        if p.stem < before:
            return json.loads(p.read_text())
    return None


def ticker_history(ticker: str, before: str | None = None, days: int = 20) -> dict:
    """近 N 個快照裡這檔的每日彙總（不含 flags），算均量用。"""
    rows = []
    for p in reversed(_snapshot_files()):
        if before and p.stem >= before:
            continue
        try:
            t = json.loads(p.read_text()).get("tickers", {}).get(ticker)
        except Exception:
            continue
        if t:
            rows.append({"date": p.stem, "total_premium": t.get("total_premium"),
                         "flagged_premium": t.get("flagged_premium"),
                         "bull_premium": t.get("bull_premium"), "bear_premium": t.get("bear_premium"),
                         "stance": t.get("stance")})
        if len(rows) >= days:
            break
    rows.reverse()
    vals = [r["total_premium"] for r in rows if r.get("total_premium")]
    return {"days": len(vals), "avg_total_premium": (sum(vals) / len(vals)) if len(vals) >= 5 else None,
            "series": rows}


# ── 單檔完整分析（給 API 與掃描共用）────────────────────────────────────────

def analyze_ticker(ticker: str, spot: float | None = None, data: dict | None = None,
                   prev_snapshot: dict | None = None) -> dict | None:
    ticker = ticker.upper()
    data = data or fetch_chain(ticker)
    if not data:
        return None
    if spot is None:
        try:
            from src.quotes import get_price
            spot = get_price(ticker)
        except Exception:
            spot = None
    # CBOE 的 current_price 盤後常是怪值（實測 NVDA 158.78 vs 收盤 173.73），只當最後後備
    spot = spot or _f(data.get("close")) or _f(data.get("current_price")) or None
    tdate = _trade_date(data)
    contracts = parse_contracts(ticker, data, spot)
    summary = summarize(ticker, contracts, spot)
    summary["trade_date"] = tdate.isoformat() if tdate else None
    summary["iv30"] = _f(data.get("iv30")) or None
    summary["price_change_pct"] = _f(data.get("price_change_percent")) or None

    confirmations: list[dict] = []
    prev_date = None
    if tdate:
        prev = prev_snapshot if prev_snapshot is not None else previous_snapshot(tdate.isoformat())
        if prev and prev.get("trade_date", "") < tdate.isoformat():
            prev_date = prev.get("trade_date")
            pflags = (prev.get("tickers", {}).get(ticker) or {}).get("flags") or []
            if pflags:
                oi_now = {o.get("option"): int(_f(o.get("open_interest")))
                          for o in data.get("options") or []}
                confirmations = confirm_previous(pflags, oi_now)
    summary["confirmations"] = confirmations
    summary["confirmations_date"] = prev_date
    hist = ticker_history(ticker, before=summary["trade_date"])
    summary["insight"] = build_insight(summary, confirmations, hist)
    summary["history"] = hist["series"]
    return summary


# ── universe ─────────────────────────────────────────────────────────────────

def build_universe() -> dict[str, str]:
    """{ticker: source}，source ∈ holding / watchlist / mimi / core（前者優先）。"""
    out: dict[str, str] = {}

    def add(ts, src):
        for t in ts:
            t = (t or "").strip().upper()
            if _is_us_symbol(t) and t not in out and t != "CASH":
                out[t] = src

    try:
        import csv
        with open(PROJECT_ROOT / "data" / "portfolio.csv", newline="") as fh:
            add([r.get("ticker") for r in csv.DictReader(fh)], "holding")
    except Exception:
        pass
    try:
        wl = json.loads((PROJECT_ROOT / "data" / "watchlists.json").read_text())
        add([t for v in wl.values() for t in v], "watchlist")
    except Exception:
        pass
    try:
        from backend.app.database import SessionLocal
        from backend.app.models import MimiWatchlist
        db = SessionLocal()
        try:
            add([r.ticker for r in db.query(MimiWatchlist.ticker).all()], "mimi")
        finally:
            db.close()
    except Exception:
        pass
    add(CORE_TICKERS, "core")
    return out


# ── 全 universe 掃描 ─────────────────────────────────────────────────────────

def run_scan(tickers: dict[str, str] | None = None, force: bool = False,
             workers: int = 2, log=print) -> dict:
    """掃一輪、寫快照。回 {trade_date, written, skipped, scanned, missing, path}。"""
    universe = tickers or build_universe()
    syms = list(universe)

    # 先用 SPY 探交易日：當天快照已經在就不用把整個 universe 抓一遍
    if not force:
        probe = fetch_chain("SPY")
        td = _trade_date(probe) if probe else None
        if td and (FLOW_DIR / f"{td.isoformat()}.json").exists():
            log(f"[options_flow] {td} 快照已存在，略過（--force 可強制）")
            return {"trade_date": td.isoformat(), "written": False, "skipped": "exists",
                    "scanned": 0, "missing": []}
    try:
        from src.quotes import get_quotes
        quotes = get_quotes(syms)
    except Exception:
        quotes = {}

    chains: dict[str, dict] = {}
    missing: list[str] = []
    RATE_LIMITED[0] = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(fetch_chain, t): t for t in syms}
        for f in as_completed(futs):
            t = futs[f]
            d = f.result()
            if d:
                chains[t] = d
            else:
                missing.append(t)
    log(f"[options_flow] 抓鏈 {len(chains)}/{len(syms)} 檔，{time.time() - t0:.0f}s，"
        f"429 {RATE_LIMITED[0]} 次")

    # 交易日以多數決（個股停牌不會帶歪）
    counts: dict[str, int] = {}
    for d in chains.values():
        td = _trade_date(d)
        if td:
            counts[td.isoformat()] = counts.get(td.isoformat(), 0) + 1
    if not counts:
        return {"trade_date": None, "written": False, "scanned": 0, "missing": missing}
    trade_date = max(counts, key=lambda k: counts[k])
    path = FLOW_DIR / f"{trade_date}.json"
    if path.exists() and not force:
        log(f"[options_flow] {trade_date} 快照已存在，不覆寫（--force 可強制）")
        return {"trade_date": trade_date, "written": False, "skipped": "exists",
                "scanned": len(chains), "missing": missing, "path": str(path)}

    prev = previous_snapshot(trade_date)
    results: dict[str, dict] = {}
    for t, d in chains.items():
        try:
            r = analyze_ticker(t, spot=(quotes.get(t) or {}).get("price"), data=d, prev_snapshot=prev)
        except Exception as exc:
            log(f"[options_flow] {t} 分析失敗：{exc}")
            continue
        if r:
            r["source"] = universe.get(t)
            r.pop("history", None)   # 快照裡不存歷史，避免越存越肥
            results[t] = r

    FLOW_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "trade_date": trade_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "universe_size": len(syms),
        "missing": sorted(missing),
        "thresholds": {"min_dte": MIN_DTE, "min_premium": MIN_PREMIUM,
                       "whale_premium": WHALE_PREMIUM, "min_vol_oi": MIN_VOL_OI},
        "tickers": results,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(path)
    n_flag = sum(len(r["flags"]) for r in results.values())
    log(f"[options_flow] 寫入 {path.name}：{len(results)} 檔、{n_flag} 筆大單")
    return {"trade_date": trade_date, "written": True, "scanned": len(results),
            "flags": n_flag, "missing": missing, "path": str(path)}


# ── 給簡報 / 問答用的 markdown ───────────────────────────────────────────────

def render_ticker_md(r: dict, max_lines: int = 5) -> list[str]:
    ins = r.get("insight") or {}
    out = [f"- **{r['ticker']}** {ins.get('headline', '')}"]
    for ln in (ins.get("lines") or [])[:max_lines]:
        out.append(f"  - {ln}")
    return out


def render_briefing_section(snapshot: dict | None, tickers: set[str],
                            max_tickers: int = 6) -> list[str]:
    """war_room 簡報用：持倉裡有大單的才列，依大單權利金排序。"""
    header = "## 🐋 選擇權大單（持倉）"
    if not snapshot:
        return [header, "- （尚無選擇權大單快照）", ""]
    rows = [r for t, r in snapshot.get("tickers", {}).items()
            if t in tickers and r.get("flags")]
    rows.sort(key=lambda r: -(r.get("flagged_premium") or 0))
    lines = [header,
             f"> 交易日 {snapshot['trade_date']}｜CBOE 延遲報價的當日累計（非逐筆），"
             "買賣方向為收盤成交位置推估；「新倉確認」是隔日 OI 結算的結果，可信度最高。"]
    if not rows:
        lines.append("- 持倉今日沒有異常大單")
    for r in rows[:max_tickers]:
        lines.extend(render_ticker_md(r, max_lines=3))
    # 大盤資金方向
    idx = [snapshot["tickers"].get(t) for t in ("SPY", "QQQ") if snapshot["tickers"].get(t)]
    if idx:
        lines.append("- 大盤：" + "｜".join(
            f"{r['ticker']} {r['insight']['stance_zh']}（P/C {r.get('pc_volume_ratio') or '—'}）"
            for r in idx))
    lines.append("")
    return lines
