"""筆記的自動畫重點。挑選標準在 highlight_spans.py（與 paper_atlas、digital_KOL 共用）。

影片與 Podcast 的重點由 digital_KOL 挑好，寫在 note.json 的 highlights；
投資文章在這裡挑，存 data/finance-digest/marks/{網址雜湊}.json。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from .highlight_spans import COLORS, choose, markdown_rows, plain

DATA = Path(__file__).resolve().parents[2] / "data"
MODEL = os.environ.get("NOTE_MARKS_MODEL", "qwen4-35b-a3b")
SYSTEM = "你是投資筆記的編輯，負責畫重點。只輸出 JSON。"
_FOLDERS = {"video": "video-notes", "podcast": "podcast-notes"}


def finance_key(item: dict) -> str:
    """同前端 noteReads.js 的 financeReadKey。"""
    url = re.split(r"[?#]", item.get("url") or "")[0].rstrip("/").lower()
    return f"finance:{url or item.get('title')}"


def _path(key: str) -> Path | None:
    kind, _, name = key.partition(":")
    if kind == "finance":
        return DATA / "finance-digest" / "marks" / f"{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"
    if kind in _FOLDERS and re.fullmatch(r"[A-Za-z0-9_-]{6,64}", name):
        return DATA / _FOLDERS[kind] / name / "note.json"
    return None


def _read(key: str) -> dict:
    path = _path(key)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def stored(key: str) -> list[dict] | None:
    """這篇自動畫的重點 [{text, color}]；還沒畫過回 None。"""
    marks = _read(key).get("highlights")
    if not isinstance(marks, list):
        return None
    return [m for m in marks if isinstance(m, dict) and isinstance(m.get("text"), str) and m["text"] and m.get("color") in COLORS]


def mark_article(item: dict, ask, *, force: bool = False) -> int | None:
    """替一篇投資文章畫重點，回傳幾處。內容沒變就不重做（回 None）。ask(system, user, max_tokens, model) 回傳 JSON。"""
    content, key = item.get("content") or "", finance_key(item)
    digest = hashlib.sha1(content.encode()).hexdigest()[:16]
    if not content or not force and _read(key).get("content_hash") == digest:
        return None
    body = content[max(0, content.find("\n## ")):]          # 前面是來源列和 frontmatter
    rows = [(section, sentence) for section, _, sentence in markdown_rows(body, money=True)]
    picked = choose(rows, item.get("title") or "", lambda prompt, _schema: ask(SYSTEM, prompt, 2400, MODEL))
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps({"url": item.get("url"), "content_hash": digest, "highlights": [
        {"text": plain(quote), "color": color} for _, quote, color in picked]}, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(path)
    return len(picked)
