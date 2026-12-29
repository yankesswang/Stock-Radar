from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import get_db
from backend.app.models import NoteHighlight
from backend.app.routers import note_highlights


def test_add_recolor_and_remove():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    NoteHighlight.__table__.create(engine)
    make = sessionmaker(bind=engine)

    def db():
        with make() as session:
            yield session

    app = FastAPI()
    app.include_router(note_highlights.router, prefix="/h")
    app.dependency_overrides[get_db] = db
    client = TestClient(app)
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
