"""Standalone Claude CLI runner, lean flag builder, and shared quota guard.

Provides a self-contained implementation inside Stock Radar so the backend,
intraday agent, and batch scripts run cleanly in standalone clones without
depending on an external parent repository.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_STATE_DIR = Path(os.environ.get("CLAUDE_GUARD_STATE_DIR", "~/.stock-radar")).expanduser()
STATE_FILE = Path(
    os.environ.get("CLAUDE_GUARD_STATE_FILE", str(_STATE_DIR / "claude_guard_state.json"))
).expanduser()
DEFER_FILE = Path(
    os.environ.get("CLAUDE_GUARD_DEFER_FILE", str(_STATE_DIR / "claude_guard_deferred.json"))
).expanduser()

_LIMIT_RE = re.compile(
    r"(hit your .{0,32}limit|usage limit|rate limit exceeded|quota exceeded)",
    re.IGNORECASE,
)
_RESET_CLOCK_RE = re.compile(r"resets?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)", re.IGNORECASE)
_ALLOWED_STATUSES = frozenset({"allowed", "allowed_warning"})


class QuotaExceeded(RuntimeError):
    """Raised when Claude CLI reports an active rate or usage limit."""

    def __init__(
        self,
        message: str = "Claude usage limit reached",
        *,
        resets_at: float | None = None,
        limit_type: str = "session",
    ) -> None:
        super().__init__(message)
        self.resets_at = resets_at
        self.limit_type = limit_type

    @property
    def resets_at_dt(self) -> datetime | None:
        if self.resets_at is None:
            return None
        return datetime.fromtimestamp(self.resets_at)


@dataclass
class RunResult:
    text: str
    session_id: str | None = None
    cost_usd: float | None = None
    returncode: int = 0


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _parse_reset_timestamp(text: str, *, now: datetime | None = None) -> float | None:
    match = _RESET_CLOCK_RE.search(text or "")
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = match.group(3).lower()
    if meridiem == "pm" and hour != 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    ref = now or datetime.now()
    candidate = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= ref:
        candidate += timedelta(days=1)
    return candidate.timestamp()


def blocked_until() -> float | None:
    """Return the active quota-reset unix timestamp if currently blocked."""
    state = _read_json(STATE_FILE)
    until = state.get("blocked_until")
    if isinstance(until, (int, float)) and until > time.time():
        return float(until)
    return None


def record(rate_limit_info: dict[str, Any] | None) -> None:
    """Persist rate-limit metadata emitted by Claude CLI stream-json events."""
    if not isinstance(rate_limit_info, dict):
        return
    status = str(rate_limit_info.get("status") or "").strip().lower()
    resets_at = rate_limit_info.get("resetsAt") or rate_limit_info.get("resets_at")
    limit_type = str(
        rate_limit_info.get("rateLimitType") or rate_limit_info.get("limitType") or "session"
    )
    if status in _ALLOWED_STATUSES:
        state = _read_json(STATE_FILE)
        existing = state.get("blocked_until")
        if isinstance(existing, (int, float)) and existing <= time.time():
            state.pop("blocked_until", None)
            _write_json(STATE_FILE, state)
        return
    if status:
        until = float(resets_at) if isinstance(resets_at, (int, float)) else time.time() + 1800
        _write_json(
            STATE_FILE,
            {
                "blocked_until": until,
                "status": status,
                "limit_type": limit_type,
                "updated_at": time.time(),
            },
        )


def check(text: str, *, job: str = "") -> None:
    """Inspect CLI output for usage-limit errors and raise QuotaExceeded if hit."""
    if not text or not _LIMIT_RE.search(text):
        return
    resets_at = _parse_reset_timestamp(text)
    until = resets_at if resets_at is not None else time.time() + 1800
    _write_json(
        STATE_FILE,
        {
            "blocked_until": until,
            "limit_type": "session",
            "job": job,
            "updated_at": time.time(),
        },
    )
    raise QuotaExceeded(
        text.strip()[:300] or "Claude usage limit reached",
        resets_at=resets_at,
        limit_type="session",
    )


def defer(
    job: str,
    cmd: list[str],
    resets_at: float | None = None,
    *,
    cwd: str | None = None,
) -> None:
    """Record a command to be retried after quota resets."""
    queue = _read_json(DEFER_FILE)
    jobs = queue.get("jobs")
    if not isinstance(jobs, dict):
        jobs = {}
    jobs[job] = {
        "cmd": list(cmd),
        "cwd": cwd,
        "run_after": resets_at if resets_at is not None else blocked_until(),
        "queued_at": time.time(),
    }
    queue["jobs"] = jobs
    _write_json(DEFER_FILE, queue)


def oneshot_args(system_prompt: str, *, persist: bool = False) -> list[str]:
    """Minimal CLI flags for single-turn, tool-free Claude invocations."""
    args = [
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--disable-slash-commands",
        "--tools",
        "",
        "--system-prompt",
        system_prompt,
    ]
    if not persist:
        args.append("--no-session-persistence")
    return args


def agent_args(
    sop_path: str | Path,
    *,
    tools: str = "Bash,WebSearch,WebFetch",
    allowed_tools: str = "Bash(curl http://127.0.0.1:6000/*) WebSearch WebFetch",
) -> list[str]:
    """Lean CLI flags for autonomous research-agent sessions."""
    path = Path(sop_path)
    args = [
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--tools",
        tools,
        "--allowed-tools",
        allowed_tools,
    ]
    if path.exists():
        args.extend(["--system-prompt", path.read_text(encoding="utf-8")])
    return args


def run(
    prompt: str,
    *,
    cwd: str | None = None,
    timeout: int = 300,
    model: str | None = None,
    extra_args: list[str] | None = None,
) -> RunResult:
    """Run ``claude -p`` with quota checks and structured JSON output parsing."""
    until = blocked_until()
    if until is not None:
        raise QuotaExceeded("Claude usage limit active", resets_at=until)

    claude_bin = os.environ.get("CLAUDE_BIN", "claude")
    cmd = [claude_bin, "-p", prompt, "--output-format", "json"]
    if model:
        cmd.extend(["--model", model])
    if extra_args:
        cmd.extend(extra_args)

    proc = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    combined = f"{stdout}\n{stderr}".strip()

    text = stdout.strip()
    session_id: str | None = None
    cost_usd: float | None = None
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                session_id = payload.get("session_id")
                cost_usd = payload.get("total_cost_usd")
                if cost_usd is None:
                    cost_usd = payload.get("cost_usd")
                if isinstance(payload.get("result"), str):
                    text = payload["result"]
                if payload.get("is_error"):
                    check(text or combined)
        except ValueError:
            pass

    check(combined)
    if proc.returncode != 0:
        detail = (stderr or text or f"claude exited with code {proc.returncode}").strip()
        raise RuntimeError(detail[:500])

    return RunResult(
        text=text,
        session_id=session_id,
        cost_usd=cost_usd,
        returncode=proc.returncode,
    )


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Claude CLI quota guard helper")
    sub = parser.add_subparsers(dest="command", required=True)

    note = sub.add_parser("note-limit", help="Record a quota limit from a log file")
    note.add_argument("--text-file", type=Path, required=True)
    note.add_argument("--job", default="")

    defer_cmd = sub.add_parser("defer", help="Queue a command to run after quota reset")
    defer_cmd.add_argument("--job", required=True)
    defer_cmd.add_argument("--cwd", default=None)
    defer_cmd.add_argument("cmd", nargs=argparse.REMAINDER)

    args = parser.parse_args()
    if args.command == "note-limit":
        if args.text_file.exists():
            try:
                check(args.text_file.read_text(encoding="utf-8", errors="ignore"), job=args.job)
            except QuotaExceeded:
                return 0
        return 0

    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    defer(args.job, cmd, blocked_until(), cwd=args.cwd)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
