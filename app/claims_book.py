"""The claims book: a desk of made-up home and auto claims, and the policies behind them.

`add_book` puts the rows in `fixtures/claims_book` into a Loss Desk database. It only adds, and it
puts its rows below the ones already there, so the next claim and the next record you make still
follow your own last number.

`policy_document` writes out the customer's policy as it stood on a given day, in the same layout
as `fixtures/policy_documents`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from app.config import FIXTURES_DIR

BOOK = FIXTURES_DIR / "claims_book"
MIRRORED_AT = "2026-10-24T02:10:00Z"


class BookClash(ValueError):
    """A number in the book is already used for something else. Nothing was added."""


@cache
def _rows(name: str) -> tuple[dict[str, Any], ...]:
    lines = (BOOK / name).read_text(encoding="utf-8").splitlines()
    return tuple(json.loads(line) for line in lines if line)


def policies() -> tuple[dict[str, Any], ...]:
    return _rows("policies.jsonl")


def claims() -> tuple[dict[str, Any], ...]:
    return _rows("claims.jsonl")


def papers() -> tuple[dict[str, Any], ...]:
    return _rows("papers.jsonl")


def add_book(connection: sqlite3.Connection) -> dict[str, int]:
    """Add every row that isn't there yet. The caller owns the transaction."""
    added = {
        "policies": _insert(
            connection, "policies", "policy_number", "holder_name", map(_policy_row, policies())
        )
    }
    policy_ids = _ids(connection, "policies", "policy_number")
    already = _ids(connection, "claims", "claim_number")
    added["claims"] = _insert(
        connection,
        "claims",
        "claim_number",
        "summary",
        (_claim_row(claim, policy_ids) for claim in claims()),
    )
    claim_ids = _ids(connection, "claims", "claim_number")
    added["evidence"] = _insert(
        connection,
        "evidence",
        "evidence_number",
        "body",
        (_paper_row(paper, claim_ids) for paper in papers()),
    )
    events, payments = [], []
    for claim in claims():
        if claim["claim_number"] in already:
            continue
        claim_id = claim_ids[claim["claim_number"]]
        events.extend({"claim_id": claim_id, **event} for event in claim["events"])
        if claim["paid_cents"]:
            payments.append(_payment_row(claim, claim_id))
    added["claim_events"] = _insert(connection, "claim_events", None, None, events)
    added["payment_instructions"] = _insert(
        connection, "payment_instructions", "instruction_id", "payload_json", payments
    )
    return added


def _ids(connection: sqlite3.Connection, table: str, column: str) -> dict[str, int]:
    return {
        row[column]: row["id"]
        for row in connection.execute(f"SELECT id, {column} FROM {table}")  # noqa: S608
    }


def _insert(connection: sqlite3.Connection, table: str, key: str | None, same: str | None, rows):
    """Give new rows ids below every row in the table, so `next_number` never sees them."""
    rows = list(rows)
    if key:
        used = {
            row[key]: row[same]
            for row in connection.execute(f"SELECT {key}, {same} FROM {table}")  # noqa: S608
        }
        for row in rows:
            if row[key] in used and used[row[key]] != row[same]:
                raise BookClash(f"{table} already has {row[key]}, and it isn't the book's.")
        rows = [row for row in rows if row[key] not in used]
    if not rows:
        return 0
    lowest = connection.execute(f"SELECT MIN(id) AS n FROM {table}").fetchone()["n"]  # noqa: S608
    first = min(1, 1 if lowest is None else lowest) - len(rows)
    names = ("id", *rows[0])
    connection.executemany(
        f"INSERT INTO {table} ({', '.join(names)}) "  # noqa: S608
        f"VALUES ({', '.join('?' for _ in names)})",
        [(first + place, *row.values()) for place, row in enumerate(rows)],
    )
    return len(rows)


def _policy_row(policy: dict[str, Any]) -> dict[str, Any]:
    """What the overnight mirror carries. The rest is only in the policy document."""
    term = policy["terms"][-1]
    coverage = (
        {
            "schema_version": 2,
            "dwelling": term["dwelling"],
            "other_structures": term["other_structures"],
            "deductible": policy["deductible"],
        }
        if policy["kind"] == "home"
        else {
            "schema_version": 2,
            "personal_auto_liability": policy["liability"],
            "collision_deductible": policy["collision_deductible"],
        }
    )
    return {
        "policy_number": policy["policy_number"],
        "holder_name": policy["holder_name"],
        "property_address": policy["property_address"],
        "effective_date": term["effective"],
        "expiry_date": term["expiry"],
        "status": policy["status"],
        "coverage_json": json.dumps(coverage, sort_keys=True),
        "mirror_updated_at": MIRRORED_AT,
    }


def _claim_row(claim: dict[str, Any], policy_ids: dict[str, int]) -> dict[str, Any]:
    decided = claim["status"] if claim["decided_at"] else None
    return {
        "claim_number": claim["claim_number"],
        "policy_id": policy_ids[claim["policy_number"]],
        "incident_date": claim["incident_date"],
        "loss_type": claim["loss_type"],
        "summary": claim["summary"],
        "location": claim["location"],
        "coverage_snapshot_json": json.dumps(claim["snapshot"], sort_keys=True),
        "status": claim["status"],
        "assigned_actor_id": "eli.brooks",
        "created_by": "maya.chen",
        "created_at": claim["created_at"],
        "legacy_case_ref": claim["legacy_case_ref"],
        "decision": decided,
        "decision_reason": claim["decision_reason"],
        "decided_at": claim["decided_at"],
    }


def _paper_row(paper: dict[str, Any], claim_ids: dict[str, int]) -> dict[str, Any]:
    reviewed = paper["status"] != "RECEIVED"
    return {
        "evidence_number": paper["evidence_number"],
        "claim_id": claim_ids[paper["claim_number"]],
        "title": paper["title"],
        "category": paper["category"],
        "body": paper["body"],
        "source": paper["source"],
        "status": paper["status"],
        "added_by": "maya.chen",
        "created_at": paper["created_at"],
        "verified_by": "priya.nair" if reviewed else None,
        "verified_at": paper["reviewed_at"],
        "sha256": hashlib.sha256(paper["body"].encode()).hexdigest(),
    }


def _payment_row(claim: dict[str, Any], claim_id: int) -> dict[str, Any]:
    instruction = f"JVM-PI-{claim['claim_number'][-6:]}"
    payload = {
        "msgVersion": "payment-instruction/v1",
        "instructionId": instruction,
        "claimNo": claim["claim_number"],
        "polNo": claim["policy_number"],
        "legacyCaseRef": claim["legacy_case_ref"],
        "amtCents": claim["paid_cents"],
        "currency": "USD",
        "approvedAt": claim["decided_at"],
    }
    return {
        "instruction_id": instruction,
        "message_version": "payment-instruction/v1",
        "claim_id": claim_id,
        "payload_json": json.dumps(payload, sort_keys=True),
        "status": "DISPATCHED",  # paid long ago, so the dispatcher never picks it up
        "created_at": claim["decided_at"],
        "dispatch_attempts": 1,
        "dispatched_at": claim["dispatched_at"],
    }


@cache
def _forms() -> tuple[Environment, dict[str, Any]]:
    env = Environment(
        loader=FileSystemLoader(BOOK / "forms"),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        autoescape=False,  # noqa: S701 - Markdown files, never a page
    )
    env.filters["money"] = lambda amount: f"${amount:,}"
    env.filters["us"] = lambda day: date.fromisoformat(day).strftime("%m/%d/%Y")
    return env, json.loads((BOOK / "forms" / "wording.json").read_text(encoding="utf-8"))


def render(policy: dict[str, Any], term: dict[str, Any]) -> str:
    env, wording = _forms()
    return env.get_template(f"{policy['kind']}.md.j2").render(
        policy=policy,
        term=term,
        wording=wording,
        state=wording["states"][policy["state"]],
        form=wording["home_forms"].get(term["form"]),
    )


def policy_document(policy_number: str, on: str) -> str | None:
    """The policy in force on a day (YYYY-MM-DD), or None when the book holds no such document."""
    for policy in policies():
        if policy["policy_number"] == policy_number:
            for term in policy["terms"]:
                if term["effective"] <= on <= term["expiry"]:
                    return render(policy, term)
    return None


def write_documents(folder: Path) -> int:
    """Write every policy document the book holds, one Markdown file for each policy term."""
    folder.mkdir(parents=True, exist_ok=True)
    count = 0
    for policy in policies():
        for term in policy["terms"]:
            path = folder / f"{term['document_id']}.md"
            path.write_text(render(policy, term), encoding="utf-8", newline="\n")
            count += 1
    return count
