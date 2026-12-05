#!/usr/bin/env python3
"""作者建議帳本 + 紀律回測（MimiVsJames / FOMO SOC）。

財經 digest 把 Substack 文章整理成 Obsidian 筆記，但「作者說買的東西後來怎麼了」
從來沒人算過。這支模組把筆記裡的操作建議抽成結構化帳本，再用三種方法回測：

  A. 固定持有期：發文後第一個交易日收盤起算 5/20/60 日與至今，相對 SPY 超額；
     看空／迴避類反向計分。看「方向」準不準。
  B. 紀律交易：照作者進場區間成交（等最多 ENTRY_WAIT 天），停損優先序
     作者停損價 → 作者停損 % → 作者均線規則 → 預設 -8%；碰目標停利、MAX_HOLD 天時間出場。
  C. 帳戶模擬：$100k、每筆淨值 ALLOC、最多 SLOTS 檔、同作者同代號不重複持有，
     把 B 的交易丟進去算淨值曲線、年化、最大回撤、Sharpe。

預設規則（2026-12-05 回測決定）：短線＋波段、盤中 -8%、每筆 5%×20 檔。
回測當時（1/2–12/4）：Mimi 年化約 55%、回撤約 -27%、Sharpe 1.5；只做短線時停損反而
吃掉報酬（訊號太少、停損騰出的資金接不到新訊號），所以預設把波段一起納入。

## 資料流
  vault 筆記 ─(extract, claude -p 精簡模式)→ data/author-recs/notes/*.json（一篇一檔）
  yfinance ─→ data/author-recs/prices.pkl（OHLC 快取，每天盤後刷新）
  build_report() ─→ data/author-recs/report.json（API／前端／晨報讀這份）

## vault 讀取
vault 有 iCloud dataless 佔位檔，launchd 背景行程預設無法具現化（EDEADLK）。
沿用 alpha_note/server/vault_io.py 的做法：setiopolicy_np 打開本行程的具現化政策；
仍讀不到的筆記不記 state，下一輪自然重試。
"""
from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import json
import math
import os
import pickle
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "author-recs"
NOTES_DIR = DATA_DIR / "notes"
STATE_PATH = DATA_DIR / "state.json"
PRICE_CACHE = DATA_DIR / "prices.pkl"
REPORT_PATH = DATA_DIR / "report.json"

VAULT = Path(os.environ.get("AUTHOR_RECS_VAULT", "~/Documents/arthurwang_DB")).expanduser()
SCAN_ROOTS = ["投資", "Finance Digest"]
SKIP_DIR_PARTS = {"Stock Digest", "財報筆記", "2025-12_originals", ".obsidian", ".trash"}
START_DATE = os.environ.get("AUTHOR_RECS_START", "2026-01-01")
SOURCES = ("MimiVsJames", "FOMO SOC", "TradingAgents")
TA_DIR = PROJECT_ROOT / "data" / "trading-agents"   # scripts/trading_agents.py 的產出
EXTRACTOR_VERSION = "v1"

# 預設紀律（前端可調）
DEFAULTS = dict(horizons=("short", "swing"), stop_pct=8.0, stop_mode="intraday",
                alloc=0.05, slots=20, max_hold=20, entry_wait=10, capital=100_000.0)

SIGN = {"buy": 1, "add": 1, "hold": 1, "reduce": -1, "sell": -1, "avoid": -1, "short": -1, "watch": 0}
BUY_ACTIONS = ("buy", "add")
MA_WINDOWS = {"5MA": 5, "10MA": 10, "20MA": 20, "50MA": 50, "60MA": 60,
              "100MA": 100, "120MA": 120, "200MA": 200}


# ── vault 讀取 ─────────────────────────────────────────────────────────────────

def _enable_materialization() -> bool:
    """見 alpha_note/server/vault_io.py：launchd 行程預設不能具現化 dataless 檔。"""
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        # IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES=3, IOPOL_SCOPE_PROCESS=0, ON=2
        return libc.setiopolicy_np(3, 0, 2) == 0
    except Exception:  # noqa: BLE001
        return False


_MATERIALIZE = _enable_materialization()
_FM_SOURCE = re.compile(r"^source:\s*(.+)$", re.M)
_FM_DATE = re.compile(r'^date:\s*"?(\d{4}-\d{2}-\d{2})', re.M)
_FM_TITLE = re.compile(r'^title:\s*"?(.+?)"?\s*$', re.M)
_FM_URL = re.compile(r'^url:\s*"?(\S+?)"?\s*$', re.M)
_NAME_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _read(path: Path, limit: int | None = None) -> str | None:
    for attempt in range(3):
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read(limit) if limit else fh.read()
        except OSError:
            time.sleep(0.5 * (attempt + 1))
        except UnicodeDecodeError:
            return None
    return None


def classify_note(path: Path) -> dict | None:
    """回 {source,date,title,url}；不是這兩位作者、或早於 START_DATE 就回 None。"""
    head = _read(path, 3000)
    if head is None:
        return None
    m = _FM_SOURCE.search(head)
    sv = (m.group(1) if m else "").lower()
    if "/深度會員/" in str(path) or "mimivsjames" in sv:
        src = "MimiVsJames"
    elif "fomo" in sv:
        src = "FOMO SOC"
    else:
        return None
    dm = _FM_DATE.search(head) or _NAME_DATE.match(path.name)
    if not dm or dm.group(1) < START_DATE:
        return None
    t, u = _FM_TITLE.search(head), _FM_URL.search(head)
    return {"source": src, "date": dm.group(1), "title": t.group(1) if t else path.stem,
            "url": u.group(1) if u else None}


def iter_vault_notes():
    """yield (abs_path, rel_path, stat)。"""
    for root in SCAN_ROOTS:
        base = VAULT / root
        if not base.is_dir():
            continue
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in SKIP_DIR_PARTS]
            for f in fn:
                if not f.endswith(".md"):
                    continue
                p = Path(dp) / f
                try:
                    st = p.lstat()
                except OSError:
                    continue
                yield p, str(p.relative_to(VAULT)), st


# ── 抽取 ───────────────────────────────────────────────────────────────────────

EXTRACT_SYSTEM = """你是投資研究助理。輸入是一篇投資筆記（作者對個股/ETF 的看法摘要）。
請抽出作者「明確」給出的操作建議，只輸出 JSON（不要 markdown 圍欄）：
{"recs":[{"ticker":"Yahoo Finance 代號（美股 NVDA；台股 2330.TW；ETF 如 SPY/QQQ/SOXX）",
"action":"buy|add|hold|reduce|sell|avoid|short|watch",
"horizon":"short|swing|long|null",
"entry_low":數字或null,"entry_high":數字或null,
"stop_price":數字或null,"stop_pct":數字或null,
"stop_ma":null或"5MA|10MA|20MA|50MA|60MA|120MA|200MA",
"target":數字或null,"conditional":true/false,
"quote":"原文關鍵句，50 字內"}]}
規則：
- 只收作者自己的建議；作者轉述分析師／其他機構的評等不收。
- action：buy=建倉/買進/分批佈局/搶反彈；add=加碼；hold=續抱；reduce=減碼/逢高調節；sell=出場/停損/清倉；avoid=不建議進場/觀望/價值陷阱/不要追；short=放空；watch=只列觀察沒有方向。
- horizon：short=短線/搶反彈/交易倉（幾天到兩週）；swing=波段（兩週到三個月）；long=長線/底倉/存股；看不出來填 null。
- 只寫一個進場價時 entry_low=entry_high；「突破 X 才買」填 entry_low=X、entry_high=null。
- stop_price=明確停損價（「收盤跌破 400 出場」→400）；stop_pct=停損百分比（-8%→8）；stop_ma=跌破某均線出場（月線=20MA、季線=60MA、半年線=120MA、年線=200MA）。
- conditional：要等條件（回測／突破／財報後）才進場為 true。
- 價格須是該標的本身股價，不要把指數點位填給個股。無法對應可交易代號（私人公司、產業泛論）不收。
- 沒有建議就回 {"recs":[]}。"""

_SECTIONS = re.compile(r"^#{1,3} .*(TL;DR|操作|投資框架|速查表|短期|中期|長期|結論|建議|策略)", re.M)


def condense(text: str, limit: int = 9000) -> str:
    """只送 TL;DR／操作／框架／速查表段落，省 token；抓不到段落就送全文。"""
    body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    keep, on = [], False
    for line in body.splitlines():
        if line.startswith("#"):
            on = bool(_SECTIONS.match(line))
        if on and line.strip():
            keep.append(re.sub(r"\(https?://[^)]*\)", "", line))
    s = "\n".join(keep) if len(keep) > 5 else body
    return s[:limit]


def _note_file(rel: str) -> Path:
    return NOTES_DIR / (hashlib.sha1(rel.encode()).hexdigest()[:16] + ".json")


def _load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
    tmp.replace(STATE_PATH)


def _guard():
    lib = PROJECT_ROOT.parent / "scripts" / "lib"
    if str(lib) not in sys.path:
        sys.path.insert(0, str(lib))
    import claude_guard  # noqa: PLC0415
    return claude_guard


def _clean_rec(r: dict) -> dict | None:
    t = str(r.get("ticker") or "").strip().upper()
    if not t or " " in t or len(t) > 12 or t.startswith("^"):   # 指數不能交易
        return None
    act = str(r.get("action") or "").lower()
    if act not in SIGN:
        return None
    hz = r.get("horizon")
    hz = hz if hz in ("short", "swing", "long") else None
    def num(k):
        try:
            v = float(r.get(k))
            return v if v > 0 and not math.isnan(v) else None
        except (TypeError, ValueError):
            return None
    ma = r.get("stop_ma") if r.get("stop_ma") in MA_WINDOWS else None
    return {"ticker": t, "action": act, "horizon": hz,
            "entry_low": num("entry_low"), "entry_high": num("entry_high"),
            "stop_price": num("stop_price"), "stop_pct": num("stop_pct"), "stop_ma": ma,
            "target": num("target"), "conditional": bool(r.get("conditional")),
            "quote": str(r.get("quote") or "")[:120]}


def extract_note(path: Path, meta: dict, model: str = "sonnet") -> list[dict]:
    g = _guard()
    text = _read(path)
    if text is None:
        raise OSError("vault 檔案讀不到（dataless）")
    prompt = f"筆記日期：{meta['date']}\n標題：{meta['title']}\n\n{condense(text)}"
    res = g.run(prompt, model=model, timeout=300, extra_args=g.oneshot_args(EXTRACT_SYSTEM))
    m = re.search(r"\{.*\}", res.text or "", re.S)
    if not m:
        raise ValueError(f"抽取輸出不是 JSON：{(res.text or '')[:120]}")
    recs = json.loads(m.group(0)).get("recs") or []
    return [c for c in (_clean_rec(r) for r in recs) if c]


def extract_new(limit: int = 40, model: str = "sonnet", verbose: bool = False,
                workers: int = 4) -> dict:
    """增量抽取：新筆記／改過的筆記才跑 claude。永不 raise（額度用罄例外會往上丟）。"""
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    state = _load_state()
    out = {"scanned": 0, "extracted": 0, "failed": [], "pending": 0, "materialize": _MATERIALIZE}
    todo = []
    for p, rel, st in iter_vault_notes():
        sig = f"{int(st.st_mtime)}:{st.st_size}"
        if state.get(rel, {}).get("sig") == sig:
            continue
        meta = classify_note(p)
        out["scanned"] += 1
        if meta is None:
            # 不是目標作者也記下來，避免每天重讀；讀不到（None 且 dataless）就不記，下次重試
            if _read(p, 200) is not None:
                state[rel] = {"sig": sig, "skip": True}
            continue
        todo.append((meta["date"], p, rel, sig, meta))
    todo.sort(reverse=True)          # 新的先抽
    out["pending"] = max(0, len(todo) - limit)
    import concurrent.futures as cf  # noqa: PLC0415

    def one(item):
        _d, p, rel, sig, meta = item
        return item, extract_note(p, meta, model=model)

    quota_err = None
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:     # 4 路平行：40 篇約 3 分鐘
        futs = [ex.submit(one, it) for it in todo[:limit]]
        for fut in cf.as_completed(futs):
            try:
                (_d, p, rel, sig, meta), recs = fut.result()
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "QuotaExceeded":
                    quota_err = e
                else:
                    out["failed"].append(str(e)[:200])
                continue
            _note_file(rel).write_text(json.dumps({
                **meta, "rel": rel, "extractor": EXTRACTOR_VERSION,
                "extracted_at": datetime.now().isoformat(timespec="seconds"), "recs": recs,
            }, ensure_ascii=False), encoding="utf-8")
            state[rel] = {"sig": sig}
            out["extracted"] += 1
            if verbose:
                print(f"  + {meta['source']} {meta['date']} {len(recs)} 則｜{rel[-60:]}")
    if quota_err is not None:
        _save_state(state)
        raise quota_err
    _save_state(state)
    return out


def seed_from_scratch(recs_dir: Path, r2_dir: Path | None = None) -> int:
    """匯入 2026-12-05 一次性回測抽好的結果（省得重抽 400 篇）。

    recs_dir：兩位作者、全部動作（無 horizon／停損規則）；
    r2_dir：只有 Mimi 的買進類，帶 horizon／stop_pct／stop_ma。
    Mimi 的買進類以 r2 為準，其他動作取 recs_dir；FOMO 全取 recs_dir。
    """
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    state = _load_state()
    r2 = {}
    if r2_dir and r2_dir.is_dir():
        for f in r2_dir.glob("*.json"):
            d = json.loads(f.read_text())
            r2[d["path"]] = d["recs"]
    n = 0
    for f in recs_dir.glob("*.json"):
        d = json.loads(f.read_text())
        p = Path(d["path"])
        try:
            rel = str(p.relative_to(VAULT))
            st = p.stat()
        except (ValueError, OSError):
            continue
        recs = []
        if d["source"] == "MimiVsJames" and d["path"] in r2:
            for r in r2[d["path"]]:
                recs.append({**r, "action": "buy"})
            recs += [r for r in d["recs"] if r.get("action") not in BUY_ACTIONS]
        else:
            for r in d["recs"]:
                recs.append({**r, "stop_price": r.get("stop")})
        recs = [c for c in (_clean_rec(r) for r in recs) if c]
        head = _read(p, 3000) or ""
        t, u = _FM_TITLE.search(head), _FM_URL.search(head)
        _note_file(rel).write_text(json.dumps({
            "source": d["source"], "date": d["date"], "title": t.group(1) if t else p.stem,
            "url": u.group(1) if u else d.get("url"), "rel": rel, "extractor": "seed-2026-12-05",
            "extracted_at": datetime.now().isoformat(timespec="seconds"), "recs": recs,
        }, ensure_ascii=False), encoding="utf-8")
        state[rel] = {"sig": f"{int(st.st_mtime)}:{st.st_size}"}
        n += 1
    _save_state(state)
    return n


_TA_ACTION = {"buy": "buy", "overweight": "buy", "hold": "hold", "underweight": "reduce", "sell": "sell"}


def _ta_rows() -> list[dict]:
    """TradingAgents（多代理人 LLM 框架）的決策當成第三位「作者」：評等 → 動作，波段、無點位。"""
    rows = []
    for f in sorted(TA_DIR.glob("*.json")) if TA_DIR.exists() else []:
        if f.name.endswith(".error.json"):
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        act = _TA_ACTION.get(str(d.get("rating") or "").lower())
        if not d.get("ok") or not act:
            continue
        text = re.sub(r"\s+", " ", d.get("final_trade_decision") or "")
        rows.append({"source": "TradingAgents", "date": d["date"], "title": f"TradingAgents｜{d['ticker']}",
                     "url": None, "rel": f"trading-agents/{f.name}", "ticker": d["ticker"], "action": act,
                     "horizon": "swing", "entry_low": None, "entry_high": None, "stop_price": None,
                     "stop_pct": None, "stop_ma": None, "target": None, "conditional": False,
                     "quote": f"{d.get('rating')}｜{text[:100]}"})
    return rows


def load_recs() -> pd.DataFrame:
    rows = _ta_rows()
    for f in NOTES_DIR.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for i, r in enumerate(d.get("recs") or []):
            rows.append({"source": d["source"], "date": d["date"], "title": d.get("title"),
                         "url": d.get("url"), "rel": d.get("rel"), **r})
    cols = ["source", "date", "title", "url", "rel", "ticker", "action", "horizon", "entry_low",
            "entry_high", "stop_price", "stop_pct", "stop_ma", "target", "conditional", "quote"]
    df = pd.DataFrame(rows, columns=cols)
    if df.empty:
        return df
    # 同一篇文章常被存成兩份（深度會員/ 與主題資料夾），同作者同日同代號同動作同進場只算一次
    df = df.drop_duplicates(["source", "date", "ticker", "action", "entry_low", "entry_high"])
    df = df[~df.ticker.str.startswith("^")]
    df["sign"] = df["action"].map(SIGN).fillna(0).astype(int)
    df = df.sort_values(["date", "source", "ticker"]).reset_index(drop=True)
    df["rec_id"] = [hashlib.sha1(f"{r.source}|{r.date}|{r.ticker}|{r.action}|{r.entry_low}|{r.entry_high}"
                                 .encode()).hexdigest()[:12] for r in df.itertuples()]
    return df


# ── 股價 ───────────────────────────────────────────────────────────────────────

class Prices:
    """OHLC 寬表（index=交易日，columns=代號）。Close 另存一份 ffill 給帳戶估值用。"""

    def __init__(self, o, h, l, c):
        self.O, self.H, self.L, self.C = o, h, l, c
        self.Cf = c.ffill()
        self.days = c.index

    def has(self, t: str) -> bool:
        return t in self.C.columns and self.C[t].notna().any()


def load_prices(tickers: list[str] | None = None, refresh: bool = False) -> Prices:
    """讀快取；refresh=True 或缺代號時重抓（從 START_DATE 前 300 天，給 200MA 暖機）。"""
    cached = None
    if PRICE_CACHE.exists():
        try:
            cached = pickle.loads(PRICE_CACHE.read_bytes())
        except Exception:  # noqa: BLE001
            cached = None
    want = sorted(set(tickers or []) | {"SPY", "QQQ"} | set(BENCH_BY_SUFFIX.values()))
    if cached is not None and not refresh:
        have = set(cached["C"].columns) | set(cached.get("missing", []))
        if set(want) <= have:
            return Prices(cached["O"], cached["H"], cached["L"], cached["C"])
    if cached is not None and not tickers:
        want = sorted(set(cached["C"].columns) | set(want))
    import yfinance as yf  # noqa: PLC0415
    start = (date.fromisoformat(START_DATE) - timedelta(days=300)).isoformat()
    frames = {k: [] for k in "OHLC"}
    for i in range(0, len(want), 200):
        chunk = want[i:i + 200]
        px = yf.download(chunk, start=start, auto_adjust=False, progress=False, threads=True,
                         group_by="column")
        if px is None or px.empty:
            continue
        for k, col in zip("OHLC", ("Open", "High", "Low", "Close")):
            part = px[col]
            if isinstance(part, pd.Series):
                part = part.to_frame(chunk[0])
            frames[k].append(part)
    if not frames["C"]:
        if cached is not None:
            return Prices(cached["O"], cached["H"], cached["L"], cached["C"])
        raise RuntimeError("yfinance 抓不到任何股價")
    o, h, l, c = (pd.concat(frames[k], axis=1) for k in "OHLC")
    c = c.loc[:, c.notna().any()]
    o, h, l = (x.reindex(columns=c.columns) for x in (o, h, l))
    for x in (o, h, l, c):
        x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
    missing = sorted(set(want) - set(c.columns))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PRICE_CACHE.write_bytes(pickle.dumps({"O": o, "H": h, "L": l, "C": c, "missing": missing,
                                          "fetched_at": datetime.now().isoformat()}))
    return Prices(o, h, l, c)


# ── 回測 ───────────────────────────────────────────────────────────────────────

def _series(px: Prices, t: str):
    """單一代號自己的交易日序列（剔除 C 為空的日子）。

    不能用合併後的共用日曆數天數：共用日曆含台股／日股的交易日，美股「20 個交易日」
    會被縮短，目標價與時間出場都會跑掉（2026-12-05 對帳時抓到）。"""
    cache = px.__dict__.setdefault("_series_cache", {})
    if t not in cache:
        c = px.C[t]
        ok = c.notna().to_numpy()
        cache[t] = (px.days[ok], px.O[t].to_numpy()[ok], px.H[t].to_numpy()[ok],
                    px.L[t].to_numpy()[ok], c.to_numpy()[ok])
    return cache[t]


def _first_on_or_after(days, d: str):
    pos = days.searchsorted(pd.Timestamp(d))
    return pos if pos < len(days) else None


# 依交易所後綴選大盤基準（參考 TradingAgents memory/settlement.resolve_benchmark）：
# 台股跟 SPY 比，量到的是台美股相對強弱，不是選股能力。各自用本幣報酬比。
BENCH_BY_SUFFIX = {".TW": "^TWII", ".TWO": "^TWII", ".T": "^N225", ".HK": "^HSI", ".KS": "^KS11"}


def bench_for(ticker: str) -> str:
    for suf, b in BENCH_BY_SUFFIX.items():
        if ticker.upper().endswith(suf):
            return b
    return "SPY"


def fixed_horizon(rec, px: Prices) -> dict:
    """方法 A：發文後第一個交易日收盤 → +5/+20/+60 個（該檔的）交易日與至今，相對 SPY。"""
    t = rec.ticker
    if not px.has(t):
        return {}
    days, _o, _h, _l, c = _series(px, t)
    i0 = _first_on_or_after(days, rec.date)
    if i0 is None:
        return {}
    b = bench_for(t)
    spy = px.Cf[b] if b in px.Cf and px.Cf[b].notna().any() else px.Cf["SPY"]
    s0 = spy.asof(days[i0])
    last = len(c) - 1
    o = {"p0": float(c[i0]), "d0": days[i0].date().isoformat(), "bench": b}
    for k in (5, 20, 60):
        if i0 + k <= last:
            r = c[i0 + k] / c[i0] - 1
            o[f"r{k}"] = float(r)
            o[f"x{k}"] = float(r - (spy.asof(days[i0 + k]) / s0 - 1))
    o["r_now"] = float(c[last] / c[i0] - 1)
    o["x_now"] = float(o["r_now"] - (spy.iloc[-1] / s0 - 1))
    o["price_now"] = float(c[last])
    return o


def _ok_level(v, p0):
    return v if v and 0.4 * p0 <= v <= 2.5 * p0 else None


def simulate_trade(rec, px: Prices, *, stop_pct: float = 8.0, stop_mode: str = "intraday",
                   use_author_stop: bool = True, use_stop: bool = True, use_target: bool = True,
                   max_hold: int = 20, entry_wait: int = 10, **_ignored) -> dict:
    """方法 B：單筆紀律交易。回 {fill:False} 或完整成交紀錄。天數一律以該檔交易日計。"""
    t = rec.ticker
    if not px.has(t):
        return {"fill": False, "why": "no_price"}
    days, O, H, L, C = _series(px, t)
    i0 = _first_on_or_after(days, rec.date)
    if i0 is None:
        return {"fill": False, "why": "no_price"}
    n = len(C)
    p0 = C[i0]
    # DataFrame 的空值是 NaN，而 NaN 在 Python 是 truthy —— 一律先過 _f 轉成 None
    el, eh = _ok_level(_f(rec.entry_low), p0), _ok_level(_f(rec.entry_high), p0)
    sp, tg = _ok_level(_f(rec.stop_price), p0), _ok_level(_f(rec.target), p0)
    spct = _f(rec.stop_pct)
    sma = rec.stop_ma if isinstance(rec.stop_ma, str) else None
    ent = je = None
    if el is None and eh is None:
        ent, je = p0, i0
    elif eh is None and el > p0 * 1.01:                       # 突破單
        for j in range(i0 + 1, min(n, i0 + entry_wait + 1)):
            if H[j] >= el:
                ent, je = max(O[j], el) if not math.isnan(O[j]) else el, j
                break
    else:
        hi = eh or el
        if p0 <= hi * 1.01:
            ent, je = p0, i0
        else:
            for j in range(i0 + 1, min(n, i0 + entry_wait + 1)):
                if L[j] <= hi:
                    ent, je = min(O[j], hi) if not math.isnan(O[j]) else hi, j
                    break
    if ent is None:
        return {"fill": False, "why": "no_fill" if i0 + entry_wait < n else "pending",
                "signal_date": days[i0].date().isoformat()}
    stype, stop, ma = "none", None, None
    if use_stop:
        if use_author_stop and sp and sp < ent:
            stype, stop = "author_price", sp
        elif use_author_stop and spct and spct < 50:
            stype, stop = "author_pct", ent * (1 - spct / 100)
        elif use_author_stop and sma in MA_WINDOWS:
            stype = "author_ma"
            ma = pd.Series(C).rolling(MA_WINDOWS[sma]).mean().to_numpy()
        else:
            stype, stop = "default", ent * (1 - stop_pct / 100)
    tgt = tg if (use_target and tg and tg > ent) else None

    def done(ex, why, j):
        return {"fill": True, "entry": float(ent), "exit": float(ex), "why": why,
                "d_entry": days[je].date().isoformat(), "d_exit": days[j].date().isoformat(),
                "signal_date": days[i0].date().isoformat(),
                "days": int(j - je), "stop": float(stop) if stop else None, "stop_type": stype,
                "target": float(tgt) if tgt else None, "ret": float(ex / ent - 1)}

    end = min(n - 1, je + max_hold)
    for j in range(je + 1, end + 1):
        o_, h_, l_ = (x if not math.isnan(x) else C[j] for x in (O[j], H[j], L[j]))
        if stop is not None:
            if stop_mode == "close":
                if C[j] <= stop:
                    return done(C[j], "stop", j)
            else:
                if o_ <= stop:
                    return done(o_, "stop", j)
                if l_ <= stop:
                    return done(stop, "stop", j)
        if tgt is not None and h_ >= tgt:
            return done(max(o_, tgt), "target", j)
        if ma is not None and not math.isnan(ma[j]) and C[j] < ma[j]:
            return done(C[j], "stop", j)
    return done(C[end], "time" if je + max_hold <= n - 1 else "open", end)


def _trade_stats(trades: list[dict]) -> dict:
    f = [t for t in trades if t.get("fill")]
    if not f:
        return {"n": 0}
    r = np.array([t["ret"] for t in f])
    w, l = r[r > 0], r[r <= 0]
    return {"n": len(f), "win_rate": float((r > 0).mean()), "avg": float(r.mean()),
            "median": float(np.median(r)), "avg_win": float(w.mean()) if len(w) else None,
            "avg_loss": float(l.mean()) if len(l) else None,
            "profit_factor": float(w.sum() / -l.sum()) if l.sum() < 0 else None,
            "worst": float(r.min()), "best": float(r.max()),
            "stop_rate": float(np.mean([t["why"] == "stop" for t in f])),
            "target_rate": float(np.mean([t["why"] == "target" for t in f])),
            "no_fill": sum(1 for t in trades if not t.get("fill"))}


def simulate_portfolio(trades: list[dict], px: Prices, *, alloc: float = 0.05, slots: int = 20,
                       capital: float = 100_000.0, start: str = START_DATE, **_ignored) -> dict:
    """方法 C：帳戶模擬。trades 需含 ticker/source/d_entry/d_exit/entry/exit。"""
    days = px.days[px.days >= pd.Timestamp(start)]
    if not len(days):
        return {}
    Cf = px.Cf
    by_day: dict[str, list] = {}
    for t in sorted((t for t in trades if t.get("fill")), key=lambda t: (t["d_entry"], t["signal_date"])):
        by_day.setdefault(t["d_entry"], []).append(t)
    cash, pos, eq, util, taken, skipped = capital, [], [], [], [], 0
    for d in days:
        ds = d.date().isoformat()
        for p in [p for p in pos if p["d_exit"] <= ds]:
            cash += p["sh"] * p["exit"]
            pos.remove(p)
        val = cash + sum(p["sh"] * Cf.at[d, p["ticker"]] for p in pos)
        for t in by_day.get(ds, []):
            held = {(p["source"], p["ticker"]) for p in pos}
            if len(pos) >= slots or (t["source"], t["ticker"]) in held:
                skipped += 1
                continue
            amt = min(alloc * val, cash)
            if amt <= 1:
                skipped += 1
                continue
            pos.append({**t, "sh": amt / t["entry"]})
            taken.append(t["rec_id"])
            cash -= amt
        val = cash + sum(p["sh"] * Cf.at[d, p["ticker"]] for p in pos)
        eq.append(val)
        util.append(len(pos) / slots)
    e = pd.Series(eq, index=days)
    r = e.pct_change().dropna()
    yrs = max((days[-1] - days[0]).days / 365.25, 1 / 365.25)
    spy = Cf["SPY"].reindex(days)
    return {
        "final": float(e.iloc[-1]), "ret": float(e.iloc[-1] / capital - 1),
        "cagr": float((e.iloc[-1] / capital) ** (1 / yrs) - 1),
        "max_dd": float((e / e.cummax() - 1).min()),
        "sharpe": float(r.mean() / r.std() * math.sqrt(252)) if r.std() > 0 else None,
        "taken": len(taken), "skipped": skipped, "signals": sum(len(v) for v in by_day.values()),
        "utilization": float(np.mean(util)),
        "spy_ret": float(spy.iloc[-1] / spy.iloc[0] - 1),
        "curve": [{"d": d.date().isoformat(), "v": round(float(v) / capital * 100, 2),
                   "spy": round(float(s / spy.iloc[0] * 100), 2)}
                  for d, v, s in zip(days, e, spy)],
        "monthly": [{"m": k.strftime("%Y-%m"), "ret": float(v)}
                    for k, v in e.resample("ME").last().pct_change().fillna(e.resample("ME").last().iloc[0] / capital - 1).items()],
        "taken_ids": taken,
    }


def portfolio_mc(trades: list[dict], px: Prices, runs: int = 30, **kw) -> dict:
    """帳戶模擬對「同一天訊號誰先成交」極度敏感：滿倉時跳過哪幾檔是運氣。

    2026-12-05 實測 Mimi 短線+波段、5%×20：40 種排序的今年報酬從 +6% 到 +33%。
    所以一律跑 runs 種隨機排序，回 p10/p50/p90，並拿「報酬落在中位數的那一次」
    當代表曲線 —— 不要再用單一排序的數字下結論。"""
    import random  # noqa: PLC0415
    runs_out = []
    for seed in range(runs):
        rnd = random.Random(seed)
        t2 = [dict(t, signal_date=f"{t.get('signal_date', '')}{rnd.random():.6f}") for t in trades]
        runs_out.append(simulate_portfolio(t2, px, **kw))
    runs_out = [r for r in runs_out if r]
    if not runs_out:
        return {}
    runs_out.sort(key=lambda r: r["ret"])
    med = runs_out[len(runs_out) // 2]
    def pct(k, q):
        vals = [r[k] for r in runs_out if r.get(k) is not None]   # 沒交易時 sharpe 全是 None
        return float(np.percentile(vals, q)) if vals else None
    band = {k: {"p10": pct(k, 10), "p50": pct(k, 50), "p90": pct(k, 90)}
            for k in ("ret", "cagr", "max_dd", "sharpe")}
    return {**med, "band": band, "runs": len(runs_out)}


def trades_for(df: pd.DataFrame, px: Prices, *, source: str, horizons=("short", "swing"),
               **rules) -> list[dict]:
    """篩出某作者的買進類建議並逐筆模擬。horizon 為 null 的一律視為波段（FOMO 多半不標）。"""
    g = df[(df.source == source) & df.action.isin(BUY_ACTIONS)]
    hz = g.horizon.fillna("swing")
    g = g[hz.isin(list(horizons))]
    out = []
    for r in g.itertuples():
        t = simulate_trade(r, px, **rules)
        t.update(rec_id=r.rec_id, ticker=r.ticker, source=r.source, date=r.date,
                 horizon=r.horizon or "swing", quote=r.quote, title=r.title)
        t.setdefault("signal_date", r.date)
        out.append(t)
    return out


def _side_summary(rows: pd.DataFrame) -> dict:
    o = {}
    for k in ("5", "20", "60", "_now"):
        s = (rows["sign"] * rows.get(f"x{k}", pd.Series(dtype=float))).dropna()
        o[k.strip("_") or "now"] = {"n": int(len(s)), "avg": float(s.mean()) if len(s) else None,
                                   "median": float(s.median()) if len(s) else None,
                                   "hit": float((s > 0).mean()) if len(s) else None}
    return o


def build_report(params: dict | None = None, refresh_prices: bool = False) -> dict:
    """算完整報告並落地 REPORT_PATH。"""
    p = {**DEFAULTS, **(params or {})}
    df = load_recs()
    if df.empty:
        return {"error": "還沒有任何抽取結果"}
    px = load_prices(sorted(df.ticker.unique()), refresh=refresh_prices)
    fh = pd.DataFrame([fixed_horizon(r, px) for r in df.itertuples()], index=df.index)
    df = pd.concat([df, fh], axis=1)
    last_day = px.days[-1].date().isoformat()
    report = {"generated_at": datetime.now().isoformat(timespec="seconds"), "as_of": last_day,
              "params": {**p, "horizons": list(p["horizons"])}, "sources": {}}
    rec_rows = []
    for src in SOURCES:
        g = df[df.source == src]
        if g.empty:
            continue
        d = g[g.sign != 0]
        scorecard = {"long": _side_summary(d[d.sign > 0]), "short": _side_summary(d[d.sign < 0])}
        rules = {k: p[k] for k in ("stop_pct", "stop_mode", "max_hold", "entry_wait")}
        tr = trades_for(df, px, source=src, horizons=p["horizons"], **rules)
        tr_nostop = trades_for(df, px, source=src, horizons=p["horizons"], use_stop=False,
                               use_target=False, **rules)
        port = portfolio_mc(tr, px, alloc=p["alloc"], slots=p["slots"], capital=p["capital"])
        port_ns = portfolio_mc(tr_nostop, px, runs=15, alloc=p["alloc"], slots=p["slots"],
                               capital=p["capital"])
        taken = set(port.get("taken_ids", []))
        report["sources"][src] = {
            "counts": {k: int(v) for k, v in g.action.value_counts().items()},
            "notes": int(g.rel.nunique()),
            "scorecard": scorecard,
            "trades": {"discipline": _trade_stats(tr), "no_stop": _trade_stats(tr_nostop)},
            "portfolio": {k: v for k, v in port.items() if k != "taken_ids"},
            "portfolio_no_stop": {k: v for k, v in port_ns.items() if k not in ("taken_ids", "curve")},
            "open": sorted([_open_row(t, px) for t in tr if t.get("why") == "open" and t["rec_id"] in taken],
                           key=lambda x: x["d_entry"], reverse=True),
            "recent_exits": sorted([t for t in tr if t.get("fill") and t["why"] != "open"
                                    and t["rec_id"] in taken
                                    and t["d_exit"] >= _nth_last_day(px, 3)],
                                   key=lambda x: x["d_exit"], reverse=True),
        }
        tmap = {t["rec_id"]: t for t in tr}
        for r in g.itertuples():
            t = tmap.get(r.rec_id, {})
            rec_rows.append({
                "id": r.rec_id, "source": src, "date": r.date, "ticker": r.ticker, "action": r.action,
                "horizon": _s(r.horizon), "entry_low": _f(r.entry_low), "entry_high": _f(r.entry_high),
                "stop_price": _f(r.stop_price), "stop_pct": _f(r.stop_pct), "stop_ma": _s(r.stop_ma),
                "target": _f(r.target), "conditional": bool(r.conditional), "quote": _s(r.quote),
                "title": _s(r.title), "url": _s(r.url), "p0": _f(getattr(r, "p0", None)),
                "price_now": _f(getattr(r, "price_now", None)),
                **{k: _f(getattr(r, k, None)) for k in ("x5", "x20", "x60", "x_now", "r_now")},
                "trade": ({k: t.get(k) for k in ("entry", "exit", "why", "d_entry", "d_exit", "ret",
                                                  "stop", "stop_type")} | {"in_portfolio": r.rec_id in taken})
                         if t.get("fill") else ({"why": t.get("why")} if t else None),
            })
    report["recs"] = sorted(rec_rows, key=lambda x: (x["date"], x["source"]), reverse=True)
    spy = px.Cf["SPY"]
    d0 = px.days.searchsorted(pd.Timestamp(START_DATE))
    report["benchmarks"] = {b: float(px.Cf[b].iloc[-1] / px.Cf[b].iloc[d0] - 1)
                            for b in ("SPY", "QQQ") if b in px.Cf}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REPORT_PATH.with_suffix(".tmp")
    report = _clean_nan(report)
    tmp.write_text(json.dumps(report, ensure_ascii=False, default=_json_default, allow_nan=False), encoding="utf-8")
    tmp.replace(REPORT_PATH)
    _ = spy
    return report


def custom_portfolio(params: dict) -> dict:
    """前端調參數用：只重算 B+C（股價讀快取，不打 yfinance）。"""
    p = {**DEFAULTS, **params}
    df = load_recs()
    px = load_prices(sorted(df.ticker.unique()))
    rules = {k: p[k] for k in ("stop_pct", "stop_mode", "max_hold", "entry_wait")}
    rules["use_stop"] = p.get("use_stop", True)
    rules["use_target"] = p.get("use_target", True)
    out = {"params": {**p, "horizons": list(p["horizons"])}, "sources": {}}
    for src in p.get("sources") or SOURCES:
        tr = trades_for(df, px, source=src, horizons=p["horizons"], **rules)
        port = portfolio_mc(tr, px, runs=int(p.get("runs", 15)), alloc=p["alloc"], slots=p["slots"],
                            capital=p["capital"])
        port.pop("taken_ids", None)
        out["sources"][src] = {"trades": _trade_stats(tr), "portfolio": port}
    return _clean_nan(json.loads(json.dumps(_clean_nan(out), default=_json_default)))


def _open_row(t: dict, px: Prices) -> dict:
    now = float(px.Cf[t["ticker"]].iloc[-1])
    return {**{k: t.get(k) for k in ("rec_id", "ticker", "source", "date", "horizon", "entry", "stop",
                                     "stop_type", "target", "d_entry", "quote", "title")},
            "price_now": now, "ret": now / t["entry"] - 1,
            "dist_to_stop": (now / t["stop"] - 1) if t.get("stop") else None,
            "days_left": None}


def _nth_last_day(px: Prices, n: int) -> str:
    return px.days[max(0, len(px.days) - n)].date().isoformat()


def _f(v):
    try:
        v = float(v)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _s(v):
    return v if isinstance(v, str) else None


def _clean_nan(o):
    """json.dumps 遇到 float NaN 會寫出非法的 `NaN`（default 不會被叫到），先走一遍換成 None。"""
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else o
    if isinstance(o, dict):
        return {k: _clean_nan(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean_nan(v) for v in o]
    if isinstance(o, np.floating):
        return _clean_nan(float(o))
    if isinstance(o, np.integer):
        return int(o)
    return o


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if math.isnan(o) else float(o)
    if isinstance(o, (pd.Timestamp, date)):
        return o.isoformat()
    if isinstance(o, float) and math.isnan(o):
        return None
    return str(o)


def load_report() -> dict | None:
    try:
        return json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ── 晨報段落 ───────────────────────────────────────────────────────────────────

SRC_SHORT = {"MimiVsJames": "Mimi", "FOMO SOC": "FOMO", "TradingAgents": "TA"}
HZ_ZH = {"short": "短線", "swing": "波段", "long": "長線", None: ""}
ACT_ZH = {"buy": "買進", "add": "加碼", "hold": "續抱", "reduce": "減碼", "sell": "出場",
          "avoid": "迴避", "short": "放空", "watch": "觀察"}
STOP_ZH = {"author_price": "作者停損", "author_pct": "作者停損", "author_ma": "作者均線",
           "default": "紀律", "none": ""}


def _px(v):
    return "—" if v is None else (f"{v:,.0f}" if v >= 1000 else f"{v:,.2f}")


def render_bundle(report: dict, since: str) -> str | None:
    """晨報「🧭 作者訊號」段：新的買進訊號（since 之後的筆記）＋持有中的停損／停利。"""
    if not report or "sources" not in report:
        return None
    p = report["params"]
    lines = [f"🧭 作者訊號（紀律：盤中 -{p['stop_pct']:.0f}%、每筆 {p['alloc']*100:.0f}%）"]
    new = [r for r in report.get("recs", []) if r["date"] >= since and r["action"] in BUY_ACTIONS
           and (r.get("horizon") or "swing") in p["horizons"]]
    if new:
        lines.append("新訊號：")
        for r in new[:8]:
            entry = ""
            if r.get("entry_low") or r.get("entry_high"):
                lo, hi = r.get("entry_low"), r.get("entry_high")
                entry = f"進場 {_px(lo)}" + (f"–{_px(hi)}" if hi and hi != lo else ("↑突破" if not hi else ""))
            stop = (r.get("trade") or {}).get("stop")
            if stop is None and r.get("stop_price"):
                stop = r["stop_price"]
            parts = [f"• {SRC_SHORT[r['source']]}｜{r['ticker']} {HZ_ZH.get(r.get('horizon'), '')}{ACT_ZH[r['action']]}"]
            if entry:
                parts.append(entry)
            if stop:
                parts.append(f"停損 {_px(stop)}")
            if r.get("target"):
                parts.append(f"目標 {_px(r['target'])}")
            lines.append("｜".join(parts))
        if len(new) > 8:
            lines.append(f"…另 {len(new) - 8} 則見 StockRadar 作者績效頁")
    exits = [(s, t) for s, v in report["sources"].items() for t in v.get("recent_exits", [])
             if t["d_exit"] >= report["as_of"]]
    if exits:
        lines.append("昨日出場：")
        why = {"stop": "停損", "target": "停利", "time": "時間到"}
        for s, t in exits[:8]:
            lines.append(f"• {SRC_SHORT[s]}｜{t['ticker']} {why.get(t['why'], t['why'])} "
                         f"{_px(t['exit'])}（{t['ret']*100:+.1f}%，{t['date'][5:]} 訊號）")
    stats = []
    for s, v in report["sources"].items():
        pf = v.get("portfolio") or {}
        if pf:
            b = (pf.get("band") or {}).get("ret") or {}
            rng = f"（{b['p10']*100:+.0f}～{b['p90']*100:+.0f}%）" if b else ""
            stats.append(f"{SRC_SHORT[s]} 今年 {pf['ret']*100:+.1f}%{rng}／回撤 {pf['max_dd']*100:.0f}%"
                         f"／持倉 {len(v.get('open', []))} 檔")
    if stats:
        lines.append("紀律組合：" + "｜".join(stats) + f"｜SPY {report['benchmarks'].get('SPY', 0)*100:+.1f}%")
    if len(lines) == 1:
        return None
    return "\n".join(lines)
