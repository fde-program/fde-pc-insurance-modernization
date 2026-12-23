"""The start of a read-only graph lookup for the case agent. The query and the trail are yours.

Ready here: the connection, a time limit, one check that the claim is on record, and a status for
every kind of answer. With Neo4j switched off, or its driver not installed, the app still runs and
this says it couldn't check.

Yours: QUERY, the shape of each trail, and a plain reason for each branch that ends.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

SECONDS = 2.0
ON_RECORD = "MATCH (c:Claim {id: $claim}) RETURN c.id AS id"

# Yours: one fixed query. Give it a direction, link types and an upper limit on steps.
QUERY = ""


@lru_cache(maxsize=1)
def driver() -> Any:
    """One connection for the whole app. Importing here keeps Neo4j optional."""
    from neo4j import GraphDatabase

    return GraphDatabase.driver(
        os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"),
        auth=(
            os.getenv("NEO4J_USER", "neo4j"),
            os.getenv("NEO4J_PASSWORD", "juniper-on-this-laptop"),
        ),
        connection_timeout=SECONDS,
        max_transaction_retry_time=SECONDS,
    )


def ask(text: str, **values: Any) -> list[dict[str, Any]]:
    """Run one query that can only read. Values go in as parameters, never into the text."""
    from neo4j import Query

    result = driver().execute_query(Query(text, timeout=SECONDS), values, routing_="r")
    return [dict(record) for record in result.records]


def look_up(claim: str) -> dict[str, Any]:
    """What this claim connects to. An empty list only ever means we looked and found nothing."""
    if not QUERY:
        return {"status": "not checked", "why": "The graph query isn't written yet."}
    try:
        if not ask(ON_RECORD, claim=claim):
            return {"status": "not on record", "why": f"There is no claim {claim} in the graph."}
        return {"status": "checked", "trails": ask(QUERY, claim=claim)}
    except ImportError:
        return {"status": "not checked", "why": "The Neo4j driver isn't installed."}
    except Exception as error:  # switched off, wrong password, too slow: none of them is "nothing"
        return {"status": "not checked", "why": f"The graph didn't answer: {type(error).__name__}."}
