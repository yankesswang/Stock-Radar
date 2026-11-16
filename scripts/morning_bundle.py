"""
晨報合併包 —— 盤後管線各階段不再各推各的，把要推的文字先落地到這裡，
最後由 scripts/morning_push.py 組成「一則」晨報送出。

2026-11-14 以前，一個早上 07:00 靜音時段結束時會一口氣送出 21–37 則：
夜間異常波動摘要（每 5 分鐘一則）、收盤通知兩則、War Room、機會掃描、
完整性檢查、07:00 的 stock digest……內容大半重疊。

檔案：data/agent/morning/{date}/{key}.txt；送出後寫 _sent 標記。
date＝「這份晨報屬於哪天早上」（台北時間；23:00 之後的夜間事件算隔天早上）。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_DIR = PROJECT_ROOT / "data" / "agent" / "morning"

# 晨報段落順序（morning_push 照這個組）
KEYS = ("war_room", "market_scan", "market_news", "weekly", "overnight")


def morning_date(now: datetime | None = None) -> date:
    now = (now or datetime.now(TAIPEI_TZ)).astimezone(TAIPEI_TZ)
    return (now + timedelta(days=1)).date() if now.hour >= 23 else now.date()


def _dir(d: date) -> Path:
    return BUNDLE_DIR / d.isoformat()


def save(d: date, key: str, text: str) -> Path:
    p = _dir(d) / f"{key}.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def append(d: date, key: str, entry_id: str, text: str) -> None:
    """可累加的段落（夜間異常波動）：同一個 entry_id 只留最新一筆。"""
    p = _dir(d) / f"{key}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[entry_id] = text
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def load(d: date) -> dict[str, str]:
    out: dict[str, str] = {}
    base = _dir(d)
    for key in KEYS:
        txt = base / f"{key}.txt"
        js = base / f"{key}.json"
        if txt.exists():
            out[key] = txt.read_text(encoding="utf-8").strip()
        elif js.exists():
            try:
                out[key] = "\n".join(json.loads(js.read_text(encoding="utf-8")).values()).strip()
            except (OSError, ValueError):
                pass
    return {k: v for k, v in out.items() if v}


def is_sent(d: date) -> bool:
    return (_dir(d) / "_sent").exists()


def mark_sent(d: date) -> None:
    p = _dir(d) / "_sent"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(datetime.now(TAIPEI_TZ).isoformat(), encoding="utf-8")


def accepting(d: date) -> bool:
    """這天早上的晨報還沒送出、而且今天有盤後管線（會有 morning_push 收尾）。"""
    try:
        from scripts.pipeline_state import STAGE_BY_KEY
        weekdays = STAGE_BY_KEY["morning_push"].weekdays
    except Exception:  # noqa: BLE001
        return False
    return d.weekday() in weekdays and not is_sent(d)
