"""
Finance Digest — 投資日報.
讀取 financial_digest 產生的每日報告 JSON（data/finance-digest/），供前端閱讀。

來源：financial_digest/scripts/digest-substack.ts 每天爬 Substack → claude 整理投資筆記
      → 寫入 data/finance-digest/{date}.json + index.json

Endpoints:
  GET /api/finance-digest            — 可用日期清單（新到舊）
  GET /api/finance-digest/latest     — 最新一份日報
  GET /api/finance-digest/by-ticker  — 依 ticker 查近 N 天提及該股的文章（War Room 溯源用）
  GET /api/finance-digest/recent     — 近 N 天所有文章的精簡列表（大盤敘事脈絡）
  GET /api/finance-digest/prices/{ticker} — 筆記裡嵌的走勢圖（一年日 K；沒收錄的股票也有）
  GET /api/finance-digest/{date}     — 指定日期的日報（YYYY-MM-DD），每篇附 check（查證結果，沒有就是 null）
"""
import json
import re
import time
from datetime import date as date_cls, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from src.analysis.note_check import load_check, note_tickers
from src.quotes import get_daily

from ..config import settings

router = APIRouter()

DIGEST_DIR = settings.DATA_DIR / "finance-digest"
RAW_ARTICLES_DIR = Path.home() / ".yt-digest" / "finance-raw"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SOURCE_RE = re.compile(r"\s*>\s*📖\s*來源：([^（\n]+)（")

_IMAGE_RE = re.compile(r'!\[[^\n]*?\]\(\s*(https://[^\s)]+)(?:\s+"[^"\n]*")?\s*\)')


def _cover_url(item: dict) -> str | None:
    match = _IMAGE_RE.search(item.get("content") or "")
    return match[1] if match else None


TLDR_MAX = 600           # by-ticker / recent 只回截斷 TLDR，全文請走 url 或 /{date}
_CACHE_TTL = 300.0       # 5 分鐘：digest 一天只更新一次，快取幾乎零成本
_cache: dict[str, tuple[float, list[dict]]] = {}


def _list_dates() -> list[str]:
    if not DIGEST_DIR.exists():
        return []
    dates = [p.stem for p in DIGEST_DIR.glob("*.json") if _DATE_RE.match(p.stem)]
    dates.sort(reverse=True)
    return dates


def _truncate(text: str, limit: int = TLDR_MAX) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def load_recent_items(days: int = 21) -> list[dict]:
    """近 N 天所有 digest 文章的精簡 dict（不含 content 全文），新到舊。

    防禦式：缺檔 / 壞 JSON / 結構異常都跳過該日，絕不 raise。
    scripts/war_room.py 與 market_scan.py 直接 import 此函式（不打自己的 HTTP）。
    """
    days = max(1, min(int(days or 21), 365))
    key = f"recent:{days}"
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]

    cutoff = date_cls.today() - timedelta(days=days)
    items: list[dict] = []
    for d in _list_dates():
        try:
            if date_cls.fromisoformat(d) < cutoff:
                continue
            with open(DIGEST_DIR / f"{d}.json", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:
            continue  # 壞 JSON / 讀不到 → 跳過該日，不影響其他天
        if not isinstance(payload, dict):
            continue
        for it in payload.get("items") or []:
            if not isinstance(it, dict):
                continue
            raw_tickers = it.get("tickers") or note_tickers(it)
            tickers = [
                str(t).strip().upper()
                for t in raw_tickers
                if str(t).strip()
            ]
            items.append({
                "date": d,
                "title": it.get("title") or "",
                "sector": it.get("sector") or "",
                "url": it.get("url") or "",
                "cover_url": _cover_url(it),
                "source": m[1].strip() if (m := _SOURCE_RE.match(it.get("content") or "")) else "",
                "tickers": tickers,
                "tldr": _truncate(it.get("tldr") or ""),
                "has_note": True,
            })
    _cache[key] = (now, items)
    return items


def _raw_articles(existing_urls: set[str], cutoff: date_cls) -> list[dict]:
    """Read-only fallback from ~/.yt-digest/finance-raw/*.md for fetched articles not yet in finance-digest."""
    if not RAW_ARTICLES_DIR.is_dir():
        return []
    by_url: dict[str, dict] = {}
    for path in sorted(RAW_ARTICLES_DIR.glob("*.md"), reverse=True):
        try:
            head = path.read_text(encoding="utf-8", errors="ignore")[:1200]
        except OSError:
            continue
        m_url = re.search(r'^url:\s*"?([^"\n]+)"?', head, re.M)
        url = m_url.group(1).strip() if m_url else ""
        if not url or url in existing_urls or url in by_url:
            continue
        m_date = re.search(r'^date:\s*"?(\d{4}-\d{2}-\d{2})"?', head, re.M)
        d = m_date.group(1) if m_date else (path.name[:10] if _DATE_RE.match(path.name[:10]) else "")
        if d:
            try:
                if date_cls.fromisoformat(d) < cutoff:
                    continue
            except ValueError:
                pass
        m_title = re.search(r'^title:\s*"?([^"\n]+)"?', head, re.M)
        m_src = re.search(r'^source:\s*"?([^"\n]+)"?', head, re.M)
        m_sec = re.search(r'^sector:\s*"?([^"\n]+)"?', head, re.M)
        tickers = re.findall(r'^\s+-\s+([A-Z]{1,5}(?:[.-][A-Z]{1,3})?)\s*$', head, re.M)
        by_url[url] = {
            "date": d,
            "title": (m_title.group(1).strip() if m_title else path.stem),
            "sector": (m_sec.group(1).strip() if m_sec else ""),
            "url": url,
            "cover_url": None,
            "source": (m_src.group(1).strip() if m_src else ""),
            "tickers": list(dict.fromkeys(tickers)),
            "tldr": "",
            "has_note": False,
        }
    return list(by_url.values())


def _load(date: str) -> dict:
    if not _DATE_RE.match(date):
        raise HTTPException(status_code=400, detail="invalid date format")
    path = DIGEST_DIR / f"{date}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"no digest for {date}")
    with open(path, encoding="utf-8") as f:
        payload = json.load(f)
    # 查證結果另外存檔：digest 每輪會整筆重寫 items，寫在裡面會被蓋掉
    for item in payload.get("items") or []:
        item["cover_url"] = _cover_url(item)
        item["check"] = load_check(item)
        # 早期筆記的 tickers 是空的，代號寫在內文夾的 frontmatter 裡
        item["tickers"] = item.get("tickers") or note_tickers(item)
    return payload


@router.get("")
def list_digests() -> dict:
    return {"dates": _list_dates()}


@router.get("/latest")
def latest_digest() -> dict:
    dates = _list_dates()
    if not dates:
        raise HTTPException(status_code=404, detail="no digests yet")
    return _load(dates[0])


_TICKER_RE = re.compile(r"^[A-Z]{1,5}(?:[.-][A-Z]{1,3})?$")
PRICE_DIR = DIGEST_DIR / "prices"
_INDEXES = {"SPX": "^GSPC", "NDX": "^NDX", "SOX": "^SOX", "DJI": "^DJI", "VIX": "^VIX"}     # 筆記寫的代號 → Yahoo 的


@router.get("/prices/{ticker}")
def note_prices(ticker: str) -> dict:
    """一年日 K。日期直接給 YYYY-MM-DD；當天那根還沒結算時，收盤用最新報價。

    抓到就存檔；Yahoo 限流或斷線時回存檔的舊資料（最後一根的日期看得出是哪天的）。
    """
    t = ticker.upper()
    if not _TICKER_RE.match(t):
        raise HTTPException(status_code=400, detail="invalid ticker")
    path = PRICE_DIR / f"{t}.json"
    try:
        saved, age = json.loads(path.read_text(encoding="utf-8")), time.time() - path.stat().st_mtime
    except (OSError, ValueError):
        saved, age = None, 0.0
    if saved and age < _CACHE_TTL:
        return saved
    try:
        out = get_daily(_INDEXES.get(t, t))
    except Exception as e:
        if saved:
            return saved
        raise HTTPException(status_code=502, detail="price source unavailable") from e
    if not out:
        raise HTTPException(status_code=404, detail=f"no prices for {t}")
    out.pop("adjusted")                  # 圖上要對得到作者寫的價位，用沒還原股利的
    PRICE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{time.monotonic_ns()}.tmp")
    tmp.write_text(json.dumps(out), encoding="utf-8")
    tmp.replace(path)
    return out


@router.get("/by-ticker")
def digest_by_ticker(
    tickers: str = Query("", description="逗號分隔 ticker 清單，如 NVDA,META"),
    days: int = Query(21, ge=1, le=365, description="回溯天數"),
) -> dict:
    """近 N 天內提及各 ticker 的 digest 文章（只回截斷 TLDR，不回 content 全文）。

    給 War Room 前端做「📰 財經 DIGEST」溯源 chip 的批次判定，也給 agent curl。
    """
    _same = {"GOOG": "GOOGL", "TSMC": "TSM"}
    wanted = [t.strip().upper() for t in (tickers or "").split(",") if t.strip()]
    result: dict[str, list[dict]] = {t: [] for t in wanted}
    if wanted:
        wanted_by_canon: dict[str, list[str]] = {}
        for t in wanted:
            wanted_by_canon.setdefault(_same.get(t, t), []).append(t)
        for item in load_recent_items(days):
            item_canons = {_same.get(t, t) for t in item["tickers"]}
            hit_canons = item_canons.intersection(wanted_by_canon)
            if not hit_canons:
                continue
            entry = {
                "date": item["date"],
                "title": item["title"],
                "sector": item["sector"],
                "source": item["source"],
                "url": item["url"],
                "tldr": item["tldr"],
            }
            for canon in hit_canons:
                for t in wanted_by_canon[canon]:
                    result[t].append(entry)
    return {
        "days": days,
        "items": result,
        "tickers_with_news": [t for t in wanted if result[t]],
    }


@router.get("/recent")
def recent_digests(days: int = Query(7, ge=1, le=365), include_unnoted: bool = Query(False)) -> dict:
    """近 N 天所有 digest 文章的精簡列表 — 給 agent 當大盤敘事脈絡；include_unnoted=true 供前端一併列出尚無筆記的原文。"""
    items = list(load_recent_items(days))
    if include_unnoted:
        cutoff = date_cls.today() - timedelta(days=max(1, min(int(days or 7), 365)))
        existing = {i["url"] for i in items if i.get("url")}
        items.extend(_raw_articles(existing, cutoff))
        items.sort(key=lambda n: (n.get("date") or "", int(bool(n.get("has_note")))), reverse=True)
    return {"days": days, "count": len(items), "items": items}


@router.get("/{date}")
def get_digest(date: str) -> dict:
    return _load(date)
