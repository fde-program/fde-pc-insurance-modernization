"""The four read-only look-ups the case agent picks from. The queries are yours.

`app/claim_graph.py` keeps the connection, the time limit and the read-only rule, and this file uses
them. Its one empty QUERY is the smallest version of the same idea. Leave it empty and write yours
here.

Ready here: one check that the record a look-up starts from exists, and a status for every kind of
answer. With Neo4j switched off, or its driver not installed, the app still runs and this says it
couldn't check.

Yours: each query, the shape of each trail, and a plain reason for each branch that ends. Give the
agent each look-up as its own tool, so it can pick the next one from what the last one found.
"""

from __future__ import annotations

from typing import Any

from app import claim_graph

# Yours: one fixed query for each look-up. Give each a direction, link types and an upper limit on
# steps. Every query starts from $start, the id of the kind of record named here. Rename a kind if
# your model calls it something else.
STARTS_AT = {
    "this_home": "Claim",
    "this_batch": "Batch",
    "paid_losses": "Batch",
    "older_decision": "Decision",
}
QUERIES = {name: "" for name in STARTS_AT}


def look_up(name: str, start: str, **more: Any) -> dict[str, Any]:
    """Run one look-up from one record. An empty list only means we looked and found nothing.

    Anything else the query needs goes in by name: look_up("paid_losses", batch, claim=claim).
    """
    if not QUERIES[name]:
        return {"status": "not checked", "why": f"The {name} query isn't written yet."}
    kind = STARTS_AT[name]
    on_record = f"MATCH (n:{kind} {{id: $start}}) RETURN n.id AS id"
    try:
        if not claim_graph.ask(on_record, start=start):
            why = f"There is no {kind.lower()} {start} in the graph."
            return {"status": "not on record", "why": why}
        return {
            "status": "checked",
            "trails": claim_graph.ask(QUERIES[name], start=start, **more),
        }
    except ImportError:
        return {"status": "not checked", "why": "The Neo4j driver isn't installed."}
    except Exception as error:  # switched off, wrong password, too slow: none of them is "nothing"
        return {"status": "not checked", "why": f"The graph didn't answer: {type(error).__name__}."}
