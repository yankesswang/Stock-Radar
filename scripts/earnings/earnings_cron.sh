#!/usr/bin/env bash
# Daily earnings-note automation (macOS launchd or Linux cron).
#
# Flow: refresh calendar -> EDGAR-confirm which watched tickers reported
# recently without a note -> chunk them into batches of $BATCH -> one headless
# claude -p session per chunk (the 2nd+ note in a session rides on the cached
# prefix: system prompt, SKILL rules, template understanding all warm).
# Headless notes go to staging; sync_staged.sh moves them into the vault.
#
# Env knobs:
#   DRY_RUN=1          print what would run, no claude calls
#   MODEL=opus         model override for claude -p
#   WAIT=2             days to wait after the 8-K before generating (transcripts out)
#   WINDOW=6           how many days back to look (backfill: WINDOW=14)
#   BATCH=2            notes per claude session (default 2 for cache reuse)
#   EARNINGS_LOG_DIR   directory for earnings_cron.log
#   EARNINGS_STAGE_DIR staging/state directory

set -u
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename "$0")"
if [[ "${EARNINGS_LOCKED:-0}" != "1" ]]; then
  exec /usr/bin/env python3 "$SCRIPT_DIR/cron_lock.py" "$SCRIPT_PATH" "$@"
fi

# launchd/cron starts with a bare PATH, so `claude` may not be on PATH
CLAUDE="${CLAUDE_BIN:-$HOME/.local/bin/claude}"
[[ -x "$CLAUDE" ]] || CLAUDE="$(command -v claude 2>/dev/null || echo claude)"

ER="$SCRIPT_DIR"
PROJECT_ROOT="$(cd "$ER/../.." && pwd)"
if [[ -n "${EARNINGS_LOG_DIR:-}" ]]; then
  LOGDIR="$EARNINGS_LOG_DIR"
elif [[ -d "$HOME/Projects/Arthur_App" ]]; then
  LOGDIR="$HOME/Projects/Arthur_App/logs"
else
  LOGDIR="$PROJECT_ROOT/logs"
fi
if [[ -n "${EARNINGS_STAGE_DIR:-}" ]]; then
  STAGE="$EARNINGS_STAGE_DIR"
elif [[ -d "$HOME/.arthur-digest" || -d "$HOME/Projects/Arthur_App" ]]; then
  STAGE="$HOME/.arthur-digest/earnings_notes"
else
  STAGE="$HOME/.stock-radar/earnings_notes"
fi
WORKDIR="${EARNINGS_WORKDIR:-$PROJECT_ROOT}"
[[ -d "$HOME/Projects/Arthur_App" && -z "${EARNINGS_WORKDIR:-}" ]] && WORKDIR="$HOME/Projects/Arthur_App"

LOCKDIR="$STAGE/state"
mkdir -p "$LOGDIR" "$LOCKDIR"
LOG="$LOGDIR/earnings_cron.log"
BATCH=${BATCH:-2}
if [[ ! "$BATCH" =~ ^[0-9]+$ ]] || (( BATCH < 1 )); then
  echo "BATCH must be a positive integer" >&2
  exit 2
fi
FAILED=0
[[ -r "$ER/EDITORIAL.md" ]] || { echo "Missing editorial rules: $ER/EDITORIAL.md" >&2; exit 1; }

echo "[$(date '+%F %T')] earnings_cron start (batch=$BATCH)" >> "$LOG"

# holdings first: a company missing from the watchlist is invisible to pending(),
# so a newly bought name would silently never get a note
if [[ "${DRY_RUN:-0}" != "1" ]]; then
  /usr/bin/env python3 "$ER/earnings_calendar.py" sync-portfolio >> "$LOG" 2>&1 || FAILED=1
  /usr/bin/env python3 "$ER/earnings_calendar.py" update >> "$LOG" 2>&1 || FAILED=1
fi
PENDING_FILE=$(mktemp "$LOCKDIR/pending.XXXXXX") || exit 1
trap 'rm -f "$PENDING_FILE"' EXIT
PENDING_ARGS=()
[[ "${DRY_RUN:-0}" = "1" ]] && PENDING_ARGS=(--no-record)
if ! /usr/bin/env python3 "$ER/earnings_calendar.py" pending \
    --wait-days "${WAIT:-2}" --window "${WINDOW:-6}" "${PENDING_ARGS[@]}" \
    > "$PENDING_FILE" 2>> "$LOG"; then
  echo "[$(date '+%F %T')] pending detector failed; see errors above" >> "$LOG"
  FAILED=1
fi

# collect runnable tickers (marker = already attempted this filing, skip)
QUEUE=()
while read -r TICKER FILED; do
  [[ -z "$TICKER" ]] && continue
  if [[ -e "$LOCKDIR/${TICKER}_${FILED}" ]]; then
    # 標記存在但 pending 仍列出它 = 上次嘗試沒產出筆記。超過 2 天的舊標記視為失敗，放行重試。
    if [[ -n "$(find "$LOCKDIR" -maxdepth 1 -name "${TICKER}_${FILED}" -mtime +2 2>/dev/null)" ]]; then
      [[ "${DRY_RUN:-0}" != "1" ]] && rm -f "$LOCKDIR/${TICKER}_${FILED}"
      echo "[$(date '+%F %T')] $TICKER $FILED stale marker (>2d, no note), retrying" >> "$LOG"
    else
      echo "[$(date '+%F %T')] $TICKER $FILED already attempted, skip" >> "$LOG"
      continue
    fi
  fi
  QUEUE+=("$TICKER $FILED")
done < "$PENDING_FILE"

HEADLESS_NOTE="headless 模式注意：本程序由排程執行，筆記與附件請寫到 $STAGE/vault-staging/投資/財報筆記/{產業}/{TICKER}/{年度}_{Q}/
（層狀結構同 vault，見 SKILL Step 4）。每份筆記完成後照 SKILL Step 6 回寫 registry
（note_path 填 vault 相對路徑）。
排版：寫完必跑 python3 $ER/lint_note_format.py <筆記路徑>，出現 FAIL 就照它列的行號
先補齊缺少的分析面向，再依使用者偏好排成分組列點（粗體主項＋證據子項）、修正來源與推算，重新跑到 PASS 才完成。
不得刪掉成長來源、展望、關鍵推演或競爭條件來縮字數；篇幅 WARN 要檢查重複，並非一律刪內容。
同步由外層 cron 統一處理，不要在 session 內執行 sync_staged.sh。
不要改動 state 目錄、marker 或檔案時間來壓制重試；無產出要明確說明原因。
資料品質：區分公布日與 SEC 申報日，依官方公布時間決定反應交易日，不以爆量猜盤前盤後。
股價需標記完整時區、盤中或收盤與資料時間；財報後報酬從公布前最後收盤計起，不含公布前跌幅。
市場共識、公司財測、自行推估分開標示；利潤率差用百分點。
DCF 需列預測年限、逐年現金流、折現與終值；不得把立即永續公式說成十年達成模型。"

i=0
while (( i < ${#QUEUE[@]} )); do
  CHUNK=("${QUEUE[@]:i:BATCH}")
  (( i += BATCH ))

  TICKERS=()
  NAMES=""
  for entry in "${CHUNK[@]}"; do
    T="${entry%% *}"
    TICKERS+=("$T")
    NAMES+="${NAMES:+-}$T"
  done

  PROMPT="/earnings-note ${TICKERS[0]}"
  if (( ${#TICKERS[@]} > 1 )); then
    PROMPT+="
完成 ${TICKERS[0]} 的筆記與 registry 回寫後，「在同一個 session 內」緊接著處理："
    for T in "${TICKERS[@]:1}"; do
      PROMPT+="
/earnings-note $T"
    done
    PROMPT+="
接續處理時：SKILL 流程與格式鐵律已在 context，不必重讀；材料（新聞稿/逐字稿/簡報/
stock_context）各自重新抓；動筆前把格式鐵律與 Step 5 排版規則快速自檢一遍再寫，
寫完同樣要過 lint_note_format.py。"
  fi
  PROMPT+="
$HEADLESS_NOTE
以下為使用者最新指定的財報分析與可讀性規範，適用於本批每一篇筆記：
$(cat "$ER/EDITORIAL.md")"

  echo "[$(date '+%F %T')] generating notes for ${NAMES} " >> "$LOG"
  if [[ "${DRY_RUN:-0}" = "1" ]]; then
    echo "DRY_RUN: would run claude -p for ${NAMES}" | tee -a "$LOG"
    continue
  fi
  SNAPSHOT_OK=1
  for entry in "${CHUNK[@]}"; do
    /usr/bin/env python3 "$ER/verify_completion.py" snapshot "${entry%% *}" "${entry##* }" \
      "$LOCKDIR/${entry%% *}_${entry##* }.before.json" >> "$LOG" 2>&1 || SNAPSHOT_OK=0
  done
  if (( SNAPSHOT_OK == 0 )); then
    FAILED=1
    continue
  fi
  for entry in "${CHUNK[@]}"; do
    touch "$LOCKDIR/${entry%% *}_${entry##* }"
  done
  # timestamped per run: the limit check greps this file, a shared daily file
  # would false-positive on an earlier attempt's limit message
  CHUNK_LOG="$LOGDIR/earnings_note_${NAMES}_$(date +%F_%H%M%S).log"
  (
    cd "$WORKDIR" || exit 1
    MODEL_ARGS=()
    [[ -n "${MODEL:-}" ]] && MODEL_ARGS=(--model "$MODEL")
    "$CLAUDE" -p "$PROMPT" \
      "${MODEL_ARGS[@]}" \
      --dangerously-skip-permissions \
      --strict-mcp-config \
      --exclude-dynamic-system-prompt-sections \
      --output-format text \
      >> "$CHUNK_LOG" 2>&1
  )
  RC=$?
  echo "[$(date '+%F %T')] ${NAMES} done, exit=$RC" >> "$LOG"
  # Validate each ticker even if a later ticker crashed or hit quota. A long
  # model explanation is not an artifact and cannot satisfy completion.
  CHUNK_FAILED=0
  for entry in "${CHUNK[@]}"; do
    if ! /usr/bin/env python3 "$ER/verify_completion.py" verify "${entry%% *}" "${entry##* }" \
      "$LOCKDIR/${entry%% *}_${entry##* }.before.json" >> "$LOG" 2>&1; then
      rm -f "$LOCKDIR/${entry%% *}_${entry##* }"
      CHUNK_FAILED=1
      FAILED=1
    fi
  done
  (( RC != 0 )) && FAILED=1
  if (( RC != 0 || CHUNK_FAILED != 0 )); then
    # Usage limit aborts the batch — register a rerun for after quota resets.
    if grep -qiE "hit your .{0,24}limit" "$CHUNK_LOG" 2>/dev/null; then
      echo "[$(date '+%F %T')] usage limit, aborting batch" >> "$LOG"
      GUARD="$HOME/Projects/Arthur_App/scripts/lib/claude_guard.py"
      [[ -f "$GUARD" ]] || GUARD="$PROJECT_ROOT/src/claude_guard.py"
      if [[ -f "$GUARD" && -z "${CLAUDE_GUARD_RETRY:-}" ]]; then
        python3 "$GUARD" note-limit --text-file "$CHUNK_LOG" >> "$LOG" 2>&1 || true
        python3 "$GUARD" defer --job earnings-notes --cwd "$HOME" \
          -- /usr/bin/env bash -lc "exec \"$ER/earnings_cron.sh\"" >> "$LOG" 2>&1 || true
        echo "[$(date '+%F %T')] rerun queued for after quota reset" >> "$LOG"
      fi
      break
    fi
  fi
done

# Sync errors are operational failures, including TCC and content conflicts.
if [[ "${DRY_RUN:-0}" != "1" ]]; then
  if ! "$ER/sync_staged.sh" >> "$LOG" 2>&1; then
    echo "[$(date '+%F %T')] sync failed; staging retained, see errors above" >> "$LOG"
    FAILED=1
  fi
fi
echo "[$(date '+%F %T')] earnings_cron end (failed=$FAILED)" >> "$LOG"
exit "$FAILED"
