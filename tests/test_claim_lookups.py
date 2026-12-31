"""These pass with no Neo4j running. Add your hand-checked cases below them."""

from __future__ import annotations

import pytest

from app import claim_graph, claim_lookups

SOME_QUERY = "MATCH (n {id: $start}) RETURN n.id AS id"
LOOK_UPS = list(claim_lookups.STARTS_AT)


def answers(*replies):
    """Stand in for the graph: each question gets the next reply, or raises it."""
    waiting = list(replies)

    def ask(text, **values):
        reply = waiting.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return ask


@pytest.mark.parametrize("name", LOOK_UPS)
def test_it_says_so_until_the_query_is_written(monkeypatch, name):
    monkeypatch.setitem(claim_lookups.QUERIES, name, "")
    assert claim_lookups.look_up(name, "ANY")["status"] == "not checked"


@pytest.mark.parametrize("name", LOOK_UPS)
@pytest.mark.parametrize("problem", [ConnectionError("off"), TimeoutError("slow"), ImportError()])
def test_a_graph_that_cannot_answer_never_looks_like_nothing_found(monkeypatch, problem, name):
    monkeypatch.setitem(claim_lookups.QUERIES, name, SOME_QUERY)
    monkeypatch.setattr(claim_graph, "ask", answers(problem))
    found = claim_lookups.look_up(name, "ANY")
    assert found["status"] == "not checked"
    assert "trails" not in found


@pytest.mark.parametrize("name", LOOK_UPS)
def test_an_unknown_record_is_not_an_empty_answer(monkeypatch, name):
    monkeypatch.setitem(claim_lookups.QUERIES, name, SOME_QUERY)
    monkeypatch.setattr(claim_graph, "ask", answers([]))
    assert claim_lookups.look_up(name, "NO-SUCH-RECORD")["status"] == "not on record"


@pytest.mark.parametrize("name", LOOK_UPS)
def test_nothing_found_is_checked_with_an_empty_list(monkeypatch, name):
    monkeypatch.setitem(claim_lookups.QUERIES, name, SOME_QUERY)
    monkeypatch.setattr(claim_graph, "ask", answers([{"id": "ANY"}], []))
    assert claim_lookups.look_up(name, "ANY") == {"status": "checked", "trails": []}
