"""筆記的螢光筆標記（存在 DB，換裝置也看得到）。

  GET    /api/note-highlights?key=   — 一篇筆記的所有標記
  POST   /api/note-highlights        — 新增；存原文與前後文，前端靠它找回位置
  PATCH  /api/note-highlights/{id}   — 換顏色
  DELETE /api/note-highlights/{id}   — 移除

自動畫的重點跟著筆記檔走（src/analysis/note_marks.py），開筆記時收進來；移除過的不會再出現。
"""
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.analysis import note_marks

from ..database import get_db
from ..models import NoteHighlight

router = APIRouter()
_sync_lock = threading.Lock()

Color = Literal["yellow", "green", "pink"]


class NewHighlight(BaseModel):
    key: str = Field(pattern=r"^(finance|video|podcast):.+", max_length=1000)
    text: str = Field(min_length=1, max_length=5000)
    prefix: str = Field("", max_length=100)
    suffix: str = Field("", max_length=100)
    start: int = Field(ge=0)
    color: Color = "yellow"


class Recolor(BaseModel):
    color: Color


def _dump(row: NoteHighlight) -> dict:
    return {name: getattr(row, name) for name in ("id", "text", "prefix", "suffix", "start", "color")}


def _find(highlight_id: int, db: Session) -> NoteHighlight:
    row = db.get(NoteHighlight, highlight_id)
    if row is None or row.auto == 2:
        raise HTTPException(404, "找不到這個標記")
    return row


def _sync(key: str, db: Session) -> None:
    """讓自動畫的重點和筆記檔一致。自己畫的不動；移除過的留著一列，才不會又加回來。"""
    wanted = note_marks.stored(key)
    if wanted is None:
        return
    with _sync_lock:
        rows = db.query(NoteHighlight).filter(NoteHighlight.key == key).all()
        texts = {mark["text"] for mark in wanted}
        for row in rows:
            if row.auto and row.text not in texts:
                db.delete(row)
        kept = [row.text for row in rows if not row.auto or row.text in texts]
        for mark in wanted:
            if not any(mark["text"] in text or text in mark["text"] for text in kept):
                db.add(NoteHighlight(key=key, text=mark["text"], start=0, color=mark["color"], auto=1))
        db.commit()


@router.get("")
def list_highlights(key: str, db: Session = Depends(get_db)) -> dict:
    _sync(key, db)
    rows = db.query(NoteHighlight).filter(NoteHighlight.key == key, NoteHighlight.auto != 2).order_by(NoteHighlight.id)
    return {"items": [_dump(row) for row in rows]}


@router.post("", status_code=201)
def add(body: NewHighlight, db: Session = Depends(get_db)) -> dict:
    row = NoteHighlight(**body.model_dump())
    db.add(row)
    db.commit()
    return _dump(row)


@router.patch("/{highlight_id}")
def recolor(highlight_id: int, body: Recolor, db: Session = Depends(get_db)) -> dict:
    row = _find(highlight_id, db)
    row.color = body.color
    db.commit()
    return _dump(row)


@router.delete("/{highlight_id}", status_code=204)
def remove(highlight_id: int, db: Session = Depends(get_db)) -> None:
    row = _find(highlight_id, db)
    if row.auto:
        row.auto = 2
    else:
        db.delete(row)
    db.commit()
