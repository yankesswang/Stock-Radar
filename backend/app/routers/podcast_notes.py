"""
Podcast Notes — 財經 Podcast 筆記.

digital_KOL 負責整條 pipeline（掃描 RSS、語音轉錄、比照投資與財經模板整理），
完成後把結果寫進 data/podcast-notes/{episode_id}/note.json；這裡只讀不寫。
刻意不放進 data/finance-digest：戰情室與市場掃描會把那個資料夾當成判斷依據。

Endpoints:
  GET /api/podcast-notes                 — 所有 Podcast 筆記的精簡列表（新到舊）
  GET /api/podcast-notes/stocks/{ticker} — 一檔股票在各集 Podcast 裡被提到的段落與看法
  GET /api/podcast-notes/{episode_id}    — 一集 Podcast 筆記全文
"""
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ..brief_version import brief_version
from ..config import settings

router = APIRouter()

NOTES_DIR = settings.DATA_DIR / "podcast-notes"
DIGITAL_KOL_PODCASTS_DIR = Path.home() / "Project" / "digital_KOL" / "data" / "podcast_episodes"
DIGITAL_KOL_DB = Path.home() / "Project" / "digital_KOL" / "data" / "kol.db"
PODCAST_CONFIG = Path.home() / "Project" / "alpha_note" / "config" / "podcasts.json"
_ID_RE = re.compile(r"[A-Za-z0-9_-]{6,64}")
_SAME = {"GOOG": "GOOGL", "TSMC": "TSM"}


def _symbol(ticker: str) -> str:
    t = str(ticker or "").strip().upper()
    return _SAME.get(t, t)


def _read(episode_id: str) -> dict:
    if not _ID_RE.fullmatch(episode_id):
        raise HTTPException(status_code=400, detail="invalid episode id")
    try:
        return json.loads((NOTES_DIR / episode_id / "note.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=404, detail=f"no podcast note for {episode_id}") from e


def _notes() -> list[dict]:
    """全部 Podcast 筆記，新到舊。一篇壞掉不影響其他篇。"""
    out = []
    for path in NOTES_DIR.glob("*/note.json") if NOTES_DIR.is_dir() else []:
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(note, dict):
            out.append(note)
    return sorted(out, key=lambda n: (n.get("date") or "", n.get("updated_at") or ""), reverse=True)


def _note_symbols(note: dict) -> set[str]:
    symbols = {_symbol(t) for t in (note.get("tickers") or []) if t}
    for call in note.get("calls") or []:
        if isinstance(call, dict) and call.get("標的"):
            symbols.add(_symbol(call["標的"]))
    for sec in note.get("sections") or []:
        if isinstance(sec, dict) and sec.get("ticker"):
            symbols.add(_symbol(sec["ticker"]))
    symbols.discard("")
    return symbols


def _parse_duration_sec(raw) -> int:
    if raw is None or raw == "":
        return 0
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    text = str(raw).strip()
    if not text:
        return 0
    if ":" in text:
        try:
            parts = [float(p) for p in text.split(":")]
            total = 0.0
            for p in parts:
                total = total * 60 + p
            return int(total)
        except ValueError:
            return 0
    try:
        return max(0, int(float(text)))
    except ValueError:
        return 0


def _catalog_episodes(existing_ids: set[str]) -> list[dict]:
    """Read-only fallback from digital_KOL's kol.db (or synced catalog.json on remote machines)."""
    if not DIGITAL_KOL_DB.is_file() or not PODCAST_CONFIG.is_file():
        snap = NOTES_DIR / "catalog.json"
        if not snap.is_file():
            return []
        try:
            cached = json.loads(snap.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [
            item for item in (cached if isinstance(cached, list) else [])
            if isinstance(item, dict) and item.get("episode_id") and item["episode_id"] not in existing_ids
        ]
    try:
        shows = json.loads(PODCAST_CONFIG.read_text(encoding="utf-8")).get("podcasts", [])
    except (OSError, ValueError):
        return []
    by_feed: dict[str, dict] = {}
    for show in shows:
        sid, rss = show.get("id") or "", show.get("rss") or ""
        if sid and rss:
            fid = hashlib.sha256(f"{sid}\n{rss}".encode()).hexdigest()
            by_feed[fid] = show
    if not by_feed:
        return []
    try:
        con = sqlite3.connect(f"file:{DIGITAL_KOL_DB}?mode=ro", uri=True, timeout=2.0)
        try:
            placeholders = ",".join("?" for _ in by_feed)
            rows = con.execute(
                f"""SELECT id, feed_id, title, released_at, duration, source_url, audio_url
                    FROM podcast_episodes
                    WHERE feed_id IN ({placeholders})
                    ORDER BY released_at DESC, id DESC""",
                tuple(by_feed),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    out = []
    for eid, fid, title, released_at, duration, source_url, audio_url in rows:
        if not eid or eid in existing_ids or not _ID_RE.fullmatch(eid):
            continue
        show = by_feed[fid]
        out.append({
            "episode_id": eid,
            "title": title or "未命名集數",
            "source_title": title or "",
            "channel": show.get("name") or show.get("id") or "Podcast",
            "show_id": show.get("id") or "",
            "artwork": show.get("artwork") or "",
            "date": str(released_at or "")[:10],
            "duration_sec": _parse_duration_sec(duration),
            "topic": "",
            "updated_at": "",
            "tickers": [],
            "summary": "",
            "sections": 0,
            "url": source_url or audio_url or "",
            "audio_url": audio_url or "",
            "has_note": False,
        })
    return out


@router.get("")
def list_notes() -> dict:
    noted = [{
        **{k: note.get(k) for k in ("episode_id", "title", "source_title", "channel", "show_id", "artwork", "date", "duration_sec", "topic", "updated_at", "url", "audio_url")},
        "tickers": note.get("tickers") or [],
        "summary": (note.get("tldr") or {}).get("核心主張") or "",
        "sections": len(note.get("sections") or []),
        "brief_version": brief_version(note),
        "has_note": True,
    } for note in _notes()]
    existing = {i["episode_id"] for i in noted if i.get("episode_id")}
    items = noted + _catalog_episodes(existing)
    items.sort(key=lambda n: (n.get("date") or "", int(bool(n.get("has_note"))), n.get("updated_at") or ""), reverse=True)
    return {"items": items}


@router.get("/stocks/{ticker}")
def stock_notes(ticker: str) -> dict:
    """一檔股票：所有提到這檔的 Podcast 集數、講者看法與段落重點。"""
    symbol = _symbol(ticker)
    if not symbol:
        return {"mentions": []}
    names = {symbol, *(k for k, v in _SAME.items() if v == symbol)}
    word = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9])")
    mentions = []
    for note in _notes():
        if symbol not in _note_symbols(note):
            continue
        call = next(
            (c for c in (note.get("calls") or []) if isinstance(c, dict) and _symbol(c.get("標的") or "") == symbol),
            None,
        )
        points = [
            {"title": s.get("title") or "", "text": s.get("takeaway") or s.get("summary") or ""}
            for s in (note.get("sections") or [])
            if _symbol(s.get("ticker") or "") == symbol
            or word.search(f"{s.get('title') or ''} {s.get('summary') or ''} {s.get('takeaway') or ''}")
        ]
        mentions.append({
            **{k: note.get(k) for k in ("episode_id", "title", "channel", "artwork", "date")},
            "summary": (note.get("tldr") or {}).get("核心主張") or "",
            "call": call,
            "points": [p for p in points if p["text"]][:4],
        })
    return {"mentions": mentions}


@router.get("/{episode_id}/transcript")
def get_transcript(episode_id: str) -> dict:
    """回傳該集 Podcast 完整逐字稿（優先讀 podcast-notes 內的副本，若尚無則回退讀 digital_KOL 原始逐字稿）。"""
    if not _ID_RE.fullmatch(episode_id):
        raise HTTPException(status_code=400, detail="invalid episode id")
    for candidate in (
        NOTES_DIR / episode_id / "transcript.txt",
        DIGITAL_KOL_PODCASTS_DIR / episode_id / "transcript.txt",
    ):
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8")
            return {"episode_id": episode_id, "transcript": text, "chars": len(text)}
    raise HTTPException(status_code=404, detail=f"no transcript for {episode_id}")


@router.get("/{episode_id}")
def get_note(episode_id: str) -> dict:
    note = _read(episode_id)
    return {**note, "brief_version": brief_version(note)}
