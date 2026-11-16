"""即時新聞源 + 嚴重度分類。

- Yahoo Finance 個股 RSS（`feeds.finance.yahoo.com/rss/2.0/headline?s=T`）：一檔一請求才知道
  新聞屬於誰（多檔合併查詢的回傳不標 ticker）。實測延遲幾分鐘，比 Google News 快很多。
- SEC EDGAR 即時 8-K feed：全市場最新 40 筆，用 CIK 對回持倉。8-K 是公司自己揭露的重大事件
  （高管異動、併購、財報、重大合約），比媒體轉述早、而且是一手。

嚴重度是純規則（零成本）。它的用途是「要不要叫經理人起床」，不是最終判斷 ——
真正的解讀在 agent。寧可 medium 多一點，high 要嚴。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from . import store

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) StockRadar/1.0"}
# 沿用財報管線送 SEC 的識別（SEC 要求 UA 帶聯絡方式；見 scripts/earnings/earnings_calendar.py）
_SEC_UA = {"User-Agent": "Arthur Wang research gbt.ai.lab.intern1@gmail.com"}

YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={t}&region=US&lang=en-US"
SEC_CURRENT = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K"
               "&company=&dateb=&owner=include&count=100&output=atom")

# ── 嚴重度規則 ───────────────────────────────────────────────────────────────
# (tag, 中文, severity, regex)。標題常見寫法都要涵蓋：「cuts guidance」「slashes outlook」
_RULES: list[tuple[str, str, str, str]] = [
    ("guidance_cut", "下修財測", "high", r"\b(cut|cuts|slash\w*|lower\w*|withdraw\w*|reduc\w*)\b.{0,25}\b(guidance|outlook|forecast)"),
    ("guidance_raise", "上修財測", "high", r"\b(rais\w*|boost\w*|hike\w*|lift\w*)\b.{0,25}\b(guidance|outlook|forecast)"),
    ("earnings", "財報", "high", r"\b(beats?|miss(es|ed)?|tops?|falls? short of|surpass\w*)\b.{0,30}\b(estimates?|expectations|forecasts?|consensus|views?)|\b(reports?|posts?|announces?|delivers?)\b.{0,40}\b(results|earnings|quarter|q[1-4]|revenue)|\bq[1-4] (results|earnings|revenue)\b"),
    ("downgrade", "降評", "high", r"\bdowngrad\w*"),
    ("upgrade", "升評", "medium", r"\bupgrad\w*"),
    ("target_cut", "調降目標價", "medium", r"(price target|pt)\b.{0,20}\b(cut|lower\w*|reduc\w*)|\b(cut|lower\w*)\b.{0,20}price target"),
    ("ma", "併購", "high", r"\b(acquire[sd]?|acquisition|merger|takeover|buyout|tender offer|all-stock deal)\b"),
    ("investigation", "調查／訴訟", "high", r"\b(sec |doj|ftc|probe|investigat\w*|subpoena|lawsuit|sued|class action|antitrust|fraud|indict\w*)"),
    ("exec", "高層異動", "high", r"\b(ceo|cfo|chief executive|founder)\b.{0,40}\b(resign\w*|step\w* down|depart\w*|oust\w*|fired|replac\w*|exit\w*|leav\w*)|\b(oust\w*|fire[sd]?)\b.{0,30}\b(ceo|chief executive)|\bboard\b.{0,30}\b(oust\w*|remov\w*|replac\w*)"),
    ("offering", "增資／發債", "high", r"\b(stock offering|share offering|secondary offering|dilut\w*|convertible|at-the-market|atm program)\b"),
    ("halt", "停牌／重大", "high", r"\b(halt\w*|bankrupt\w*|chapter 11|delist\w*|default\w*|going concern|recall\w*)\b"),
    ("export", "出口管制／制裁", "high", r"\b(export (ban|control|curb|restriction)s?|sanction\w*|entity list|tariff\w*)\b"),
    ("regulatory", "監管核准", "medium", r"\b(fda|approval|approved|clearance|ruling)\b"),
    ("contract", "大單／合作", "medium", r"\b(contract|deal|partnership|order|agreement|agree\w* to|invest\w*|stake|wins?)\b"),
    ("buyback", "回購／股利", "medium", r"\b(buyback|repurchase|dividend)\b"),
    ("crash", "急跌", "medium", r"\b(plunge\w*|tumble\w*|crash\w*|sink\w*|slump\w*|plummet\w*|sell-?off)\b"),
    ("surge", "急漲", "medium", r"\b(soar\w*|surge\w*|jump\w*|skyrocket\w*|rall(y|ies))\b"),
    ("crisis", "危機", "high", r"\b(crisis|scandal|turmoil|chaos|shake-?up)\b"),
]
_COMPILED = [(tag, zh, sev, re.compile(rx, re.I)) for tag, zh, sev, rx in _RULES]

# 8-K item → (中文, severity)
_8K_ITEMS = {
    "1.01": ("重大合約", "medium"), "1.02": ("終止重大合約", "high"), "1.03": ("破產", "high"),
    "2.01": ("完成併購／處分", "high"), "2.02": ("財報公布", "high"), "2.05": ("重組／裁員", "high"),
    "2.06": ("資產減損", "high"), "3.01": ("下市通知", "high"), "4.02": ("財報不可依賴", "high"),
    "5.02": ("高層／董事異動", "high"), "7.01": ("Reg FD 揭露", "medium"), "8.01": ("其他重大事件", "medium"),
}

TAG_ZH = {tag: zh for tag, zh, _, _ in _RULES}


_PREVIEW = re.compile(r"\b(preview|ahead of|what to (watch|expect)|before (its |the )?earnings|into earnings|will be)\b", re.I)
SUBJECT_WINDOW = 80


def _mention_pos(title: str, ticker: str, company: str | None) -> list[int]:
    t = title.lower()
    pos = [m.start() for m in re.finditer(rf"(?<![a-z]){re.escape(ticker.lower())}(?![a-z])", t)]
    if company:
        head = re.sub(r"[^a-z0-9 ]", " ", company.lower()).split()
        head = [w for w in head if w not in {"the", "inc", "corp", "co", "ltd", "holdings", "group", "plc"}]
        if head and len(head[0]) >= 3:
            pos += [m.start() for m in re.finditer(re.escape(head[0]), t)]
    return sorted(pos)


def classify(title: str, ticker: str | None = None, company: str | None = None) -> tuple[str, list[str]]:
    """嚴重度。high 還要過「主詞」檢查：公司名要出現在關鍵字**之前**、且距離 80 字內。

    標題的主詞在前面（「Tesla Forms Committee To Review Merger」）；被順帶提到的公司在後面
    （「Nvidia Turmoil Lifts AMD」不是 AMD 的危機、「Hims Climbs Despite FTC Suit; Eli Lilly Dips」
    不是 LLY 被告）。沒有這條，一則 Nvidia 新聞會讓五檔半導體同時「重大新聞」。
    """
    hits = [(tag, sev, m) for tag, _, sev, rx in _COMPILED for m in [rx.search(title)] if m]
    if any(t == "earnings" for t, _, _ in hits) and _PREVIEW.search(title):
        hits = [h for h in hits if h[0] != "earnings"]      # 財報前瞻／預測不是財報
    tags = [t for t, _, _ in hits]
    mentions = _mention_pos(title, ticker, company) if ticker else []
    for tag, sev, m in hits:
        if sev != "high":
            continue
        if not ticker or any(p <= m.start() and m.start() - p <= SUBJECT_WINDOW for p in mentions):
            return "high", tags
    if tags:
        return "medium", tags
    return "low", tags


def _mentions(title: str, ticker: str, company: str | None) -> bool:
    """Yahoo 個股 feed 會混進泛市場文章（「Asian stocks drop」）；標題有點名才算這檔的新聞。"""
    t = title.lower()
    if re.search(rf"(?<![a-z]){re.escape(ticker.lower())}(?![a-z])", t):
        return True
    if company:
        # 只拿公司名第一個有意義的字比對：「NVIDIA Corp」→ nvidia
        head = re.sub(r"[^a-z0-9 ]", " ", company.lower()).split()
        head = [w for w in head if w not in {"the", "inc", "corp", "co", "ltd", "holdings", "group", "plc"}]
        if head and len(head[0]) >= 3 and head[0] in t:
            return True
    return False


def _hid(*parts: str) -> str:
    return hashlib.sha1("|".join(p or "" for p in parts).encode()).hexdigest()[:20]


def _iso(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(raw).astimezone(timezone.utc).isoformat(timespec="seconds")
        except ValueError:
            return None


def fetch_yahoo(ticker: str, company: str | None = None) -> list[dict]:
    try:
        r = requests.get(YAHOO_RSS.format(t=ticker), headers=_UA, timeout=15)
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception:
        return []
    out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        if not title or not _mentions(title, ticker, company):
            continue
        link = it.findtext("link") or ""
        out.append({"id": _hid(ticker, link or title), "ticker": ticker, "title": title,
                    "url": link, "source": "Yahoo Finance",
                    "published_at": _iso(it.findtext("pubDate"))})
    return out


def fetch_sec_8k(cik_to_ticker: dict[int, str]) -> list[dict]:
    try:
        r = requests.get(SEC_CURRENT, headers=_SEC_UA, timeout=20)
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in root.findall("a:entry", ns):
        title = e.findtext("a:title", default="", namespaces=ns)
        m = re.search(r"\((\d{6,10})\)", title)
        if not m or int(m.group(1)) not in cik_to_ticker:
            continue
        ticker = cik_to_ticker[int(m.group(1))]
        summary = e.findtext("a:summary", default="", namespaces=ns)
        items = re.findall(r"Item (\d\.\d\d)", summary)
        labels = [_8K_ITEMS.get(i, (f"Item {i}", "medium")) for i in items]
        sev = "high" if any(s == "high" for _, s in labels) else "medium"
        link_el = e.find("a:link", ns)
        link = link_el.get("href") if link_el is not None else ""
        out.append({"id": _hid("8k", link), "ticker": ticker,
                    "title": f"SEC 8-K：{'、'.join(l for l, _ in labels) or '重大事件揭露'}",
                    "url": link, "source": "SEC EDGAR",
                    "published_at": _iso(e.findtext("a:updated", default="", namespaces=ns)),
                    "severity": sev, "tags": ["sec_8k"] + [f"8k_{i}" for i in items]})
    return out


def load_cik_map(tickers: set[str]) -> dict[int, str]:
    db = Path(__file__).resolve().parents[2] / "backend" / "stock_valuation.db"
    try:
        c = sqlite3.connect(db)
        q = "SELECT cik, ticker FROM stock_cik WHERE cik IS NOT NULL AND ticker IN (%s)" % ",".join("?" * len(tickers))
        res = {int(cik): t for cik, t in c.execute(q, tuple(tickers)).fetchall()}
        c.close()
        return res
    except Exception:
        return {}


def poll(tickers: dict[str, str | None], quotes: dict[str, dict] | None = None,
         max_age_hours: float = 36) -> list[dict]:
    """抓一輪、寫庫，回傳「這輪才新出現」的新聞（已分類）。

    tickers: {ticker: 公司名}。quotes 用來記「新聞進來當下的價格」，事後才看得出市場有沒有反應。
    """
    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(lambda t: fetch_yahoo(t, tickers[t]), list(tickers)))
    items = [x for b in batches for x in b]
    items += fetch_sec_8k(load_cik_map(set(tickers)))

    now = datetime.now(timezone.utc)
    fresh: list[dict] = []
    with store.conn() as c:
        for it in items:
            pub = it.get("published_at")
            if pub:
                try:
                    if (now - datetime.fromisoformat(pub)).total_seconds() > max_age_hours * 3600:
                        continue   # 舊聞：feed 會一直帶著好幾天前的文章
                except ValueError:
                    pass
            if "severity" not in it:
                it["severity"], it["tags"] = classify(it["title"], it["ticker"], tickers.get(it["ticker"]))
            q = (quotes or {}).get(it["ticker"]) or {}
            it["price_at_fetch"] = q.get("price")
            it["change_pct_at_fetch"] = q.get("change_percent")
            it["fetched_at"] = store.now_iso()
            cur = c.execute(
                "INSERT OR IGNORE INTO news (id,ticker,title,url,source,published_at,fetched_at,severity,tags,"
                "price_at_fetch,change_pct_at_fetch) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (it["id"], it["ticker"], it["title"], it["url"], it["source"], pub, it["fetched_at"],
                 it["severity"], json.dumps(it["tags"]), it["price_at_fetch"], it["change_pct_at_fetch"]))
            if cur.rowcount:          # 另一個行程剛好先寫進去了就不算「新」
                fresh.append(it)
    return fresh
