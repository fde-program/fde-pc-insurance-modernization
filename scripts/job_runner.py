"""A starting point for running claim reviews in the background. Change the two steps to yours.

    uv add langgraph langgraph-checkpoint-sqlite      # once

- One row per piece of new evidence: UNIQUE(claim, key). Sending the same evidence twice adds
  nothing. For a photo the key is its masked copy's fingerprint; for a reply, the message id.
- Each job runs through a LangGraph graph with its own saved state. After a crash or a restart, the
  job carries on after the last step that finished.
- A step that crashed partway runs again. So anything a step sends outside, such as a message to a
  customer, needs its own "only once" key.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph


class Review(TypedDict):
    claim: str
    key: str


Step = Callable[[Review], dict]


def build(connection: sqlite3.Connection, evidence: Step, fraud: Step):
    graph = StateGraph(Review)
    graph.add_node("evidence", evidence)
    graph.add_node("fraud", fraud)
    graph.add_edge(START, "evidence")
    graph.add_edge("evidence", "fraud")
    graph.add_edge("fraud", END)
    return graph.compile(checkpointer=SqliteSaver(connection))


def setup(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS review_jobs (id INTEGER PRIMARY KEY, claim TEXT NOT NULL, "
        "key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', UNIQUE (claim, key))"
    )
    connection.commit()


def enqueue(connection: sqlite3.Connection, claim: str, key: str) -> bool:
    """True when this is new evidence, False when a job for it exists already."""
    cursor = connection.execute(
        "INSERT OR IGNORE INTO review_jobs (claim, key) VALUES (?, ?)", (claim, key)
    )
    connection.commit()
    return cursor.rowcount == 1


def run_pending(connection: sqlite3.Connection, app) -> int:
    rows = connection.execute(
        "SELECT id, claim, key FROM review_jobs WHERE status <> 'done' ORDER BY id"
    ).fetchall()
    for job, claim, key in rows:
        connection.execute("UPDATE review_jobs SET status = 'running' WHERE id = ?", (job,))
        connection.commit()
        config = {"configurable": {"thread_id": f"job-{job}"}}
        halfway = app.get_state(config).next
        app.invoke(None if halfway else {"claim": claim, "key": key}, config)
        connection.execute("UPDATE review_jobs SET status = 'done' WHERE id = ?", (job,))
        connection.commit()
    return len(rows)
