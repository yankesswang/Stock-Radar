#!/usr/bin/env bash
# 公司端：將 Stock-Radar SQLite DB、data/（含 video-notes/podcast-notes/finance-digest/估值快取）
# 與 Obsidian 投資/ 筆記同步到 Google Drive，讓遠端機器 git pull + sync_import.sh 即可完整運作。
# 參考 paper_atlas/scripts/sync_export.sh；需要 rclone（已設定好 $SYNC_REMOTE，預設 gdrive:stock_radar_sync）。
set -euo pipefail

REMOTE="${SYNC_REMOTE:-gdrive:stock_radar_sync}"
WORK="${SYNC_WORKDIR:-$HOME/.cache/stock_radar_sync}"
RCLONE="${RCLONE:-$(command -v rclone || echo "$HOME/.local/bin/rclone")}"
SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
PYTHON="${SYNC_PYTHON:-$REPO_ROOT/.venv/bin/python}"
[[ -x "$PYTHON" ]] || PYTHON="python3"

DB_PATH="${STOCK_RADAR_DB:-$REPO_ROOT/backend/stock_valuation.db}"
DATA_DIR="${STOCK_RADAR_DATA_DIR:-$REPO_ROOT/data}"
VAULT_INVEST_DIR="${STOCK_RADAR_VAULT_INVEST_DIR:-$HOME/Documents/arthurwang_DB/投資}"

RCLONE_OPTS=(--fast-list --transfers 8 --checkers 16 --exclude '.DS_Store' --exclude '*.tmp' --exclude '__pycache__/**')
failed=0

mkdir -p "$WORK"
exec 9>"$WORK/sync_export.lock"
if ! flock -n 9; then
  echo "[$(date '+%F %T')] sync_export already running, skip"
  exit 0
fi

log() { echo "[$(date '+%F %T')] $*"; }

# 1. 產出遠端機器用的 catalog.json（無 digital_KOL 時也能列出所有未整理影片／Podcast）並補齊逐字稿副本
log "refresh catalog snapshots & podcast transcripts ..."
PYTHONPATH="$REPO_ROOT" "$PYTHON" - <<'PY' || { log "WARN: catalog snapshot 產出失敗，繼續同步"; failed=1; }
import json, shutil
from pathlib import Path
from backend.app.routers import podcast_notes, video_notes

# Video catalog (all finance channels)
if video_notes.YT_CATALOG_DB.is_file():
    v_items = video_notes._catalog_videos(set())
    video_notes.NOTES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = video_notes.NOTES_DIR / ".catalog.json.tmp"
    tmp.write_text(json.dumps(v_items, ensure_ascii=False), encoding="utf-8")
    tmp.replace(video_notes.NOTES_DIR / "catalog.json")
    print(f"  video catalog: {len(v_items)} items")

# Podcast catalog + ensure transcript.txt copied alongside published notes
if podcast_notes.DIGITAL_KOL_DB.is_file():
    p_items = podcast_notes._catalog_episodes(set())
    podcast_notes.NOTES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = podcast_notes.NOTES_DIR / ".catalog.json.tmp"
    tmp.write_text(json.dumps(p_items, ensure_ascii=False), encoding="utf-8")
    tmp.replace(podcast_notes.NOTES_DIR / "catalog.json")
    copied = 0
    for note_file in podcast_notes.NOTES_DIR.glob("*/note.json"):
        ep_dir = note_file.parent
        dst = ep_dir / "transcript.txt"
        src = podcast_notes.DIGITAL_KOL_PODCASTS_DIR / ep_dir.name / "transcript.txt"
        if not dst.is_file() and src.is_file():
            shutil.copyfile(src, dst)
            copied += 1
    print(f"  podcast catalog: {len(p_items)} items (copied {copied} missing transcripts)")
PY

# 2. 安全熱備份 SQLite DB（WAL-safe .backup() → gzip）並上傳
if [[ -f "$DB_PATH" ]]; then
  db_snap="$WORK/stock_valuation.db"
  db_gz_tmp="$WORK/stock_valuation.db.gz.tmp"
  db_gz="$WORK/stock_valuation.db.gz"
  log "backup SQLite DB ($DB_PATH) ..."
  "$PYTHON" - "$DB_PATH" "$db_snap" <<'PY'
import sqlite3, sys
src, dst = sys.argv[1], sys.argv[2]
s = sqlite3.connect(src)
d = sqlite3.connect(dst)
try:
    s.backup(d)
finally:
    d.close()
    s.close()
PY
  gzip -c "$db_snap" > "$db_gz_tmp"
  mv -f "$db_gz_tmp" "$db_gz"
  rm -f "$db_snap"
  date '+%F %T %z' > "$WORK/exported_at.txt"
  log "upload DB ($(du -h "$db_gz" | cut -f1)) -> $REMOTE"
  "$RCLONE" copyto "$db_gz" "$REMOTE/stock_valuation.db.gz"
  "$RCLONE" copyto "$WORK/exported_at.txt" "$REMOTE/exported_at.txt"
fi

# 3. 同步 Stock-Radar/data/（video-notes 截圖與筆記、podcast-notes 筆記與逐字稿、finance-digest、估值與持倉資料）
if [[ -d "$DATA_DIR" ]]; then
  log "sync data ($DATA_DIR) -> $REMOTE/data"
  "$RCLONE" copy "$DATA_DIR" "$REMOTE/data" "${RCLONE_OPTS[@]}" || { log "WARN: data 同步有錯誤"; failed=1; }
fi

# 4. 同步 Obsidian 投資/ 筆記（MimiVsJames、FOMO SOC、Market Viewpoint、Uncle Stock Notes 等）
if [[ -d "$VAULT_INVEST_DIR" ]]; then
  log "sync vault invest notes ($VAULT_INVEST_DIR) -> $REMOTE/vault_invest"
  "$RCLONE" copy "$VAULT_INVEST_DIR" "$REMOTE/vault_invest" "${RCLONE_OPTS[@]}" \
    --exclude 'Stock Digest/**' --exclude '_Archive/**' --exclude '.trash/**' \
    || { log "WARN: vault_invest 同步有錯誤"; failed=1; }
fi

log "done"
exit "$failed"
