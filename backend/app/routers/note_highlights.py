"""筆記的螢光筆標記（存在 DB，換裝置也看得到）。

  GET    /api/note-highlights?key=   — 一篇筆記的所有標記
  POST   /api/note-highlights        — 新增；存原文與前後文，前端靠它找回位置
  PATCH  /api/note-highlights/{id}   — 換顏色
  DELETE /api/note-highlights/{id}   — 移除
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import NoteHighlight

router = APIRouter()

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
    if row is None:
        raise HTTPException(404, "找不到這個標記")
    return row


@router.get("")
def list_highlights(key: str, db: Session = Depends(get_db)) -> dict:
    rows = db.query(NoteHighlight).filter(NoteHighlight.key == key).order_by(NoteHighlight.id)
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
    db.delete(_find(highlight_id, db))
    db.commit()
