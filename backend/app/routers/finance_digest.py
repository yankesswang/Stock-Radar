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
import hashlib
import html
import json
import os
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date as date_cls, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from src.analysis.note_check import load_check, note_tickers
from src.quotes import get_daily

from ..config import settings
from .earnings import _fetch_earnings, _load_registry

router = APIRouter()

DIGEST_DIR = settings.DATA_DIR / "finance-digest"
RAW_ARTICLES_DIR = Path.home() / ".yt-digest" / "finance-raw"
ARTICLE_FEEDS_PATH = settings.PROJECT_ROOT / "backend" / "article_feeds.json"
RSS_CACHE_PATH = DIGEST_DIR / "rss_catalog.json"
COVERS_PATH = DIGEST_DIR / "covers.json"
_RSS_TTL = 900.0  # 15 分鐘快取 RSS 目錄，避免每次開頁都打外部網路
_TAG_RE = re.compile(r"<[^>]+>")
_VAULT_SKIP_DIRS = {"Stock Digest", "財報筆記", "_Archive", ".trash", ".obsidian"}
_HOST_SOURCE = {
    "mimivsjames2.substack.com": "MimiVsJames",
    "mimivsjames.substack.com": "MimiVsJames",
    "www.fomosoc.com": "FOMO SOC",
    "fomosoc.com": "FOMO SOC",
    "fomosoc.substack.com": "FOMO SOC",
    "mviewpoint.substack.com": "Market Viewpoint",
    "vincentcwyu.substack.com": "Vincent Yu",
}
_vault_cache: tuple[float, list[dict], dict[str, Path]] | None = None


def _vault_invest_dir() -> Path | None:
    for candidate in (
        settings.OBSIDIAN_VAULT_DIR,
        os.environ.get("VAULT_ROOT", ""),
        str(Path.home() / "Documents" / "arthurwang_DB"),
    ):
        if not candidate:
            continue
        p = Path(candidate).expanduser() / "投資"
        if p.is_dir():
            return p
    return None


def _source_from_url(url: str, fallback: str = "") -> str:
    host = (urlsplit(url).hostname or "").lower()
    if host in _HOST_SOURCE or "mimivsjames" in host or "mimivsjanes" in host:
        return _HOST_SOURCE.get(host, "MimiVsJames")
    if fallback:
        low = fallback.lower()
        if "mimivsjames" in low or "mimivsjanes" in low:
            return "MimiVsJames"
        if "market viewpoint" in low or "m觀點" in low:
            return "Market Viewpoint"
        if "fomo soc" in low or "fomosoc" in low:
            return "FOMO SOC"
        return fallback
    if host.endswith(".substack.com"):
        return host.removesuffix(".substack.com")
    return host.removeprefix("www.")


def _parse_vault_head(path: Path, root: Path) -> dict | None:
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:1800]
    except OSError:
        return None
    if not head.startswith("---"):
        return None
    end_fm = head.find("\n---", 3)
    if end_fm < 0:
        return None
    fm = head[3:end_fm]
    body_head = head[end_fm + 4:]
    m_url = re.search(r'^url:\s*"?([^"\n]+)"?', fm, re.M)
    url = m_url.group(1).strip() if m_url else ""
    if not url:
        return None
    m_title = re.search(r'^title:\s*"?([^"\n]+)"?', fm, re.M)
    m_date = re.search(r'^date:\s*"?(\d{4}-\d{2}-\d{2})"?', fm, re.M)
    m_src = re.search(r'^source:\s*"?([^"\n]+)"?', fm, re.M)
    m_sec = re.search(r'^sector:\s*"?([^"\n]+)"?', fm, re.M)
    d = m_date.group(1) if m_date else (path.name[:10] if _DATE_RE.match(path.name[:10]) else "")
    tickers: list[str] = []
    m_stocks = re.search(r"^stocks:\s*\n((?:[ \t]+-[^\n]+\n?)+)", fm, re.M)
    if m_stocks:
        for t in re.findall(r"^\s*-\s*[\"']?([A-Z]{1,5}(?:[.-][A-Z]{1,3})?)[\"']?\s*$", m_stocks.group(1), re.M):
            if t not in tickers:
                tickers.append(t)
    m_claim = re.search(r"-\s+\*\*核心主張\*\*[：:]\s*([^\n]+)", body_head)
    tldr = m_claim.group(1).strip() if m_claim else ""
    rel = str(path.relative_to(root))
    vault_id = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:16]
    source = _source_from_url(url, m_src.group(1).strip() if m_src else "")
    return {
        "vault_id": vault_id,
        "date": d,
        "title": (m_title.group(1).strip() if m_title else path.stem),
        "sector": (m_sec.group(1).strip() if m_sec else (path.parent.name if path.parent != root else "")),
        "url": url,
        "cover_url": None,
        "source": source,
        "tickers": tickers,
        "tldr": _truncate(tldr, 300),
        "has_note": True,
    }


def _load_vault_articles() -> tuple[list[dict], dict[str, Path]]:
    """掃描 Obsidian 投資/ 底下全部含 url 的整理筆記（MimiVsJames、FOMO SOC、Market Viewpoint、Vincent Yu 等），帶 5 分鐘快取。"""
    global _vault_cache
    now = time.monotonic()
    if _vault_cache and now - _vault_cache[0] < _CACHE_TTL:
        return _vault_cache[1], _vault_cache[2]
    root = _vault_invest_dir()
    if root is None:
        return [], {}
    items: list[dict] = []
    by_id: dict[str, Path] = {}
    for path in root.rglob("*.md"):
        if any(part in _VAULT_SKIP_DIRS for part in path.relative_to(root).parts[:-1]):
            continue
        meta = _parse_vault_head(path, root)
        if not meta:
            continue
        by_id[meta["vault_id"]] = path
        items.append(meta)
    items.sort(key=lambda n: (n.get("date") or "", n.get("title") or ""), reverse=True)
    _vault_cache = (now, items, by_id)
    return items, by_id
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


_earnings_cache: dict[str, tuple[float, str | None]] = {}


def _next_earnings(ticker: str, reported: str | None, stored: str | None) -> str | None:
    hit = _earnings_cache.get(ticker)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    try:
        events = _fetch_earnings(ticker, ticker, reported, stored) or []
    except Exception:
        return None             # 暫時抓不到不快取，下次再試
    day = min((e["date"] for e in events if e.get("status") == "upcoming"), default=None)
    _earnings_cache[ticker] = (time.time(), day)
    return day


@router.get("/board")
def note_board(tickers: str = Query(..., description="逗號分隔"), since: str = Query("", description="發文日 YYYY-MM-DD")) -> dict:
    """「操作速覽」每檔旁邊的市場數據。收盤價跟走勢圖同一份日 K，兩邊數字才對得起來；抓不到的那檔不回。"""
    wanted = list(dict.fromkeys(t.strip().upper() for t in tickers.split(",") if _TICKER_RE.match(t.strip().upper())))[:40]
    reported, stored = _load_registry()

    def one(t: str) -> dict | None:
        try:
            bars = note_prices(t)["bars"]
        except HTTPException:
            return None
        last = bars[-1]
        pct = lambda base: round((last["close"] / base - 1) * 100, 1)   # noqa: E731
        # 發文日當天或之前最近一個收盤；之後還沒有新的交易日就不算
        base = next((b for b in reversed(bars) if b["time"] <= since), None) if since else None
        return {
            "price": round(last["close"], 2), "as_of": last["time"],
            "change": pct(bars[-2]["close"]) if len(bars) > 1 else None,
            "since": pct(base["close"]) if base and base is not last else None,
            "from_high": pct(max(b["high"] for b in bars)),
            "earnings": _next_earnings(t, reported.get(t), stored.get(t)),
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = dict(zip(wanted, pool.map(one, wanted)))
    return {"items": {t: r for t, r in rows.items() if r}}


@router.get("/by-ticker")
def digest_by_ticker(
    tickers: str = Query("", description="逗號分隔 ticker 清單，如 NVDA,META"),
    days: int = Query(21, ge=1, le=3650, description="回溯天數"),
    include_vault: bool = Query(False, description="是否一併查詢 Obsidian 歷史投資筆記"),
) -> dict:
    """近 N 天內提及各 ticker 的 digest 文章（只回截斷 TLDR，不回 content 全文）。

    給 War Room 前端做「📰 財經 DIGEST」溯源 chip 的批次判定，也給個股頁與 agent 查詢。
    """
    _same = {"GOOG": "GOOGL", "TSMC": "TSM"}
    wanted = [t.strip().upper() for t in (tickers or "").split(",") if t.strip()]
    result: dict[str, list[dict]] = {t: [] for t in wanted}
    if wanted:
        wanted_by_canon: dict[str, list[str]] = {}
        for t in wanted:
            wanted_by_canon.setdefault(_same.get(t, t), []).append(t)
        pool = list(load_recent_items(min(days, 365)))
        if include_vault:
            cutoff = date_cls.today() - timedelta(days=days)
            seen = {_norm_url(i.get("url") or "") for i in pool if i.get("url")}
            vault_items, _ = _load_vault_articles()
            for vi in vault_items:
                norm = _norm_url(vi.get("url") or "")
                if norm and norm in seen:
                    continue
                d = vi.get("date") or ""
                if d:
                    try:
                        if date_cls.fromisoformat(d) < cutoff:
                            continue
                    except ValueError:
                        pass
                pool.append(vi)
        for item in pool:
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
                **({"vault_id": item["vault_id"]} if item.get("vault_id") else {}),
            }
            for canon in hit_canons:
                for t in wanted_by_canon[canon]:
                    result[t].append(entry)
        for t in result:
            result[t].sort(key=lambda e: e.get("date") or "", reverse=True)
    return {
        "days": days,
        "items": result,
        "tickers_with_news": [t for t in wanted if result[t]],
    }


def _norm_url(url: str) -> str:
    return (url or "").split("?", 1)[0].split("#", 1)[0].rstrip("/").lower()


def _load_covers() -> dict[str, dict[str, str]]:
    """RSS 給的封面：posts＝文章網址 → 該篇封面，sources＝來源名稱 → 該刊物的封面圖。"""
    try:
        saved = json.loads(COVERS_PATH.read_text(encoding="utf-8"))
        return {"posts": dict(saved["posts"]), "sources": dict(saved["sources"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"posts": {}, "sources": {}}


def _save_covers(fresh: list[dict]) -> None:
    """RSS 只留最近 20 篇，所以逐次累積，文章掉出 RSS 之後封面還在。"""
    covers = _load_covers()
    before = json.dumps(covers)
    for item in fresh:
        if item.get("cover_url"):
            covers["posts"][_norm_url(item["url"])] = item["cover_url"]
        if item.get("source_cover_url"):
            covers["sources"][item["source"]] = item["source_cover_url"]
    if json.dumps(covers) == before:
        return
    tmp = COVERS_PATH.with_suffix(f".{time.monotonic_ns()}.tmp")
    tmp.write_text(json.dumps(covers, ensure_ascii=False), encoding="utf-8")
    tmp.replace(COVERS_PATH)


def _with_covers(items: list[dict]) -> list[dict]:
    """筆記內文沒有圖的，補上文章自己的封面；再沒有就由前端退回刊物封面（source_cover_url）。"""
    covers = _load_covers()
    out = []
    for item in items:
        source = item.get("source") or _source_from_url(item.get("url") or "", "")
        out.append({
            **item,
            "cover_url": item.get("cover_url") or covers["posts"].get(_norm_url(item.get("url") or "")),
            # 「Market Viewpoint (M觀點)」跟「Market Viewpoint」是同一個刊物
            "source_cover_url": covers["sources"].get(source) or covers["sources"].get(source.split(" (")[0]),
        })
    return out


def _parse_feed_one(feed: dict) -> list[dict]:
    name = str(feed.get("name") or "").strip()
    rss = str(feed.get("rss") or "").strip()
    if not rss:
        return []
    try:
        req = urllib.request.Request(rss, headers={"User-Agent": "Stock-Radar/1.0"})
        raw = urllib.request.urlopen(req, timeout=8).read()
        root = ElementTree.fromstring(raw)
    except Exception:
        return []
    out: list[dict] = []
    source_cover = (root.findtext("./channel/image/url") or "").strip()
    for item in root.findall(".//item"):
        link = (item.findtext("link") or "").strip()
        title = html.unescape((item.findtext("title") or "").strip())
        if not link or not title:
            continue
        pub_date = ""
        raw_date = (item.findtext("pubDate") or "").strip()
        if raw_date:
            try:
                dt = parsedate_to_datetime(raw_date)
                dt = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(ZoneInfo("Asia/Taipei"))
                pub_date = dt.date().isoformat()
            except (ValueError, OverflowError):
                pass
        desc = html.unescape(_TAG_RE.sub(" ", item.findtext("description") or "")).strip()
        desc = re.sub(r"\s+", " ", desc)
        enc = item.find("enclosure")
        cover = (enc.get("url") or "").strip() if enc is not None else None
        out.append({
            "date": pub_date,
            "title": title,
            "sector": "",
            "url": link,
            "cover_url": cover or None,
            "source_cover_url": source_cover or None,
            "source": name,
            "tickers": [],
            "tldr": _truncate(desc, 260),
            "has_note": False,
        })
    return out


def _load_rss_catalog() -> list[dict]:
    """讀取各訂閱作者（MimiVsJames、FOMO SOC、Market Viewpoint、Vincent Yu 等）RSS 最新文章，帶 15 分鐘檔案快取。"""
    if not ARTICLE_FEEDS_PATH.is_file():
        return []
    now = time.time()
    saved: list[dict] | None = None
    try:
        if RSS_CACHE_PATH.is_file():
            age = now - RSS_CACHE_PATH.stat().st_mtime
            saved = json.loads(RSS_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, list) and age < _RSS_TTL:
                return saved
    except (OSError, ValueError):
        saved = None
    try:
        feeds = json.loads(ARTICLE_FEEDS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return saved or []
    if not isinstance(feeds, list) or not feeds:
        return saved or []
    fresh: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(4, len(feeds))) as pool:
        for batch in pool.map(_parse_feed_one, feeds):
            fresh.extend(batch)
    if fresh:
        # covers_only 的刊物只借它的封面，不把原文列進筆記庫
        covers_only = {f.get("name") for f in feeds if f.get("covers_only")}
        found, fresh = fresh, [i for i in fresh if i["source"] not in covers_only]
        try:
            DIGEST_DIR.mkdir(parents=True, exist_ok=True)
            _save_covers(found)
            tmp = RSS_CACHE_PATH.with_suffix(f".{time.monotonic_ns()}.tmp")
            tmp.write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
            tmp.replace(RSS_CACHE_PATH)
        except OSError:
            pass
        return fresh
    return saved or []


@router.get("/vault/{vault_id}")
def get_vault_note(vault_id: str) -> dict:
    """讀取一篇 Obsidian 投資/ 底下的完整筆記，格式與 /api/finance-digest/{date} 的單篇 item 一致。"""
    if not re.fullmatch(r"[0-9a-f]{16}", vault_id):
        raise HTTPException(status_code=400, detail="invalid vault id")
    items, by_id = _load_vault_articles()
    path = by_id.get(vault_id)
    meta = next((i for i in items if i["vault_id"] == vault_id), None)
    if not path or not path.is_file() or not meta:
        raise HTTPException(status_code=404, detail="vault note not found")
    content = path.read_text(encoding="utf-8", errors="ignore")
    item = {
        **meta,
        "content": content,
        "cover_url": _cover_url({"content": content}),
    }
    item["check"] = load_check(item)
    item["tickers"] = item.get("tickers") or note_tickers(item)
    return item


@router.get("/recent")
def recent_digests(days: int = Query(7, ge=1, le=3650), include_unnoted: bool = Query(False)) -> dict:
    """近 N 天所有 digest 文章的精簡列表 — 給 agent 當大盤敘事脈絡；include_unnoted=true 供前端一併列出歷史 Obsidian 投資筆記與各作者 RSS 原文。"""
    items = list(load_recent_items(min(days, 365)))
    if include_unnoted:
        cutoff = date_cls.today() - timedelta(days=max(1, min(int(days or 7), 3650)))
        existing = {_norm_url(i["url"]) for i in items if i.get("url")}
        vault_items, _ = _load_vault_articles()
        rss_items = _load_rss_catalog()
        raw_items = _raw_articles(existing, cutoff)
        drafts = {id(i) for i in raw_items}
        real = {(i.get("date"), _norm_url(i.get("url") or "")) for i in [*vault_items, *rss_items]}
        for extra in [*vault_items, *raw_items, *rss_items]:
            norm = _norm_url(extra.get("url") or "")
            if not norm or norm in existing:
                continue
            # 模型寫的草稿有時把網址抄短了（/p/m362ne），同一天有更長的真網址就是同一篇
            if id(extra) in drafts and any(d == extra.get("date") and u.startswith(norm) for d, u in real):
                continue
            d = extra.get("date") or ""
            if d:
                try:
                    if date_cls.fromisoformat(d) < cutoff:
                        continue
                except ValueError:
                    pass
            existing.add(norm)
            items.append(extra)
        items.sort(key=lambda n: (n.get("date") or "", int(bool(n.get("has_note")))), reverse=True)
        items = _with_covers(items)
    return {"days": days, "count": len(items), "items": items}


@router.get("/{date}")
def get_digest(date: str) -> dict:
    return _load(date)
