from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import get_db
from backend.app.models import NoteRead
from backend.app.routers import note_reads


def test_mark_and_unmark():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    NoteRead.__table__.create(engine)
    make = sessionmaker(bind=engine)

    def db():
        with make() as session:
            yield session

    app = FastAPI()
    app.include_router(note_reads.router, prefix="/r")
    app.dependency_overrides[get_db] = db
    client = TestClient(app)
    key = "finance:https://a.example/p/一"

    for _ in range(2):      # 重複標記不報錯
        assert client.put("/r", json={"key": key, "read": True}).status_code == 200
    assert client.get("/r").json() == {"keys": [key]}
    client.put("/r", json={"key": key, "read": False})
    assert client.get("/r").json() == {"keys": []}
    assert client.put("/r", json={"key": "other", "read": True}).status_code == 422
