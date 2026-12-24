#!/usr/bin/env bash
# 遠端／家裡端：從 Google Drive 拉回 Stock-Radar SQLite DB、data/ 與 Obsidian 投資/ 筆記。
# 用法：
#   git pull && ./scripts/sync_import.sh
#   ./scripts/sync_import.sh --force     # 忽略 MD5 快取，強制還原 DB
set -euo pipefail

REMOTE="${SYNC_REMOTE:-gdrive:stock_radar_sync}"
WORK="${SYNC_WORKDIR:-$HOME/.cache/stock_radar_sync}"
RCLONE="${RCLONE:-$(command -v rclone || echo "$HOME/.local/bin/rclone")}"
SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

DB_PATH="${STOCK_RADAR_DB:-$REPO_ROOT/backend/stock_valuation.db}"
DATA_DIR="${STOCK_RADAR_DATA_DIR:-$REPO_ROOT/data}"
VAULT_INVEST_DIR="${STOCK_RADAR_VAULT_INVEST_DIR:-$HOME/Documents/arthurwang_DB/投資}"

RCLONE_OPTS=(--fast-list --transfers 8 --checkers 16 --exclude '.DS_Store' --exclude '*.tmp' --exclude '__pycache__/**')
failed=0
FORCE=0
[[ "${1:-}" == "--force" ]] && FORCE=1

mkdir -p "$WORK" "$DATA_DIR" "$VAULT_INVEST_DIR" "$(dirname "$DB_PATH")"
log() { echo "[$(date '+%F %T')] $*"; }

# 1. 下載並還原 SQLite DB（有變更或 --force 才覆寫）
db_gz="$WORK/stock_valuation.db.gz"
stamp="$WORK/restored.md5"
if "$RCLONE" copyto "$REMOTE/stock_valuation.db.gz" "$db_gz"; then
  "$RCLONE" copyto "$REMOTE/exported_at.txt" "$WORK/exported_at.txt" 2>/dev/null || true
  exported="$(cat "$WORK/exported_at.txt" 2>/dev/null || echo '?')"
  sum="$(md5sum "$db_gz" | cut -d' ' -f1)"
  if [[ "$FORCE" == "0" && -f "$stamp" && "$(cat "$stamp")" == "$sum" && -f "$DB_PATH" ]]; then
    log "DB 無新版本（匯出時間：${exported}）"
  else
    log "還原 SQLite DB（匯出時間：${exported}）-> $DB_PATH"
    tmp_db="$DB_PATH.sync.tmp"
    gzip -dc "$db_gz" > "$tmp_db"
    rm -f "${DB_PATH}-wal" "${DB_PATH}-shm"
    mv -f "$tmp_db" "$DB_PATH"
    echo "$sum" > "$stamp"
  fi
else
  log "WARN: 下載 stock_valuation.db.gz 失敗，略過 DB 還原"
  failed=1
fi

# 2. 增量下載 data/（video-notes、podcast-notes、finance-digest、估值資料、catalog.json）
log "同步 data -> $DATA_DIR"
"$RCLONE" copy "$REMOTE/data" "$DATA_DIR" "${RCLONE_OPTS[@]}" || { log "WARN: data 下載有錯誤"; failed=1; }

# 3. 增量下載 Obsidian 投資/ 筆記
log "同步 Obsidian 投資筆記 -> $VAULT_INVEST_DIR"
"$RCLONE" copy "$REMOTE/vault_invest" "$VAULT_INVEST_DIR" "${RCLONE_OPTS[@]}" || { log "WARN: vault_invest 下載有錯誤"; failed=1; }

log "done（若後端正在運行，請重啟 Stock-Radar API 以載入最新 DB 與索引）"
exit "$failed"
