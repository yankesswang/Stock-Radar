"""筆記庫的已讀標記（存在 DB，換裝置也看得到）。

  GET /api/note-reads   — 所有已讀筆記的 key
  PUT /api/note-reads   — {key, read}：標示為已讀／未讀
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import NoteRead

router = APIRouter()


class ReadMark(BaseModel):
    key: str = Field(pattern=r"^(finance|video|podcast):.+", max_length=1000)
    read: bool


@router.get("")
def list_reads(db: Session = Depends(get_db)) -> dict:
    return {"keys": [key for (key,) in db.query(NoteRead.key)]}


@router.put("")
def mark(body: ReadMark, db: Session = Depends(get_db)) -> dict:
    if body.read:
        # 連點或兩個裝置同時標記不該撞主鍵
        db.execute(insert(NoteRead).values(key=body.key).on_conflict_do_nothing())
    else:
        db.query(NoteRead).filter(NoteRead.key == body.key).delete()
    db.commit()
    return body.model_dump()
