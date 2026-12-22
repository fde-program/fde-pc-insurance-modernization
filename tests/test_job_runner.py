from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("langgraph.checkpoint.sqlite")
from scripts.job_runner import build, enqueue, run_pending, setup  # noqa: E402


def test_a_job_survives_a_crash_and_never_runs_twice(tmp_path):
    calls = []

    def evidence(state):
        calls.append("evidence")
        return {}

    def fraud(state):
        calls.append("fraud")
        return {}

    def crash(state):
        raise RuntimeError("the power went out")

    first = sqlite3.connect(tmp_path / "jobs.db", check_same_thread=False)
    setup(first)
    assert enqueue(first, "RB-7811", "reply-1")
    assert not enqueue(first, "RB-7811", "reply-1")
    with pytest.raises(RuntimeError):
        run_pending(first, build(first, evidence, crash))
    first.close()

    again = sqlite3.connect(tmp_path / "jobs.db", check_same_thread=False)
    app = build(again, evidence, fraud)
    assert run_pending(again, app) == 1
    assert calls == ["evidence", "fraud"]
    assert run_pending(again, app) == 0
    again.close()
