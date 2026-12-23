"""The job runner: dedupe, crash and resume, per-claim cap, interrupts, send_once."""

import json
import socket
import subprocess
import sys
import textwrap
import time

import job_runner as jr
import pytest
from conftest import TOOLS
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from storage import NotAllowedForAgent


class FakeChat(BaseChatModel):
    """A made-up chat model that reports 600 input and 100 output tokens per call."""

    calls: list = []

    @property
    def _llm_type(self) -> str:
        return "fake-chat"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls.append(messages)
        message = AIMessage(
            content="looks fine",
            usage_metadata={"input_tokens": 600, "output_tokens": 100, "total_tokens": 700},
            response_metadata={"model_name": "fake-chat-1"},
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


def two_calls_graph(model):
    def review(state: jr.JobInput) -> dict:
        model.invoke("first look")
        model.invoke("second look")
        return {}

    builder = StateGraph(jr.JobInput)
    builder.add_node("review", review)
    builder.add_edge(START, "review")
    builder.add_edge("review", END)
    return builder


def test_same_evidence_queued_twice_makes_one_job(tmp_path):
    db = tmp_path / "storm.sqlite"
    assert jr.enqueue("RB-0001", "photo", jr.photo_key("abc"), db=db) is not None
    assert jr.enqueue("RB-0001", "photo", jr.photo_key("abc"), db=db) is None
    assert jr.enqueue_reply("RB-0001", "RB-0001:after-1", "here", db=db) is not None
    assert jr.enqueue_reply("RB-0001", "RB-0001:after-1", "here again", db=db) is None
    assert jr.enqueue_wake("RB-0001", "2026-11-04", db=db) is not None
    assert jr.enqueue_wake("RB-0001", "2026-11-04", db=db) is None
    assert jr.enqueue_wake("RB-0001", "2026-11-05", db=db) is not None
    # The same image on another claim is its own job (and a plain-code fraud check).
    assert jr.enqueue("RB-0002", "photo", jr.photo_key("abc"), db=db) is not None
    assert jr.status(db)["counts"]["queued"] == 5


def test_replies_file_uses_claim_and_request_number(tmp_path):
    replies = tmp_path / "customer_replies.jsonl"
    replies.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "claim": "RB-0001",
                    "after_request": 1,
                    "text": "another one",
                    "attach": "STORM-90-P02",
                },
                {"claim": "RB-0001", "after_request": 2, "text": "inside"},
                {"claim": "RB-0007", "after_request": 1, "text": "why?"},
            ]
        )
    )
    db = tmp_path / "storm.sqlite"
    first = jr.enqueue_replies_file(replies, db)
    again = jr.enqueue_replies_file(replies, db)
    assert first["added"] == ["RB-0001:after-1", "RB-0001:after-2", "RB-0007:after-1"]
    assert again["added"] == [] and len(again["already_queued"]) == 3


def test_only_masked_copies_can_be_queued(masked_env):
    db = masked_env["db"]
    job = jr.enqueue_photo("RB-0001", "STORM-91-P01", db, masked_env["masked"])
    assert job is not None
    assert jr.enqueue_photo("RB-0001", "STORM-91-P01", db, masked_env["masked"]) is None
    with pytest.raises(NotAllowedForAgent):
        jr.enqueue_photo(
            "RB-0001", masked_env["originals"] / "STORM-91-P02.jpg", db, masked_env["masked"]
        )
    key = jr.status(db)["jobs"][0]["event_key"]
    assert key == "photo:" + masked_env["report"]["agent_inputs"]["STORM-91-P01"]


CRASH_GRAPH = textwrap.dedent("""
    import os, sys
    from pathlib import Path
    sys.path.insert(0, {tools!r})
    from job_runner import JobInput, send_once
    from langgraph.graph import END, START, StateGraph

    HERE = Path(__file__).parent

    def log(line):
        with open(HERE / "steps.log", "a") as f:
            f.write(line + "\\n")

    def evidence(state):
        log("evidence " + state["claim"])
        return {{}}

    def ask_customer(state):
        log("ask_customer started " + state["claim"])
        send_once(state["claim"] + ":evidence-request:1",
                  lambda: log("SENT evidence request " + state["claim"]) or "queued",
                  db=os.environ["STORM_DB"], claim=state["claim"])
        if os.environ.get("CRASH") and not (HERE / "crashed").exists():
            (HERE / "crashed").write_text("yes")
            os._exit(1)  # a real crash: no cleanup, no status update
        log("ask_customer finished " + state["claim"])
        return {{}}

    def build(checkpointer):
        g = StateGraph(JobInput)
        g.add_node("evidence", evidence)
        g.add_node("ask_customer", ask_customer)
        g.add_edge(START, "evidence")
        g.add_edge("evidence", "ask_customer")
        g.add_edge("ask_customer", END)
        return g.compile(checkpointer=checkpointer)
""")


def _run_cli(tmp_path, db, *args, env_extra=None):
    import os

    env = {**os.environ, "STORM_DB": str(db), **(env_extra or {})}
    command = [sys.executable, str(TOOLS / "job_runner.py"), "--db", str(db), *args]
    return subprocess.run(  # noqa: S603
        command,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_crash_mid_job_resumes_after_restart_and_never_sends_twice(tmp_path):
    (tmp_path / "crashgraph.py").write_text(CRASH_GRAPH.format(tools=str(TOOLS)))
    db = tmp_path / "storm.sqlite"
    assert (
        _run_cli(tmp_path, db, "enqueue", "--claim", "RB-0001", "--wake", "2026-11-04").returncode
        == 0
    )

    crashed = _run_cli(tmp_path, db, "run", "--graph", "crashgraph:build", env_extra={"CRASH": "1"})
    assert crashed.returncode == 1, crashed.stderr  # the process died mid-job
    assert jr.status(db)["counts"]["running"] == 1  # left running by a process that is gone

    restarted = _run_cli(tmp_path, db, "run", "--graph", "crashgraph:build")
    assert restarted.returncode == 0, restarted.stderr
    assert json.loads(restarted.stdout)["done"] == [1]

    lines = (tmp_path / "steps.log").read_text().splitlines()
    assert lines.count("evidence RB-0001") == 1  # finished before the crash: not redone
    assert lines.count("ask_customer started RB-0001") == 2  # crashed partway: runs again
    assert lines.count("ask_customer finished RB-0001") == 1
    assert lines.count("SENT evidence request RB-0001") == 1  # send_once kept it to one

    again = _run_cli(tmp_path, db, "run", "--graph", "crashgraph:build")
    assert json.loads(again.stdout)["done"] == []
    assert (tmp_path / "steps.log").read_text().splitlines() == lines  # nothing ran
    jobs = jr.status(db)["jobs"]
    assert [(j["status"], j["attempts"]) for j in jobs] == [("done", 2)]


def _counting_graph(calls):
    def evidence(state: jr.JobInput) -> dict:
        calls.append(("evidence", state["event_key"]))
        return {}

    def fraud(state: jr.JobInput) -> dict:
        calls.append(("fraud", state["event_key"]))
        return {}

    builder = StateGraph(jr.JobInput)
    builder.add_node("evidence", evidence)
    builder.add_node("fraud", fraud)
    builder.add_edge(START, "evidence")
    builder.add_edge("evidence", "fraud")
    builder.add_edge("fraud", END)
    return builder


def test_job_finished_before_a_crash_is_not_run_again(tmp_path):
    db = tmp_path / "storm.sqlite"
    calls = []
    job = jr.enqueue("RB-0004", "reply", jr.reply_key("r1"), db=db)
    with jr.JobRunner(_counting_graph(calls), db) as runner:
        assert runner.run().done == [job]
        # Pretend the process died after the graph finished but before the row said done.
        runner.conn.execute(
            "UPDATE storm_jobs SET status = 'running', worker = ?, lease_until = ? WHERE id = ?",
            (f"{socket.gethostname()}:999999999", time.time() + 999, job),
        )
    with jr.JobRunner(_counting_graph(calls), db) as runner:
        assert runner.run().done == [job]
    assert calls == [("evidence", "reply:r1"), ("fraud", "reply:r1")]


def test_a_job_held_by_a_live_worker_waits_for_its_lease(tmp_path):
    db = tmp_path / "storm.sqlite"
    calls = []
    job = jr.enqueue("RB-0005", "reply", jr.reply_key("r1"), db=db)
    conn = jr.connect(db)
    conn.execute(
        "UPDATE storm_jobs SET status = 'running', worker = 'other-host:1',"
        " lease_until = ? WHERE id = ?",
        (time.time() + 600, job),
    )
    with jr.JobRunner(_counting_graph(calls), db) as runner:
        assert runner.run().done == []  # another machine holds it and its lease is live
    conn.execute("UPDATE storm_jobs SET lease_until = ? WHERE id = ?", (time.time() - 1, job))
    conn.close()
    with jr.JobRunner(_counting_graph(calls), db) as runner:
        assert runner.run().done == [job]  # lease ran out: taken over


def test_per_claim_cap_stops_the_claim_and_not_others(tmp_path):
    db = tmp_path / "storm.sqlite"
    model = FakeChat()
    model.calls.clear()
    first = jr.enqueue("RB-0001", "reply", jr.reply_key("a"), db=db)
    second = jr.enqueue("RB-0001", "reply", jr.reply_key("b"), db=db)
    other = jr.enqueue("RB-0002", "reply", jr.reply_key("a"), db=db)
    caps = jr.Caps(tokens=1000, price_in_per_mtok=1.0, price_out_per_mtok=5.0)
    with jr.JobRunner(two_calls_graph(model), db, caps) as runner:
        summary = runner.run()
    # Job 1: call 1 (700 tokens, under 1000) and call 2 (1400) both run; the cap is crossed.
    # Job 2, same claim: refused before it starts. Job 3, another claim: runs.
    assert summary.done == [first, other]
    assert summary.capped == [second]
    assert len(model.calls) == 4
    spend = {s["claim"]: s for s in jr.status(db)["spend"]}
    assert spend["RB-0001"]["tokens"] == 1400 and spend["RB-0001"]["calls"] == 2
    assert spend["RB-0001"]["usd"] == pytest.approx(2 * (600 * 1.0 + 100 * 5.0) / 1e6)
    assert spend["RB-0002"]["tokens"] == 1400


def test_cap_refuses_the_next_model_call_inside_a_step(tmp_path):
    db = tmp_path / "storm.sqlite"
    model = FakeChat()
    model.calls.clear()
    job = jr.enqueue("RB-0003", "reply", jr.reply_key("a"), db=db)
    with jr.JobRunner(two_calls_graph(model), db, jr.Caps(tokens=500)) as runner:
        assert runner.run().capped == [job]
    assert len(model.calls) == 1  # the second call was refused before it was made
    row = jr.status(db)["jobs"][0]
    assert row["status"] == "capped" and "cap is 500" in row["last_error"]
    assert jr.retry(job, db)  # after raising the cap, a person can queue it again
    with jr.JobRunner(two_calls_graph(model), db, jr.Caps(tokens=10_000)) as runner:
        assert runner.run().done == [job]


def test_interrupt_waits_for_a_person_then_resumes(tmp_path):
    db = tmp_path / "storm.sqlite"
    seen = []

    def adjuster_check(state: jr.JobInput) -> dict:
        seen.append(interrupt({"question": "send this request?"}))
        return {}

    builder = StateGraph(jr.JobInput)
    builder.add_node("adjuster_check", adjuster_check)
    builder.add_edge(START, "adjuster_check")
    builder.add_edge("adjuster_check", END)
    job = jr.enqueue("RB-0006", "photo", jr.photo_key("x"), db=db)
    with jr.JobRunner(builder, db) as runner:
        assert runner.run().waiting == [job]
        assert runner.run().waiting == []  # a waiting job is not picked up again
    assert jr.resume(job, {"approved": True}, db)
    with jr.JobRunner(builder, db) as runner:
        assert runner.run().done == [job]
    assert seen == [{"approved": True}]


def test_a_step_that_raises_is_retried_then_marked_failed(tmp_path):
    db = tmp_path / "storm.sqlite"
    tries = []

    def flaky(state: jr.JobInput) -> dict:
        tries.append(1)
        raise ValueError("model timed out")

    builder = StateGraph(jr.JobInput)
    builder.add_node("flaky", flaky)
    builder.add_edge(START, "flaky")
    builder.add_edge("flaky", END)
    job = jr.enqueue("RB-0007", "photo", jr.photo_key("y"), db=db)
    with jr.JobRunner(builder, db, max_attempts=2) as runner:
        summary = runner.run()
    assert summary.retry == [job] and summary.failed == [job]
    assert len(tries) == 2
    assert jr.status(db)["jobs"][0]["last_error"].startswith("ValueError: model timed out")


def test_send_once_never_sends_a_key_twice(tmp_path):
    db = tmp_path / "storm.sqlite"
    outbox = []
    first = jr.send_once("RB-0001:evidence-request:1", outbox.append, "please retake", db=db)
    again = jr.send_once("RB-0001:evidence-request:1", outbox.append, "please retake", db=db)
    assert first.status == "sent" and again.status == "already_sent"
    assert outbox == ["please retake"]


def test_send_once_after_an_unclear_failure_needs_a_person(tmp_path):
    db = tmp_path / "storm.sqlite"
    outbox = []

    def times_out(text):
        raise TimeoutError("no answer from the mail server")

    with pytest.raises(TimeoutError):
        jr.send_once("RB-0002:tarp-request:1", times_out, "please tarp", db=db, claim="RB-0002")
    unclear = jr.send_once("RB-0002:tarp-request:1", outbox.append, "please tarp", db=db)
    assert unclear.status == "needs_check" and outbox == []
    assert jr.status(db)["sends_to_check"][0]["key"] == "RB-0002:tarp-request:1"
    assert jr.forget_send("RB-0002:tarp-request:1", db)  # a person checked: it did not go
    assert jr.send_once("RB-0002:tarp-request:1", outbox.append, "please tarp", db=db).sent_now
    assert outbox == ["please tarp"]


def test_example_graph_runs_from_the_command_line(tmp_path):
    db = tmp_path / "storm.sqlite"
    assert (
        _run_cli(
            tmp_path, db, "enqueue", "--claim", "RB-0012", "--reply-id", "RB-0012:after-1"
        ).returncode
        == 0
    )
    result = _run_cli(tmp_path, db, "run", "--graph", "example")
    assert json.loads(result.stdout)["done"] == [1], result.stderr
    status = json.loads(_run_cli(tmp_path, db, "status").stdout)
    assert status["counts"]["done"] == 1
