"""盤中戰情的 SQLite。獨立檔案、不走主庫 alembic —— 這是高頻寫入的流水帳，跟估值主庫分開。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DIR = PROJECT_ROOT / "data" / "intraday"
DB_PATH = DIR / "intraday.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
  id TEXT PRIMARY KEY,            -- url（或標題）雜湊
  ticker TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT,
  source TEXT,
  published_at TEXT,              -- ISO UTC
  fetched_at TEXT NOT NULL,
  severity TEXT NOT NULL,         -- high | medium | low
  tags TEXT,                      -- JSON list
  price_at_fetch REAL,
  change_pct_at_fetch REAL
);
CREATE INDEX IF NOT EXISTS news_ticker_time ON news(ticker, fetched_at);
CREATE INDEX IF NOT EXISTS news_time ON news(fetched_at);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  ticker TEXT NOT NULL,           -- 個股代號，或 MARKET
  kind TEXT NOT NULL,             -- news | move | trigger | stop | market | cluster | manual
  urgency TEXT NOT NULL,          -- high | medium
  level REAL,                     -- 升級用的強度（σ、%、新聞數）
  summary TEXT NOT NULL,
  payload TEXT,                   -- JSON
  decision_id INTEGER             -- 被哪一筆決策處理
);
CREATE INDEX IF NOT EXISTS events_ticker_time ON events(ticker, created_at);

CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  run_id INTEGER,
  ticker TEXT NOT NULL,
  action TEXT NOT NULL,
  urgency TEXT,
  confidence REAL,
  headline TEXT,
  body TEXT,                      -- JSON（what_happened / why / plan / invalidation ...）
  price REAL,                     -- 下決策當下的價格（事後計分用）
  spy_price REAL,
  pushed INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS decisions_time ON decisions(created_at);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT,                    -- ok | quota | error | skipped
  tickers TEXT,
  market_view TEXT,
  cost_usd REAL,
  error TEXT,
  session_id TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(_SCHEMA)


def rows(sql: str, args: tuple = ()) -> list[dict]:
    with conn() as c:
        out = []
        for r in c.execute(sql, args).fetchall():
            d = dict(r)
            for k in ("tags", "payload", "body"):
                if isinstance(d.get(k), str):
                    try:
                        d[k] = json.loads(d[k])
                    except ValueError:
                        pass
            out.append(d)
        return out


init()
