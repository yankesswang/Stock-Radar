import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import claude_guard


def test_oneshot_and_agent_args(tmp_path: Path):
    one = claude_guard.oneshot_args("Be concise.")
    assert "--system-prompt" in one
    assert "Be concise." in one
    assert "--no-session-persistence" in one

    persisted = claude_guard.oneshot_args("Keep session", persist=True)
    assert "--no-session-persistence" not in persisted

    sop = tmp_path / "SOP.md"
    sop.write_text("Follow SOP.", encoding="utf-8")
    agent = claude_guard.agent_args(sop)
    assert "--system-prompt" in agent
    assert "Follow SOP." in agent


def test_quota_record_and_check_persist_block(tmp_path: Path, monkeypatch):
    state_file = tmp_path / "state.json"
    defer_file = tmp_path / "defer.json"
    monkeypatch.setattr(claude_guard, "STATE_FILE", state_file)
    monkeypatch.setattr(claude_guard, "DEFER_FILE", defer_file)

    assert claude_guard.blocked_until() is None

    future = time.time() + 600
    claude_guard.record({"status": "rejected", "resetsAt": future, "rateLimitType": "session"})
    assert claude_guard.blocked_until() == pytest.approx(future, abs=1.0)

    claude_guard.defer("daily-job", ["echo", "hi"], future, cwd=str(tmp_path))
    saved = json.loads(defer_file.read_text(encoding="utf-8"))
    assert saved["jobs"]["daily-job"]["cmd"] == ["echo", "hi"]


def test_check_detects_limit_and_raises(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(claude_guard, "STATE_FILE", tmp_path / "state.json")

    claude_guard.check("Normal output without errors")
    with pytest.raises(claude_guard.QuotaExceeded) as exc_info:
        claude_guard.check("You've hit your session limit · resets 5:40am", job="test")

    assert exc_info.value.resets_at is not None
    assert claude_guard.blocked_until() is not None


def test_run_parses_json_result(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(claude_guard, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(
        claude_guard.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"result": "ok", "session_id": "s-1", "total_cost_usd": 0.02}),
            stderr="",
        ),
    )

    res = claude_guard.run("hello")
    assert res.text == "ok"
    assert res.session_id == "s-1"
    assert res.cost_usd == pytest.approx(0.02)
