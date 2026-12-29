"""
Video Notes — 財經影片筆記（YouTube）.

digital_KOL 負責整條 pipeline（抓片、轉錄、整理、截圖），完成後把結果寫進
data/video-notes/{video_id}/note.json 與同資料夾的截圖；這裡只讀不寫。
刻意不放進 data/finance-digest：戰情室與市場掃描會把那個資料夾當成判斷依據。

Endpoints:
  GET /api/video-notes                         — 所有筆記的精簡列表（新到舊）
  GET /api/video-notes/stocks                  — 有畫價位的每一檔
  GET /api/video-notes/stocks/{ticker}         — 一檔股票：最新價位＋每支影片的說法
  GET /api/video-notes/levels/{ticker}         — 這檔最新一次畫在圖上的支撐壓力
  GET /api/video-notes/{video_id}              — 一篇筆記全文
  GET /api/video-notes/{video_id}/images/{name} — 影片截圖
"""
import json
import re
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..brief_version import brief_version
from ..config import settings

router = APIRouter()

# The publisher in digital_KOL uses this same list. Keep archived notes reachable by direct link.
CHANNELS = frozenset(json.loads((settings.PROJECT_ROOT / "backend/video_channels.json").read_text(encoding="utf-8")))
NOTES_DIR = settings.DATA_DIR / "video-notes"
YT_CATALOG_DB = Path.home() / "Project" / "digital_KOL" / "data" / "yt_studio" / "yt_automation.db"
_ID_RE = re.compile(r"[A-Za-z0-9_-]{6,20}")
_IMAGE_RE = re.compile(r"[A-Za-z0-9_-]+\.jpg")


def _read(video_id: str) -> dict:
    if not _ID_RE.fullmatch(video_id):
        raise HTTPException(status_code=400, detail="invalid video id")
    try:
        return json.loads((NOTES_DIR / video_id / "note.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=404, detail=f"no note for {video_id}") from e


def _fmt_upload_date(raw: str | None) -> str:
    s = str(raw or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def _catalog_videos(existing_ids: set[str]) -> list[dict]:
    """Read-only fallback from digital_KOL's yt_automation.db (or synced catalog.json on remote machines)."""
    if not YT_CATALOG_DB.is_file() or not CHANNELS:
        snap = NOTES_DIR / "catalog.json"
        if not snap.is_file():
            return []
        try:
            cached = json.loads(snap.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [
            item for item in (cached if isinstance(cached, list) else [])
            if isinstance(item, dict) and item.get("video_id") and item["video_id"] not in existing_ids
        ]
    try:
        con = sqlite3.connect(f"file:{YT_CATALOG_DB}?mode=ro", uri=True, timeout=2.0)
        try:
            placeholders = ",".join("?" for _ in CHANNELS)
            rows = con.execute(
                f"""SELECT v.id, v.title, c.name, v.upload_date, v.duration_sec
                    FROM videos v JOIN channels c ON c.id = v.channel_id
                    WHERE c.name IN ({placeholders})
                    ORDER BY v.upload_date DESC, v.id DESC""",
                tuple(CHANNELS),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    out = []
    for vid, title, channel, upload_date, duration_sec in rows:
        if not vid or vid in existing_ids or not _ID_RE.fullmatch(vid):
            continue
        out.append({
            "video_id": vid,
            "title": title or vid,
            "channel": channel or "",
            "date": _fmt_upload_date(upload_date),
            "topic": "",
            "updated_at": "",
            "tickers": [],
            "summary": "",
            "images": 0,
            "duration_sec": int(duration_sec or 0),
            "url": f"https://www.youtube.com/watch?v={vid}",
            "has_note": False,
        })
    return out


@router.get("")
def list_notes() -> dict:
    noted = [{
        **{k: note.get(k) for k in ("video_id", "title", "channel", "date", "topic", "updated_at")},
        "tickers": note.get("tickers") or [],
        "summary": (note.get("tldr") or {}).get("核心主張") or "",
        "images": sum(len(s.get("images") or []) for s in note.get("sections") or []),
        "url": note.get("url") or f"https://www.youtube.com/watch?v={note.get('video_id')}",
        "brief_version": brief_version(note),
        "has_note": True,
    } for note in _notes()]
    existing = {i["video_id"] for i in noted if i.get("video_id")}
    items = noted + _catalog_videos(existing)
    items.sort(key=lambda n: (n.get("date") or "", int(bool(n.get("has_note"))), n.get("updated_at") or ""), reverse=True)
    return {"items": items}


def _notes() -> list[dict]:
    """全部筆記，新到舊。一篇壞掉不影響其他篇。"""
    out = []
    for path in NOTES_DIR.glob("*/note.json") if NOTES_DIR.is_dir() else []:
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(note, dict) and str(note.get("channel") or "").strip() in CHANNELS:
            out.append(note)
    return sorted(out, key=lambda n: (n.get("date") or "", n.get("updated_at") or ""), reverse=True)


_SAME = {"GOOG": "GOOGL", "TSMC": "TSM"}      # 同一家公司、價格幾乎一樣的兩種寫法（BRK.A／BRK.B 差 1500 倍，不能併）


def _symbol(ticker: str) -> str:
    t = str(ticker).upper()
    return _SAME.get(t, t)


def _levels(notes: list[dict]) -> dict[str, dict]:
    """每檔最新一次畫在圖上的價位。notes 要新到舊；整張面板都沒讀準的不算。"""
    latest: dict[str, dict] = {}
    for note in notes:
        for stock in note.get("chart_levels") or []:
            if any(b.get("confirmed") for b in stock.get("bands") or []) or stock.get("triggers"):
                latest.setdefault(_symbol(stock["symbol"]), {
                    **{k: note.get(k) for k in ("video_id", "title", "channel", "date", "url")}, **stock})
    return latest


def _covers(note: dict, symbol: str) -> bool:
    drawn = [s["symbol"] for s in note.get("chart_levels") or []]
    return symbol in {_symbol(t) for t in [*drawn, *(note.get("tickers") or [])]}


@router.get("/levels/{ticker}")
def ticker_levels(ticker: str) -> dict:
    """沒有就回 {"levels": null}：個股頁每檔都會問，大多數股票本來就沒有。"""
    return {"levels": _levels(_notes()).get(_symbol(ticker))}


@router.get("/stocks")
def drawn_stocks() -> dict:
    """有畫價位的每一檔，談到它的影片多的排前面。"""
    notes = _notes()
    items = [{"symbol": symbol, "price": s["price"], "date": s["date"], "bands": s["bands"],
              "videos": sum(_covers(n, symbol) for n in notes)}
             for symbol, s in _levels(notes).items() if s.get("bands")]
    return {"items": sorted(items, key=lambda i: (-i["videos"], i["symbol"]))}


@router.get("/stocks/{ticker}")
def stock_notes(ticker: str) -> dict:
    """一檔股票：最新價位，加上每支影片裡談到它的段落。"""
    symbol, notes, mentions = _symbol(ticker), _notes(), []
    names = {symbol, *(k for k, v in _SAME.items() if v == symbol)}
    word = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9])")
    for note in notes:
        if not _covers(note, symbol):
            continue
        points = [{"title": s.get("title") or "", "text": s.get("takeaway") or s.get("summary") or ""}
                  for s in note.get("sections") or []
                  if _symbol(s.get("ticker") or "") == symbol or word.search(f"{s.get('title')} {s.get('summary')}")]
        mentions.append({**{k: note.get(k) for k in ("video_id", "title", "channel", "date")},
                         "points": [p for p in points if p["text"]][:4]})
    levels = _levels(notes).get(symbol)
    return {"levels": {**levels, "symbol": symbol} if levels else None, "mentions": mentions}


@router.get("/{video_id}")
def get_note(video_id: str) -> dict:
    note = _read(video_id)
    return {**note, "brief_version": brief_version(note)}


@router.get("/{video_id}/images/{name}")
def get_image(video_id: str, name: str) -> FileResponse:
    path = NOTES_DIR / video_id / name
    if not _ID_RE.fullmatch(video_id) or not _IMAGE_RE.fullmatch(name) or not path.is_file():
        raise HTTPException(status_code=404, detail="no such image")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
