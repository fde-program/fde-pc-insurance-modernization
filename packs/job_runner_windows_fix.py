# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "langgraph==1.3.5",
#   "langgraph-checkpoint-sqlite==3.2.0",
# ]
#
# [tool.uv]
# exclude-newer = "2026-12-22T00:00:00Z"
# ///
"""Background job runner for storm claims: new evidence wakes a claim's review.

    uv run --script tools/storm/job_runner.py enqueue --claim RB-7811 --photo STORM-11-P25
    uv run --script tools/storm/job_runner.py enqueue \
        --replies fixtures/claims_set/storm/customer_replies.jsonl
    uv run --script tools/storm/job_runner.py enqueue --claim RB-7810 --wake 2026-11-04
    uv run --script tools/storm/job_runner.py run --graph my_review.graph:build
    uv run --script tools/storm/job_runner.py status

How it works:
  * One SQLite table of jobs, one row per (claim, event key), UNIQUE(claim, event_key).
    The key for a photo is "photo:" + its masked copy's SHA-256, for a customer reply
    "reply:" + the reply's id, for a timed wake-up "wake:" + the day. Queueing the same
    evidence again adds nothing, so the same evidence never runs twice.
  * `run` claims one job at a time (status queued -> running) and runs YOUR LangGraph graph
    with thread_id "job-<id>" and a SqliteSaver checkpointer on the same file. It runs with
    durability="sync": each step's checkpoint is written before the next step starts, so a
    crash cannot lose a step that finished. (LangGraph's default writes them in the
    background, which is faster but can redo a finished step after a crash.)
  * After a crash, a job left "running" by a process that is gone (or whose lease ran out) is
    run again on the same thread. LangGraph resumes after the last finished node, so steps
    that finished are not redone. A job whose graph had already finished is marked done
    without running anything.
  * If your graph pauses with interrupt() (for example, to wait for the adjuster), the job is
    marked "waiting". `resume JOB_ID --value '...'` hands the answer back.
  * Every model call's tokens are added to that claim's total. With a cap set, a claim at or
    over its cap gets no more model calls: the job is marked "capped" and stops.

IMPORTANT, read before you send anything to a customer from inside a step:
  A step that crashed partway runs AGAIN, from its start, when the job resumes. LangGraph
  saves progress between nodes, not inside one. So a customer message sent inside a step
  could go out twice. Wrap every send in send_once(key, ...) with a key that names that one
  message (for example f"{claim}:evidence-request:{n}"). send_once records the key in the
  same SQLite file before it sends, and never sends the same key twice.

The tables live in .local/storm/storm.sqlite, apart from the app's database. This file never
touches the app's tables. Nothing here deletes a job; `status` only reads.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import socket
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import MASKED_DIR, REPO_ROOT, STORM_DB, agent_photo, open_storm_db  # noqa: E402

DEFAULT_DB = STORM_DB
DEFAULT_CAP_TOKENS = 100_000  # per claim; about three times a normal claim's review
DEFAULT_LEASE_SECONDS = 15 * 60
DEFAULT_MAX_ATTEMPTS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS storm_jobs (
    id            INTEGER PRIMARY KEY,
    claim         TEXT NOT NULL,
    event_kind    TEXT NOT NULL,
    event_key     TEXT NOT NULL,
    payload       TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL DEFAULT 'queued',
    attempts      INTEGER NOT NULL DEFAULT 0,
    worker        TEXT,
    lease_until   REAL,
    resume_value  TEXT,
    last_error    TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (claim, event_key)
);
CREATE TABLE IF NOT EXISTS storm_usage (
    id             INTEGER PRIMARY KEY,
    claim          TEXT NOT NULL,
    job_id         INTEGER,
    model          TEXT,
    input_tokens   INTEGER NOT NULL,
    output_tokens  INTEGER NOT NULL,
    usd            REAL,
    at             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS storm_usage_claim ON storm_usage (claim);
CREATE TABLE IF NOT EXISTS storm_sends (
    key           TEXT PRIMARY KEY,
    claim         TEXT,
    status        TEXT NOT NULL,
    result        TEXT,
    error         TEXT,
    first_try_at  TEXT NOT NULL,
    sent_at       TEXT
);
"""

STATUSES = ("queued", "running", "waiting", "done", "failed", "capped")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(db: Path | str = DEFAULT_DB):
    """Open the storm file and make sure the runner's tables exist."""
    conn = open_storm_db(db)
    conn.executescript(SCHEMA)
    return conn


# --------------------------------------------------------------------------- event keys


def photo_key(masked_sha256: str) -> str:
    return f"photo:{masked_sha256}"


def reply_key(reply_id: str) -> str:
    return f"reply:{reply_id}"


def wake_key(day: str) -> str:
    """A timed wake-up, once per claim per day ("three days of silence")."""
    datetime.strptime(day, "%Y-%m-%d")  # raises on a bad day
    return f"wake:{day}"


def return_key(finding_id: str, number: int) -> str:
    """A finding the adjuster sent back to its step (see report.py)."""
    return f"return:{finding_id}:{number}"


# --------------------------------------------------------------------------- queue


def enqueue(
    claim: str,
    event_kind: str,
    event_key: str,
    payload: dict | None = None,
    db: Path | str = DEFAULT_DB,
) -> int | None:
    """Queue one job. Returns its id, or None if this (claim, event_key) was queued before."""
    if not claim or not event_key:
        raise ValueError("claim and event_key are required")
    conn = connect(db)
    try:
        now = _now()
        cur = conn.execute(
            "INSERT OR IGNORE INTO storm_jobs (claim, event_kind, event_key, payload,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (claim, event_kind, event_key, json.dumps(payload or {}, sort_keys=True), now, now),
        )
        return cur.lastrowid if cur.rowcount == 1 else None
    finally:
        conn.close()


def enqueue_photo(
    claim: str, photo: str | Path, db: Path | str = DEFAULT_DB, masked_dir: Path = MASKED_DIR
) -> int | None:
    """Queue a photo for a claim. Only a listed masked copy can be queued (see storage.py)."""
    checked = agent_photo(photo, masked_dir)
    payload = {"photo_id": checked.photo_id, "path": str(checked.path), "sha256": checked.sha256}
    return enqueue(claim, "photo", photo_key(checked.sha256), payload, db)


def enqueue_reply(
    claim: str,
    reply_id: str,
    text: str = "",
    attach: str | None = None,
    db: Path | str = DEFAULT_DB,
) -> int | None:
    payload = {"reply_id": reply_id, "text": text, "attach": attach}
    return enqueue(claim, "reply", reply_key(reply_id), payload, db)


def enqueue_wake(claim: str, day: str, db: Path | str = DEFAULT_DB) -> int | None:
    return enqueue(claim, "wake", wake_key(day), {"day": day}, db)


def enqueue_replies_file(path: Path, db: Path | str = DEFAULT_DB) -> dict:
    """Queue every line of a customer_replies.jsonl file.

    Those lines have no id of their own, so the id is "<claim>:after-<after_request>",
    which is unique per claim in the fixture.
    """
    added, skipped = [], []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        reply_id = row.get("id") or f"{row['claim']}:after-{row['after_request']}"
        job = enqueue_reply(row["claim"], reply_id, row.get("text", ""), row.get("attach"), db)
        (added if job else skipped).append(reply_id)
    return {"added": added, "already_queued": skipped}


# --------------------------------------------------------------------------- usage and caps


@dataclass
class Caps:
    tokens: int | None = DEFAULT_CAP_TOKENS
    usd: float | None = None
    price_in_per_mtok: float | None = None
    price_out_per_mtok: float | None = None

    def usd_for(self, input_tokens: int, output_tokens: int) -> float | None:
        if self.price_in_per_mtok is None or self.price_out_per_mtok is None:
            return None
        return (
            input_tokens * self.price_in_per_mtok + output_tokens * self.price_out_per_mtok
        ) / 1_000_000


class ClaimOverBudget(RuntimeError):
    """The claim reached its cap. No more model calls for it until the cap is raised."""


def record_usage(
    claim: str,
    input_tokens: int,
    output_tokens: int,
    model: str | None = None,
    job_id: int | None = None,
    caps: Caps | None = None,
    db: Path | str = DEFAULT_DB,
    conn=None,
) -> None:
    """Add one model call's tokens to a claim's total. The runner calls this for you."""
    caps = caps or Caps()
    own = conn is None
    conn = conn or connect(db)
    try:
        conn.execute(
            "INSERT INTO storm_usage (claim, job_id, model, input_tokens, output_tokens, usd, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                claim,
                job_id,
                model,
                int(input_tokens),
                int(output_tokens),
                caps.usd_for(int(input_tokens), int(output_tokens)),
                _now(),
            ),
        )
    finally:
        if own:
            conn.close()


def claim_spend(claim: str, db: Path | str = DEFAULT_DB, conn=None) -> dict:
    own = conn is None
    conn = conn or connect(db)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens,"
            " COALESCE(SUM(output_tokens), 0) AS output_tokens, SUM(usd) AS usd"
            " FROM storm_usage WHERE claim = ?",
            (claim,),
        ).fetchone()
        return {
            "claim": claim,
            "calls": row["calls"],
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "tokens": row["input_tokens"] + row["output_tokens"],
            "usd": row["usd"],
        }
    finally:
        if own:
            conn.close()


def over_cap(spend: dict, caps: Caps) -> str | None:
    if caps.tokens and spend["tokens"] >= caps.tokens:
        return f"{spend['tokens']} tokens used, cap is {caps.tokens}"
    if caps.usd is not None and spend["usd"] is not None and spend["usd"] >= caps.usd:
        return f"${spend['usd']:.4f} spent, cap is ${caps.usd:.4f}"
    return None


def _usage_from_result(response) -> tuple[int, int, str | None]:
    """Pull token counts out of a LangChain LLMResult (works for ChatAnthropic and others)."""
    input_tokens = output_tokens = 0
    model = None
    for generations in getattr(response, "generations", []) or []:
        for gen in generations:
            message = getattr(gen, "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
            input_tokens += int(usage.get("input_tokens", 0) or 0)
            output_tokens += int(usage.get("output_tokens", 0) or 0)
            meta = getattr(message, "response_metadata", None) or {}
            model = model or meta.get("model_name") or meta.get("model")
    if not (input_tokens or output_tokens):
        extra = getattr(response, "llm_output", None) or {}
        usage = extra.get("usage") or extra.get("token_usage") or {}
        input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        model = model or extra.get("model_name") or extra.get("model")
    return input_tokens, output_tokens, model


def make_cost_meter(claim: str, job_id: int | None, caps: Caps, conn):
    """A LangChain callback that records every model call for this claim and enforces the cap.

    Before a call: if the claim is at or over its cap, the call is refused (ClaimOverBudget).
    After a call: its tokens are recorded. The call that crosses the cap still completes;
    the next one is refused.
    """
    from langchain_core.callbacks import BaseCallbackHandler

    class CostMeter(BaseCallbackHandler):
        raise_error = True  # let ClaimOverBudget stop the graph

        def _check(self) -> None:
            reason = over_cap(claim_spend(claim, conn=conn), caps)
            if reason:
                raise ClaimOverBudget(f"{claim}: {reason}")

        def on_chat_model_start(self, serialized, messages, **kwargs) -> None:
            self._check()

        def on_llm_start(self, serialized, prompts, **kwargs) -> None:
            self._check()

        def on_llm_end(self, response, **kwargs) -> None:
            input_tokens, output_tokens, model = _usage_from_result(response)
            record_usage(claim, input_tokens, output_tokens, model, job_id, caps, conn=conn)

    return CostMeter()


# --------------------------------------------------------------------------- send_once


@dataclass(frozen=True)
class SendResult:
    """status: "sent" (sent now), "already_sent" (sent before), or "needs_check"."""

    status: str
    key: str
    result: Any = None

    @property
    def sent_now(self) -> bool:
        return self.status == "sent"


def send_once(
    key: str,
    send: Callable[..., Any],
    *args,
    db: Path | str = DEFAULT_DB,
    claim: str | None = None,
    **kwargs,
) -> SendResult:
    """Call send(*args, **kwargs) at most once per key, ever, across crashes and restarts.

    The key is written to storm_sends BEFORE the send, then marked sent after it. So:
      * the key was sent before: nothing is sent; returns "already_sent" and the saved result.
      * an earlier try crashed or raised between those two writes: nothing is sent; returns
        "needs_check", because that message may already have gone out. A person checks, then
        runs `job_runner.py forget-send KEY` if it truly did not go.
    send's return value is saved as JSON (use str() for anything else).
    """
    if not key:
        raise ValueError("send_once needs a key that names this one message")
    conn = connect(db)
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO storm_sends (key, claim, status, first_try_at)"
            " VALUES (?, ?, 'pending', ?)",
            (key, claim, _now()),
        )
        if cur.rowcount == 0:
            row = conn.execute(
                "SELECT status, result FROM storm_sends WHERE key = ?", (key,)
            ).fetchone()
            if row["status"] == "sent":
                saved = json.loads(row["result"]) if row["result"] else None
                return SendResult("already_sent", key, saved)
            return SendResult("needs_check", key)
        try:
            result = send(*args, **kwargs)
        except Exception as exc:
            conn.execute(
                "UPDATE storm_sends SET error = ? WHERE key = ?",
                (f"{type(exc).__name__}: {exc}", key),
            )
            raise
        conn.execute(
            "UPDATE storm_sends SET status = 'sent', result = ?, sent_at = ? WHERE key = ?",
            (json.dumps(result, default=str), _now(), key),
        )
        return SendResult("sent", key, result)
    finally:
        conn.close()


def forget_send(key: str, db: Path | str = DEFAULT_DB) -> bool:
    """After a person checked that a "needs_check" message did NOT go out, allow it again."""
    conn = connect(db)
    try:
        cur = conn.execute("DELETE FROM storm_sends WHERE key = ? AND status = 'pending'", (key,))
        return cur.rowcount == 1
    finally:
        conn.close()


# --------------------------------------------------------------------------- the runner


class JobInput(TypedDict, total=False):
    """The keys every job starts with. Add them to your graph's state, for example:

    class Review(JobInput, total=False):
        evidence_notes: list[str]
    """

    job_id: int
    claim: str
    event_kind: str
    event_key: str
    payload: dict


def default_input(job: dict) -> dict:
    return {
        "job_id": job["id"],
        "claim": job["claim"],
        "event_kind": job["event_kind"],
        "event_key": job["event_key"],
        "payload": json.loads(job["payload"] or "{}"),
    }


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _worker_gone(worker: str | None) -> bool:
    """True if the worker that holds a job ran on this machine and its process has exited."""
    if not worker or ":" not in worker:
        return True
    host, _, pid = worker.rpartition(":")
    if host != socket.gethostname() or not pid.isdigit():
        return False
    if int(pid) == os.getpid():
        return False
    if sys.platform == "win32":
        return _windows_process_gone(int(pid))
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def _windows_process_gone(pid: int) -> bool:
    """On Windows os.kill(pid, 0) sends Ctrl+C instead of checking, so ask the system directly."""
    import ctypes
    from ctypes import wintypes

    synchronize, access_denied, wait_timeout = 0x00100000, 5, 0x102
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return ctypes.get_last_error() != access_denied
    try:
        return kernel32.WaitForSingleObject(handle, 0) != wait_timeout
    finally:
        kernel32.CloseHandle(handle)


@dataclass
class RunSummary:
    done: list[int] = field(default_factory=list)
    waiting: list[int] = field(default_factory=list)
    capped: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    retry: list[int] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("done", "waiting", "capped", "failed", "retry")}


class JobRunner:
    """Runs queued jobs through your graph.

    graph: an uncompiled StateGraph (the runner compiles it with its checkpointer), or a
    function that takes a checkpointer and returns a compiled graph.
    """

    def __init__(
        self,
        graph=None,
        db: Path | str = DEFAULT_DB,
        caps: Caps | None = None,
        make_input: Callable[[dict], dict] = default_input,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        self.db = Path(db)
        self.caps = caps or Caps()
        self.make_input = make_input
        self.lease_seconds = lease_seconds
        self.max_attempts = max_attempts
        self.worker = _worker_id()
        self.conn = connect(self.db)
        self._graph_source = graph
        self._app = None
        self._saver_conn = None

    # -- graph

    @property
    def app(self):
        if self._app is None:
            if self._graph_source is None:
                raise RuntimeError("JobRunner needs a graph to run jobs")
            import sqlite3

            from langgraph.checkpoint.sqlite import SqliteSaver

            self._saver_conn = sqlite3.connect(self.db, timeout=30, check_same_thread=False)
            self._saver_conn.execute("PRAGMA busy_timeout=30000")
            saver = SqliteSaver(self._saver_conn)
            source = self._graph_source
            if hasattr(source, "compile"):
                self._app = source.compile(checkpointer=saver)
            else:
                self._app = source(saver)
        return self._app

    def close(self) -> None:
        self.conn.close()
        if self._saver_conn is not None:
            self._saver_conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- claiming

    def _claim_next(self) -> dict | None:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(
                "SELECT * FROM storm_jobs WHERE status IN ('queued', 'running') ORDER BY id"
            ).fetchall()
            chosen = None
            for row in rows:
                if row["status"] == "queued":
                    chosen = row
                    break
                lease_over = row["lease_until"] is None or row["lease_until"] < time.time()
                if lease_over or _worker_gone(row["worker"]):
                    chosen = row  # left running by a crashed or stuck worker: resume it
                    break
            if chosen is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE storm_jobs SET status = 'running', worker = ?, lease_until = ?,"
                " attempts = attempts + 1, updated_at = ? WHERE id = ?",
                (self.worker, time.time() + self.lease_seconds, _now(), chosen["id"]),
            )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        job = dict(chosen)
        job["attempts"] += 1
        return job

    def _finish(self, job_id: int, status: str, error: str | None = None) -> None:
        self.conn.execute(
            "UPDATE storm_jobs SET status = ?, last_error = ?, worker = NULL, lease_until = NULL,"
            " updated_at = ? WHERE id = ?",
            (status, error, _now(), job_id),
        )

    # -- running

    def run(self, limit: int | None = None) -> RunSummary:
        """Run queued jobs (and resume crashed ones) until none are left or limit is reached."""
        summary = RunSummary()
        count = 0
        while limit is None or count < limit:
            job = self._claim_next()
            if job is None:
                break
            count += 1
            outcome = self.run_job(job)
            getattr(summary, outcome).append(job["id"])
        return summary

    def run_job(self, job: dict) -> str:
        from langgraph.types import Command

        claim = job["claim"]
        config = {
            "configurable": {"thread_id": f"job-{job['id']}"},
            "callbacks": [make_cost_meter(claim, job["id"], self.caps, self.conn)],
            "metadata": {"claim": claim, "job_id": job["id"], "event_kind": job["event_kind"]},
        }
        try:
            snap = self.app.get_state(config)
            if snap.created_at is not None and not snap.next:
                self._finish(job["id"], "done")  # finished before a crash: nothing to redo
                return "done"
            reason = over_cap(claim_spend(claim, conn=self.conn), self.caps)
            if reason:
                self._finish(job["id"], "capped", f"{claim}: {reason}")
                return "capped"
            if job.get("resume_value") is not None:
                self.app.invoke(
                    Command(resume=json.loads(job["resume_value"])), config, durability="sync"
                )
                self.conn.execute(
                    "UPDATE storm_jobs SET resume_value = NULL WHERE id = ?", (job["id"],)
                )
            elif snap.next:
                self.app.invoke(
                    None, config, durability="sync"
                )  # resume after the last finished node
            else:
                self.app.invoke(self.make_input(job), config, durability="sync")
        except ClaimOverBudget as exc:
            self._finish(job["id"], "capped", str(exc))
            return "capped"
        except KeyboardInterrupt:
            self._finish(job["id"], "queued", "stopped by hand; resumes on the next run")
            raise
        except Exception as exc:  # the step raised: retry from the checkpoint, up to a limit
            detail = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}"
            if job["attempts"] < self.max_attempts:
                self._finish(job["id"], "queued", detail)
                return "retry"
            self._finish(job["id"], "failed", detail)
            return "failed"
        after = self.app.get_state(config)
        if after.next:
            self._finish(job["id"], "waiting")  # paused with interrupt(), for a person
            return "waiting"
        self._finish(job["id"], "done")
        return "done"


def resume(job_id: int, value: Any, db: Path | str = DEFAULT_DB) -> bool:
    """Hand an answer to a job that paused with interrupt(). The next `run` continues it."""
    conn = connect(db)
    try:
        cur = conn.execute(
            "UPDATE storm_jobs SET status = 'queued', resume_value = ?, updated_at = ?"
            " WHERE id = ? AND status = 'waiting'",
            (json.dumps(value), _now(), job_id),
        )
        return cur.rowcount == 1
    finally:
        conn.close()


def retry(job_id: int, db: Path | str = DEFAULT_DB) -> bool:
    """Put a failed or capped job back in the queue (raise the cap first for a capped one)."""
    conn = connect(db)
    try:
        cur = conn.execute(
            "UPDATE storm_jobs SET status = 'queued', attempts = 0, updated_at = ?"
            " WHERE id = ? AND status IN ('failed', 'capped')",
            (_now(), job_id),
        )
        return cur.rowcount == 1
    finally:
        conn.close()


def status(db: Path | str = DEFAULT_DB, claim: str | None = None) -> dict:
    """Read-only overview: job counts, each job, spend per claim, messages that need a check."""
    conn = connect(db)
    try:
        # "? IS NULL OR claim = ?" keeps one fixed query for one claim or all of them.
        args = (claim, claim)
        jobs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, claim, event_kind, event_key, status, attempts, last_error, updated_at"
                " FROM storm_jobs WHERE ? IS NULL OR claim = ? ORDER BY id",
                args,
            )
        ]
        counts = {s: 0 for s in STATUSES}
        for job in jobs:
            counts[job["status"]] = counts.get(job["status"], 0) + 1
            if job["last_error"]:
                job["last_error"] = job["last_error"].splitlines()[0]
        used = conn.execute(
            "SELECT DISTINCT claim FROM storm_usage WHERE ? IS NULL OR claim = ?", args
        )
        claims = sorted({j["claim"] for j in jobs} | {r[0] for r in used})
        spend = [claim_spend(c, conn=conn) for c in claims]
        checks = [
            dict(r)
            for r in conn.execute(
                "SELECT key, claim, error, first_try_at FROM storm_sends WHERE status = 'pending'"
            )
        ]
        return {"counts": counts, "jobs": jobs, "spend": spend, "sends_to_check": checks}
    finally:
        conn.close()


# --------------------------------------------------------------------------- example graph


def example_graph(checkpointer=None):
    """A two-step graph with no model call, to try the runner before yours is ready."""
    from langgraph.graph import END, START, StateGraph

    class Example(JobInput, total=False):
        evidence_note: str
        fraud_note: str

    def evidence(state: Example) -> dict:
        return {"evidence_note": f"looked at {state['event_kind']} {state['event_key'][:20]}"}

    def fraud(state: Example) -> dict:
        return {"fraud_note": "no flag (example step)"}

    builder = StateGraph(Example)
    builder.add_node("evidence", evidence)
    builder.add_node("fraud", fraud)
    builder.add_edge(START, "evidence")
    builder.add_edge("evidence", "fraud")
    builder.add_edge("fraud", END)
    return builder.compile(checkpointer=checkpointer)


def load_graph(spec: str):
    """ "example", or "module.path:attribute" (a StateGraph, or a function of a checkpointer)."""
    if spec == "example":
        return example_graph
    module_name, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit("--graph must look like my_package.my_module:build")
    for path in (Path.cwd(), REPO_ROOT):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    return getattr(importlib.import_module(module_name), attr)


# --------------------------------------------------------------------------- command line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Background job runner for storm claims.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="storm SQLite file")
    sub = parser.add_subparsers(dest="command", required=True)

    enq = sub.add_parser("enqueue", help="queue new evidence or a wake-up")
    enq.add_argument("--claim")
    group = enq.add_mutually_exclusive_group(required=True)
    group.add_argument("--photo", help="a masked copy (path or photo id)")
    group.add_argument("--reply-id", help="a customer reply's id")
    group.add_argument("--wake", metavar="YYYY-MM-DD", help="a timed wake-up for that day")
    group.add_argument("--replies", type=Path, help="queue every line of customer_replies.jsonl")
    enq.add_argument("--text", default="", help="the reply's text (with --reply-id)")

    run = sub.add_parser("run", help="run queued jobs through your graph")
    run.add_argument("--graph", required=True, help='"example" or module.path:attribute')
    run.add_argument("--limit", type=int, default=None)
    run.add_argument(
        "--cap-tokens",
        type=int,
        default=DEFAULT_CAP_TOKENS,
        help="per-claim token cap (0 = no cap)",
    )
    run.add_argument("--cap-usd", type=float, default=None, help="per-claim dollar cap")
    run.add_argument("--price-in", type=float, default=None, help="$ per million input tokens")
    run.add_argument("--price-out", type=float, default=None, help="$ per million output tokens")
    run.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS)

    st = sub.add_parser("status", help="show jobs, spend per claim and sends to check")
    st.add_argument("--claim")

    res = sub.add_parser("resume", help="answer a job that paused with interrupt()")
    res.add_argument("job_id", type=int)
    res.add_argument("--value", required=True, help="JSON value handed to interrupt()")

    rt = sub.add_parser("retry", help="queue a failed or capped job again")
    rt.add_argument("job_id", type=int)

    fs = sub.add_parser("forget-send", help="after checking by hand that a message did NOT go")
    fs.add_argument("key")

    args = parser.parse_args(argv)
    if args.command == "enqueue":
        if args.replies:
            print(json.dumps(enqueue_replies_file(args.replies, args.db), indent=1))
            return 0
        if not args.claim:
            parser.error("--claim is required")
        if args.photo:
            job = enqueue_photo(args.claim, args.photo, args.db)
        elif args.reply_id:
            job = enqueue_reply(args.claim, args.reply_id, args.text, db=args.db)
        else:
            job = enqueue_wake(args.claim, args.wake, args.db)
        print(json.dumps({"job_id": job, "new": job is not None}))
        return 0
    if args.command == "run":
        caps = Caps(
            tokens=args.cap_tokens or None,
            usd=args.cap_usd,
            price_in_per_mtok=args.price_in,
            price_out_per_mtok=args.price_out,
        )
        with JobRunner(
            load_graph(args.graph), args.db, caps, max_attempts=args.max_attempts
        ) as runner:
            print(json.dumps(runner.run(args.limit).as_dict()))
        return 0
    if args.command == "status":
        print(json.dumps(status(args.db, args.claim), indent=1))
        return 0
    if args.command == "resume":
        ok = resume(args.job_id, json.loads(args.value), args.db)
        print("queued to resume" if ok else "no waiting job with that id")
        return 0 if ok else 1
    if args.command == "retry":
        ok = retry(args.job_id, args.db)
        print("queued again" if ok else "no failed or capped job with that id")
        return 0 if ok else 1
    ok = forget_send(args.key, args.db)
    print(
        "cleared; the next send_once with this key will send"
        if ok
        else "no unchecked send with that key"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
