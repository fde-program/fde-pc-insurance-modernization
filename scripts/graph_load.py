"""Load the supporting records into your own Neo4j. The part about what was fitted is yours.

    uv add neo4j                                  # once
    uv run python -m scripts.records_bulk         # once, makes .local/records/
    uv run python -m scripts.graph_load check     # is Neo4j up, and what is in it
    uv run python -m scripts.graph_load load      # load, or load again: a second run adds nothing

It leaves these tables to you, because how they join is the thing to work out: work, batches,
batch_made_from, notices, notice_names. Give your nodes the label and `id` shown in YOURS below and
run `load` again. It then adds the page and document links that were waiting for them.

It never deletes anything. Neo4j runs beside the app, which works the same without it.
Address and password come from NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD when they are set.
"""

from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

from app.config import PROJECT_ROOT
from scripts.records_bulk import SOURCE, TARGET

YOURS = {
    "work": "Work, with work_id as id",
    "batches": "Batch, with batch_id as id",
    "batch_made_from": "how one batch comes from another",
    "notices": "Notice, with notice_id as id",
    "notice_names": "which batches a notice names",
}
# table, label, id column, other columns to keep
NODES = [
    ("homes", "Home", "home", ()),
    ("places", "Place", "place", ("kind",)),
    ("parts", "Part", "part", ()),
    ("causes", "Cause", "cause", ()),
    ("products", "Product", "product", ("kind", "maker")),
    ("clauses", "Clause", "clause", ("title", "page", "edition", "is_endorsement")),
    (
        "policy_versions",
        "PolicyVersion",
        "document_id",
        ("edition", "effective", "expiry", "issued"),
    ),
    ("claims", "Claim", "claim", ("loss_on", "status", "paid_cents")),
    ("storm_claims", "Claim", "submission_id", ("loss_on",)),
    ("decisions", "Decision", "decision", ("decided_on", "outcome")),
    ("corrections", "Decision", "decision", ("corrected_on", "why")),
    ("documents", "Document", "document_id", ("kind", "title")),
    ("pages", "Page", "page_id", ("page", "heading")),
]
# table, from (label, column), link, to (label, column), only rows where (column, value)
LINKS = [
    ("homes", ("Home", "home"), "ON", ("Place", "place"), None),
    ("places", ("Place", "place"), "WITHIN", ("Place", "within"), None),
    ("parts", ("Part", "part"), "PART_OF", ("Part", "part_of"), None),
    ("causes", ("Cause", "cause"), "KIND_OF", ("Cause", "kind_of"), None),
    ("products", ("Product", "product"), "FITS", ("Part", "fits_part"), None),
    ("clause_refers", ("Clause", "clause"), "REFERS_TO", ("Clause", "refers_to"), None),
    ("clause_bears_on", ("Clause", "clause"), "BEARS_ON", ("Part", "ref"), ("kind", "part")),
    ("clause_bears_on", ("Clause", "clause"), "BEARS_ON", ("Cause", "ref"), ("kind", "cause")),
    ("policy_versions", ("PolicyVersion", "document_id"), "COVERS", ("Home", "home"), None),
    (
        "policy_versions",
        ("PolicyVersion", "document_id"),
        "REPLACES",
        ("PolicyVersion", "replaces"),
        None,
    ),
    (
        "version_endorsements",
        ("PolicyVersion", "document_id"),
        "ADDS",
        ("Clause", "clause"),
        None,
    ),
    ("claims", ("Claim", "claim"), "AT", ("Home", "home"), None),
    ("claims", ("Claim", "claim"), "DAMAGED", ("Part", "part"), None),
    ("claims", ("Claim", "claim"), "CAUSED_BY", ("Cause", "cause"), None),
    ("storm_claims", ("Claim", "submission_id"), "AT", ("Home", "home"), None),
    ("storm_claims", ("Claim", "submission_id"), "CAUSED_BY", ("Cause", "cause"), None),
    ("storm_parts", ("Claim", "submission_id"), "DAMAGED", ("Part", "part"), None),
    ("storm_cites", ("Claim", "submission_id"), "CITES", ("Decision", "decision"), None),
    ("decisions", ("Decision", "decision"), "DECIDES", ("Claim", "claim"), None),
    ("decisions", ("Decision", "decision"), "RESTS_ON", ("Clause", "clause"), None),
    ("decisions", ("Decision", "decision"), "READ_AT", ("Page", "relied_on_page"), None),
    ("decision_follows", ("Decision", "decision"), "FOLLOWS", ("Decision", "follows"), None),
    ("pages", ("Document", "document_id"), "HAS_PAGE", ("Page", "page_id"), None),
    ("documents", ("Document", "document_id"), "ABOUT", ("Claim", "ref"), ("about", "claim")),
    ("documents", ("Document", "document_id"), "ABOUT", ("Claim", "ref"), ("about", "storm claim")),
    ("documents", ("Document", "document_id"), "ABOUT", ("Product", "ref"), ("about", "product")),
    ("documents", ("Document", "document_id"), "ABOUT", ("Notice", "ref"), ("about", "notice")),
    ("page_mentions", ("Page", "page_id"), "MENTIONS", ("Part", "ref"), ("kind", "part")),
    ("page_mentions", ("Page", "page_id"), "MENTIONS", ("Cause", "ref"), ("kind", "cause")),
    ("page_mentions", ("Page", "page_id"), "MENTIONS", ("Clause", "ref"), ("kind", "clause")),
    ("page_mentions", ("Page", "page_id"), "MENTIONS", ("Batch", "ref"), ("kind", "batch")),
]
NUMBERS = {"page", "paid_cents", "is_endorsement"}
STEP = 5000


def open_driver():
    try:
        from neo4j import GraphDatabase
    except ImportError:
        raise SystemExit("The Neo4j driver isn't installed. Run: uv add neo4j") from None
    address = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    driver = GraphDatabase.driver(
        address, auth=(user, os.getenv("NEO4J_PASSWORD", "juniper-on-this-laptop"))
    )
    try:
        driver.verify_connectivity()
    except Exception as error:
        raise SystemExit(
            f"Couldn't reach Neo4j at {address}: {type(error).__name__}.\n"
            "Start it with: docker compose -f graph/compose.yaml up -d --wait\n"
            "No Docker? See graph/README.md. The app itself doesn't need Neo4j."
        ) from None
    return driver


def rows(folder: Path, table: str) -> list[dict]:
    with (folder / f"{table}.csv").open(encoding="utf-8", newline="") as handle:
        return [
            {key: int(value) if key in NUMBERS else value for key, value in row.items()}
            for row in csv.DictReader(handle)
        ]


def send(driver, query: str, values: list[dict]) -> int:
    """Run one query over the rows in steps. Returns how many nodes and links were new."""
    new = 0
    for start in range(0, len(values), STEP):
        counters = driver.execute_query(query, rows=values[start : start + STEP]).summary.counters
        new += counters.nodes_created + counters.relationships_created
    return new


def load(driver, folder: Path) -> int:
    labels = {label for _, label, *_ in NODES} | {"Work", "Batch", "Notice"}
    for label in sorted(labels):
        driver.execute_query(
            f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.id IS UNIQUE"
        )
    total = 0
    for table, label, key, keep in NODES:
        values = [
            {"id": row[key], "keep": {name: row[name] for name in keep}}
            for row in rows(folder, table)
        ]
        extra = ", n.status = 'OPEN'" if table == "storm_claims" else ""
        new = send(
            driver,
            f"UNWIND $rows AS row MERGE (n:{label} {{id: row.id}}) SET n += row.keep{extra}",
            values,
        )
        total += new
        print(f"  {table:<22} {label:<14} {new:>7,} new")
    for table, (start, first), link, (end, second), only in LINKS:
        values = [
            {"a": row[first], "b": row[second]}
            for row in rows(folder, table)
            if row[second] and (only is None or row[only[0]] == only[1])
        ]
        new = send(
            driver,
            f"UNWIND $rows AS row MATCH (a:{start} {{id: row.a}}), (b:{end} {{id: row.b}}) "
            f"MERGE (a)-[:{link}]->(b)",
            values,
        )
        total += new
        waiting = " (some are waiting for your nodes)" if end in ("Batch", "Notice") else ""
        print(f"  {start}-{link}->{end}: {new:,} new{waiting}")
    return total


def check(driver) -> None:
    kernel = driver.execute_query(
        "CALL dbms.components() YIELD name, versions, edition "
        "RETURN versions[0] AS version, edition LIMIT 1"
    ).records[0]
    print(f"Neo4j {kernel['version']} {kernel['edition']} is up.")
    found = driver.execute_query(
        "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n ORDER BY label"
    ).records
    for row in found:
        print(f"  {row['label']:<16} {row['n']:>9,}")
    links = driver.execute_query("MATCH ()-[r]->() RETURN count(r) AS n").records[0]["n"]
    print(f"  {'links':<16} {links:>9,}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the supporting records into Neo4j.")
    parser.add_argument("command", choices=["check", "load"])
    args = parser.parse_args(argv)
    with open_driver() as driver:
        if args.command == "load":
            folder = TARGET if (TARGET / "homes.csv").exists() else SOURCE
            print(f"Loading {folder.relative_to(PROJECT_ROOT).as_posix()}/")
            total = load(driver, folder)
            print(f"{total:,} new. Yours to model: {', '.join(YOURS)}.")
        else:
            check(driver)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
