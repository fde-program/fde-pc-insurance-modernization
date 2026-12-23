"""These pass with no Neo4j running. Add your hand-checked cases below them."""

from __future__ import annotations

import pytest

from app import claim_graph

SOME_QUERY = "MATCH (c:Claim {id: $claim}) RETURN c.id AS id"


def answers(*replies):
    """Stand in for the graph: each question gets the next reply, or raises it."""
    waiting = list(replies)

    def ask(text, **values):
        reply = waiting.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return ask


def test_it_says_so_until_the_query_is_written(monkeypatch):
    monkeypatch.setattr(claim_graph, "QUERY", "")
    assert claim_graph.look_up("ANY")["status"] == "not checked"


@pytest.mark.parametrize("problem", [ConnectionError("off"), TimeoutError("slow"), ImportError()])
def test_a_graph_that_cannot_answer_never_looks_like_nothing_found(monkeypatch, problem):
    monkeypatch.setattr(claim_graph, "QUERY", SOME_QUERY)
    monkeypatch.setattr(claim_graph, "ask", answers(problem))
    found = claim_graph.look_up("ANY")
    assert found["status"] == "not checked"
    assert "trails" not in found


def test_an_unknown_claim_is_not_an_empty_answer(monkeypatch):
    monkeypatch.setattr(claim_graph, "QUERY", SOME_QUERY)
    monkeypatch.setattr(claim_graph, "ask", answers([]))
    assert claim_graph.look_up("NO-SUCH-CLAIM")["status"] == "not on record"


def test_nothing_found_is_checked_with_an_empty_list(monkeypatch):
    monkeypatch.setattr(claim_graph, "QUERY", SOME_QUERY)
    monkeypatch.setattr(claim_graph, "ask", answers([{"id": "ANY"}], []))
    assert claim_graph.look_up("ANY") == {"status": "checked", "trails": []}
