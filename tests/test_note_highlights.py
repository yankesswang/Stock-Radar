import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import get_db
from backend.app.models import NoteHighlight
from backend.app.routers import note_highlights
from src.analysis import note_marks


def client_on_memory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    NoteHighlight.__table__.create(engine)
    make = sessionmaker(bind=engine)

    def db():
        with make() as session:
            yield session

    app = FastAPI()
    app.include_router(note_highlights.router, prefix="/h")
    app.dependency_overrides[get_db] = db
    return TestClient(app)


def test_add_recolor_and_remove():
    client = client_on_memory()
    key = "finance:https://a.example/p/一?x=1"
    mark = {"key": key, "text": "算力需求", "prefix": "推升", "suffix": "大增", "start": 12}

    made = client.post("/h", json=mark)
    assert made.status_code == 201 and made.json()["color"] == "yellow"
    url = f"/h/{made.json()['id']}"
    assert client.patch(url, json={"color": "pink"}).json()["color"] == "pink"
    assert [m["text"] for m in client.get("/h", params={"key": key}).json()["items"]] == ["算力需求"]
    assert client.get("/h", params={"key": "video:1"}).json() == {"items": []}
    assert client.patch(url, json={"color": "red"}).status_code == 422
    assert client.post("/h", json={**mark, "key": "other"}).status_code == 422
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 404
    assert client.get("/h", params={"key": key}).json() == {"items": []}


def test_automatic_marks_follow_the_note_and_stay_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(note_marks, "DATA", tmp_path)
    client = client_on_memory()
    note = tmp_path / "video-notes" / "abc12345678" / "note.json"
    note.parent.mkdir(parents=True)
    key = "video:abc12345678"

    def publish(*texts):
        note.write_text(json.dumps({"highlights": [{"text": t, "color": "green"} for t in texts]}), encoding="utf-8")

    def shown():
        return [m["text"] for m in client.get("/h", params={"key": key}).json()["items"]]

    client.post("/h", json={"key": key, "text": "自己畫的", "start": 0})
    publish("第一個重點", "第二個重點", "這句含有自己畫的字")
    assert shown() == ["自己畫的", "第一個重點", "第二個重點"]
    first = client.get("/h", params={"key": key}).json()["items"][1]
    assert client.delete(f"/h/{first['id']}").status_code == 204
    assert client.delete(f"/h/{first['id']}").status_code == 404
    assert shown() == ["自己畫的", "第二個重點"] == shown()
    publish("第三個重點")
    assert shown() == ["自己畫的", "第三個重點"]
    assert client.get("/h", params={"key": "video:../../secret"}).json() == {"items": []}


def test_an_article_is_marked_once_per_version(tmp_path, monkeypatch):
    monkeypatch.setattr(note_marks, "DATA", tmp_path)
    item = {"url": "https://A.example/p/x/?utm=1", "title": "t",
            "content": "> 來源\n---\ntitle: 這一行是屬性不可以拿來畫重點\n\n## 估值\n- 明年資本支出預估是 $700B，比今年高出一倍。"}
    seen = []

    def ask(system, prompt, max_tokens, model):
        seen.append(prompt)
        return {"marks": [{"id": 1, "quote": "明年資本支出預估是 $700B，比今年高出一倍", "color": "green"}]}

    assert note_marks.mark_article(item, ask) == 1 and note_marks.mark_article(item, ask) is None
    assert len(seen) == 1 and "屬性" not in seen[0]
    assert note_marks.finance_key(item) == "finance:https://a.example/p/x"
    assert note_marks.stored("finance:https://a.example/p/x") == [{"text": "明年資本支出預估是 $700B，比今年高出一倍", "color": "green"}]


def test_the_module_is_the_same_in_every_project():
    here = note_marks.DATA.parent / "src/analysis/highlight_spans.py"
    for other in ("paper_atlas/pipelines/notes", "digital_KOL/dkol/yt_studio"):
        copy = here.parents[3] / other / here.name
        if copy.is_file():
            assert copy.read_bytes() == here.read_bytes(), f"{copy} 要和 {here} 一樣"
