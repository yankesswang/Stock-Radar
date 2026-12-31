"""Local snapshot of note queues. All mutations go to the owning service.

只列會進 Stock-Radar 的內容；Digital KOL 的非投資影片與排程在那邊看。
"""

import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from fastapi import APIRouter, HTTPException

from backend.app.config import settings
from backend.app.routers.video_notes import CHANNELS

router = APIRouter()
ROOT = Path.home() / "Project/digital_KOL/data"
DIGEST = Path.home() / ".yt-digest"
ORIGIN = "http://127.0.0.1:8766"


def _connect(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
    con.row_factory = sqlite3.Row
    return con


def _note_href(kind, key):
    """站內筆記頁的路徑；筆記還沒送到 Stock-Radar 就回 None。"""
    return f"/{kind}/{key}" if key and (settings.DATA_DIR / kind / key / "note.json").is_file() else None


def _article_href(row):
    """跟前端 Notes.jsx 的投資筆記連結同一套規則（slug 見 digest.js 的 slugOf）。"""
    if row.get("vault"):
        return "/finance-digest?vault=" + quote(row["vault"], safe="")
    parts = [x for x in re.split(r"[?#]", row["url"])[0].split("/") if x]
    return f"/finance-digest?date={row['date']}&note={quote(parts[-1], safe='')}" if parts else None


def _videos(con):
    armed = {
        int(row[0]): json.loads(row[1])
        for row in con.execute(
            "SELECT json_extract(value,'$.job_id'),value FROM runtime_controls WHERE name LIKE 'yt_workspace_auto_note:%'"
        )
    }
    with closing(_connect(ROOT / "yt_studio/yt_automation.db")) as yt:
        for row in yt.execute("""
            SELECT j.*,v.title,c.name FROM jobs j JOIN videos v ON j.video_id=v.id
            LEFT JOIN channels c ON c.id=v.channel_id WHERE j.stage='transcribe'
            AND NOT EXISTS (SELECT 1 FROM jobs n WHERE n.video_id=j.video_id AND n.id>j.id AND n.stage='transcribe')
            ORDER BY j.id DESC"""):
            jid = row["id"]
            if jid not in armed or (row["name"] or "").strip() not in CHANNELS:
                continue
            meta = armed[jid]
            status = row["status"]
            stage = "轉錄"
            message = row["error"] or row["current_step"] or ""
            actions = []
            if status == "done":
                stage = "生成筆記"
                path = ROOT / f"yt_studio/notes/{jid}/note.json"
                run = json.loads(path.read_text()).get("run", {}) if path.exists() else {}
                status = run.get("status") or ("failed" if meta["status"] == "failed" else "queued")
                message = (
                    run.get("error")
                    or next(
                        (
                            s.get("label")
                            for s in run.get("steps", [])
                            if s.get("status") == "running"
                        ),
                        "",
                    )
                    or meta.get("error")
                    or ""
                )
                if status in ("failed", "interrupted"):
                    actions = ["retry"]
                elif status in ("queued", "running") and run:
                    actions = ["cancel"]
            elif row["cancel_requested"]:
                message = "取消中"
            elif status in ("queued", "running"):
                actions = ["cancel"]
            elif status in ("failed", "interrupted") and meta["status"] == "cancelled":
                actions = ["retry"]
            if (
                status == "done"
                and time.time()
                - datetime.fromisoformat(row["created_at"]).replace(tzinfo=timezone.utc).timestamp()
                > 7 * 86400
            ):
                continue
            if status == "cancelled":
                continue
            yield dict(
                id=f"yt-{jid}",
                href=_note_href("video-notes", row["video_id"]),
                source="YouTube",
                title=row["title"],
                channel=row["name"],
                status=status,
                stage=stage,
                message=message,
                actions=actions,
                created=row["created_at"].replace(" ", "T") + "Z",
            )


def _jobs(con):
    for row in con.execute("""
        SELECT j.*,e.id episode,e.title FROM jobs j JOIN podcast_episodes e ON e.job_id=j.id
        WHERE (j.status IN ('running','queued') OR datetime(j.updated_at)>=datetime('now','-7 days'))
        ORDER BY j.id DESC"""):
        result = json.loads(row["result"] or "{}")
        if result.get("cancelled") or row["message"] == "已取消":
            continue
        status = row["status"]
        if status == "cancelled":
            continue
        actions = []
        if status == "failed":
            actions = ["retry"]
        elif status in ("queued", "running"):
            actions = ["cancel"]
        after = row["next_retry_at"] or 0
        if status == "queued" and after > time.time():
            status = "retrying"
        if result.get("cancel_requested"):
            actions = []
        yield dict(
            retryAt=datetime.fromtimestamp(after, timezone.utc).isoformat()
            if status == "retrying"
            else None,
            id=f"job-{row['id']}",
            href=_note_href("podcast-notes", row["episode"]),
            source="Podcast",
            title=row["title"],
            stage="製作筆記",
            message="取消中" if result.get("cancel_requested") else row["message"],
            status=status,
            created=row["created_at"],
            actions=actions,
            _episode=row["episode"],
        )


def _articles(scope, source):
    path = DIGEST / f"{scope}-queue.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        # Finance removes the queue file when the last article is done.
        if not (DIGEST / "finance-digest.lock").exists():
            raise
        data = {"jobs": {}}
    if data.get("feeds") or path.with_suffix(".json.scan").exists():
        yield dict(
            id=scope,
            source=source,
            title="更新訂閱來源",
            stage="掃描",
            message="",
            status="queued",
            actions=[],
        )
    for i, job in enumerate(data["jobs"].values()):
        article = job["article"]
        after = job.get("after", 0) / 1000
        yield dict(
            id=f"{scope}-{i}",
            source=source,
            title=article["title"],
            channel=article.get("sourceName"),
            stage="整理文章",
            message=job.get("error") or "",
            actions=[],
            retryAt=datetime.fromtimestamp(after, timezone.utc).isoformat()
            if after > time.time()
            else None,
            status="retrying" if after > time.time() else "queued",
        )


BATCHES = Path.home() / ".local/state/stock-radar"


def _check_batches():
    for path in BATCHES.glob("*/**/note-batch.json"):
        meta = json.loads(path.read_text())
        rows = json.loads(path.with_name("progress.json").read_text())
        for idx, row in enumerate(rows):
            status = row["state"]
            if status == "done" and time.time() - datetime.fromisoformat(row["generated"]).timestamp() > 7 * 86400:
                continue
            message = "、".join(row.get("symbols", [])[:3])
            if status == "done":
                message = f"已查證 {row['checked']} 檔" if row["checked"] else "沒有可查證的個股"
            if status == "failed":
                message = "查證失敗，請查看批次紀錄"
            stage = meta.get("stage", "個股查證與段落配對")
            if meta.get("stage") == "Qwen 4 全文重製":
                if status == "running":
                    message = row.get("phase") or stage
                elif status == "done":
                    message = f"已替換正文，已查證 {row['checked']} 檔" if row["checked"] else "已替換正文，沒有個股查證結果"
                elif status == "failed":
                    message = "原文連結失效，待補來源" if row.get("blocked") else "重製未通過，保留舊版待重試"
            yield dict(id=f"gcc-{meta['unit']}-{idx}", href=_article_href(row), source="GCC", channel=row["date"],
                       title=meta["titles"][row["url"]], status=status, stage=stage,
                       message=message, actions=[], created=meta["created"])


def snapshot():
    items, warnings = [], []
    online = None
    try:
        with closing(_connect(ROOT / "kol.db")) as con:
            age = con.execute(
                "SELECT (julianday('now')-julianday(max(heartbeat_at)))*86400 FROM runtime_state"
            ).fetchone()[0]
            online = age is not None and age < 120
            items.extend(_jobs(con))
            items.extend(_videos(con))
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        warnings.append("Digital KOL 佇列資料不完整")
    for scope, source in [("finance", "Finance"), ("mimi", "Mimi")]:
        try:
            items.extend(_articles(scope, source))
        except (OSError, ValueError, KeyError, TypeError):
            warnings.append(f"{source} 佇列無法讀取")
    try:
        items.extend(_check_batches())
    except (OSError, ValueError, KeyError, TypeError):
        warnings.append("GCC 查證進度無法讀取")
    for item in items:
        if item["status"] == "interrupted":
            item["status"] = "failed"
        item["message"] = str(item["message"] or "")[:350]
    return dict(items=items, warnings=warnings, online=online)


@router.get("")
def queue():
    data = snapshot()
    for item in data["items"]:
        item.pop("_episode", None)
    return data


@router.post("/{key}/{action}")
def manage(key: str, action: str):
    item = next((r for r in snapshot()["items"] if r["id"] == key), None)
    if not item or action not in item["actions"]:
        raise HTTPException(409, "任務狀態已變更，請重新整理")
    jid = int(key.split("-")[1])
    body = None
    if key.startswith("job-"):
        episode = item["_episode"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", episode):
            raise HTTPException(409, "集數代碼錯誤")
        path = (
            f"/api/podcasts/episodes/{episode}/note"
            if action == "retry"
            else f"/api/jobs/{jid}/cancel"
        )
    elif item["stage"] == "轉錄":
        path = f"/api/yt/workspace/catalog/jobs/{jid}/{action}"
    else:
        path = f"/api/yt/workspace/catalog/transcripts/{jid}/note"
        if action == "cancel":
            path += "/cancel"
        else:
            with closing(_connect(ROOT / "kol.db")) as con:
                meta = json.loads(
                    con.execute(
                        "SELECT value FROM runtime_controls WHERE name=?",
                        (f"yt_workspace_auto_note:{jid}",),
                    ).fetchone()[0]
                )
            body = {
                k: meta[k] for k in ("template", "engine", "export", "llm_profile_id") if k in meta
            }
            if meta.get("gcc_model"):
                with closing(_connect(ROOT / "yt_studio/yt_automation.db")) as yt:
                    profile = yt.execute(
                        "SELECT id FROM llm_profiles WHERE name='GPU Control Center' AND enabled=1"
                    ).fetchone()
                if not profile:
                    raise HTTPException(409, "原本的 GPU Control Center 設定無法使用")
                body.update(llm_profile_id=profile["id"], llm_model=meta["gcc_model"])
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(ORIGIN + path, json=body, timeout=10, allow_redirects=False)
    except requests.RequestException:
        raise HTTPException(503, "無法確認 Digital KOL 是否收到指令，請重新整理") from None
    if not 200 <= response.status_code < 300:
        raise HTTPException(409, f"Digital KOL 未接受操作（{response.status_code}），請重新整理")
    if action == "retry" and item["stage"] == "轉錄" and not response.json().get("created"):
        raise HTTPException(409, "未新增轉錄任務，請重新整理")
    return {"ok": True}
