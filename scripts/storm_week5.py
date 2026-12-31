"""Add the six Week 5 storm files. It only adds.

    uv run python -m scripts.storm_week5 load    # your app's database
    uv run python -m scripts.storm_week5 graph   # the records that go with them, into Neo4j
    uv run python -m scripts.storm_week5 check   # are the files whole, what's loaded

Running anything twice adds nothing.

What keeps your work safe:
- the whole load runs on a copy of your database first. If a number is already taken, or one row you
  had would change, it stops there and your own database is never opened for writing;
- a copy goes to .local/backups/ before the first row is added;
- no UPDATE, DELETE, DROP or reset is run;
- claim and evidence numbers you make afterwards carry on from your own last one.

`graph` uses scripts/graph_load.py, so it loads the same tables and leaves the same five to you. Run
your own loader on fixtures/storm_week5/records/ as well.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

from app.config import FIXTURES_DIR, Settings
from app.db import connect, transaction
from app.services.common import record_audit
from scripts.claims_set import (
    CS_TABLES,
    Stop,
    add,
    back_up,
    digest_of,
    fingerprint,
    read_csv,
    read_jsonl,
    ready_database,
    tables,
)

WEEK5 = FIXTURES_DIR / "storm_week5"


def read_set(root: Path = WEEK5) -> dict[str, list[dict]]:
    storm = root / "storm"
    return {
        "homes": read_jsonl(root / "policies.jsonl"),
        "past": read_jsonl(root / "past_claims.jsonl"),
        "past_papers": read_jsonl(root / "past_documents.jsonl"),
        "work": read_csv(root / "work_records.csv"),
        "reports": read_jsonl(storm / "week5_6.jsonl"),
        "intake": read_jsonl(storm / "intake.jsonl"),
        "papers": read_jsonl(storm / "documents.jsonl"),
    }


def lower_ids(connection: sqlite3.Connection, table: str, count: int):
    """The app numbers a new claim or paper after the row with the highest id. Rows from this pack
    go in below your first one, so your own numbering carries on as if they weren't there."""
    first = connection.execute(f"SELECT MIN(id) AS n FROM {table}").fetchone()["n"]  # noqa: S608
    start = min(first if first is not None else 1, 1) - count
    return iter(range(start, start + count))


def add_table(connection: sqlite3.Connection, table: str, source: list[dict]) -> int:
    """Rows for one of the claims set's own tables."""
    key, columns = CS_TABLES[table]
    source = [{name: row[name] for name in columns} for row in source]
    return sum(add(connection, table, key, row, columns) for row in source)


def add_papers(connection: sqlite3.Connection, papers: list[tuple[dict, int, bool]]) -> int:
    ids, count = lower_ids(connection, "evidence", len(papers)), 0
    for paper, claim_id, past in papers:
        when = f"{paper.get('arrives_on', paper['dated'])}T15:30:00Z"
        row = {
            "id": next(ids),
            "evidence_number": paper["document_id"],
            "claim_id": claim_id,
            "title": paper["title"],
            "category": paper["kind"],
            "body": paper["body"],
            "source": "Claims archive" if past else "Storm paperwork",
            "status": "VERIFIED" if past else "RECEIVED",
            "added_by": "maya.chen",
            "created_at": when,
            "verified_by": "priya.nair" if past else None,
            "verified_at": when if past else None,
            "sha256": hashlib.sha256(paper["body"].encode()).hexdigest(),
        }
        count += add(connection, "evidence", "evidence_number", row, ("claim_id", "body"))
    return count


def add_past(connection: sqlite3.Connection, claims: list[dict]) -> int:
    ids = lower_ids(connection, "claims", len(claims))
    pay_ids = lower_ids(connection, "payment_instructions", len(claims))
    count = 0
    for claim in claims:
        number, claim_id, pay_id = claim["claim_number"], next(ids), next(pay_ids)
        digits, decided = number[-6:], f"{claim['decided_on']}T16:00:00Z"
        policy = connection.execute(
            "SELECT id FROM policies WHERE policy_number = ?", (claim["policy_number"],)
        ).fetchone()
        row = {
            "id": claim_id,
            "claim_number": number,
            "policy_id": policy["id"],
            "incident_date": claim["incident_date"],
            "loss_type": claim["cause"],
            "summary": claim["summary"],
            "location": claim["location"],
            "coverage_snapshot_json": json.dumps(claim["snapshot"], sort_keys=True),
            "status": claim["status"],
            "assigned_actor_id": "eli.brooks",
            "created_by": "maya.chen",
            "created_at": f"{claim['filed_on']}T15:00:00Z",
            "decision": claim["status"],
            "decision_reason": claim["decision_reason"],
            "decided_at": decided,
            "legacy_case_ref": f"AS400-{500000 + int(digits)}",
        }
        same = ("policy_id", "incident_date", "summary")
        if not add(connection, "claims", "claim_number", row, same):
            continue
        count += 1
        brought = "Brought over from the claims archive; steps in between were not kept."
        connection.executemany(
            "INSERT INTO claim_events(claim_id, event_type, from_status, to_status, note, "
            "actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (claim_id, "CLAIM_CREATED", None, "SUBMITTED", brought)
                + ("maya.chen", row["created_at"]),
                (claim_id, "HUMAN_DECISION", "READY_DECISION", claim["status"])
                + (claim["decision_reason"], "eli.brooks", decided),
            ],
        )
        payload = {
            "msgVersion": "payment-instruction/v1",
            "instructionId": f"JVM-PI-{digits}",
            "claimNo": number,
            "polNo": claim["policy_number"],
            "legacyCaseRef": row["legacy_case_ref"],
            "amtCents": claim["paid_cents"],
            "currency": "USD",
            "approvedAt": decided,
        }
        paid = {
            "id": pay_id,
            "instruction_id": payload["instructionId"],
            "message_version": payload["msgVersion"],
            "claim_id": claim_id,
            "payload_json": json.dumps(payload, sort_keys=True),
            "status": "DISPATCHED",  # paid long ago, so nothing picks it up again
            "created_at": decided,
            "dispatch_attempts": 1,
            "dispatched_at": f"{claim['decided_on']}T23:00:00Z",
        }
        add(connection, "payment_instructions", "instruction_id", paid, ("payload_json",))
    return count


def add_homes(connection: sqlite3.Connection, homes: list[dict]) -> int:
    names = ("policy_number", "holder_name", "property_address", "effective_date", "expiry_date")
    count = 0
    for home in homes:
        row = {name: home[name] for name in (*names, "status")}
        row["coverage_json"] = json.dumps(home["coverage"], sort_keys=True)
        row["mirror_updated_at"] = "2026-10-30T02:00:00Z"
        count += add(connection, "policies", "policy_number", row, names)
    return count


def send_reports(settings: Settings, reports: list[dict]) -> int:
    """The storm reports, through the app's own bridge. Any it already has are skipped."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    with connect(settings.database_path) as connection:
        have = {
            row["submission_id"]: row["policy_number"]
            for row in connection.execute(
                "SELECT s.submission_id, p.policy_number FROM fnol_submissions s "
                "JOIN claims c ON c.id = s.claim_id JOIN policies p ON p.id = c.policy_id"
            )
        }
    for report in reports:
        if have.get(report["submissionId"], report["polNo"]) != report["polNo"]:
            raise Stop(f"{report['submissionId']} is already used for another home.")
    waiting = [report for report in reports if report["submissionId"] not in have]
    if waiting:
        with TestClient(create_app(settings)) as client:
            for report in waiting:
                answer = client.post(
                    "/api/v1/fnol", json=report, headers={"X-Bridge-Key": settings.bridge_key}
                ).json()
                if not str(answer.get("claimNo", "")).startswith("JVM-CL-"):
                    raise Stop(f"The bridge refused {report['submissionId']}: {answer}")
    return len(waiting)


def list_papers(connection: sqlite3.Connection, papers: list[dict]) -> int:
    """The Week 4 add-on keeps a list of what's on each file. If you have it, these go on it too."""
    if "cs_storm_papers" not in tables(connection):
        return 0
    count = 0
    for paper in papers:
        names = ("document_id", "submission_id", "kind", "title", "written_by", "dated")
        row = {name: paper[name] for name in (*names, "arrives_on", "desk_may_read")}
        row["stored_in"] = "evidence"
        count += add(connection, "cs_storm_papers", "document_id", row, tuple(row))
    return count


def apply(settings: Settings, rows: dict[str, list[dict]]) -> dict[str, int]:
    with connect(settings.database_path) as connection:
        before = fingerprint(connection)
    added = {}
    with transaction(settings.database_path) as connection:
        added["homes"] = add_homes(connection, rows["homes"])
        added["older claims"] = add_past(connection, rows["past"])
        numbers = {
            row["claim_number"]: row["id"]
            for row in connection.execute("SELECT id, claim_number FROM claims")
        }
        added["older claims' papers"] = add_papers(
            connection, [(p, numbers[p["claim_number"]], True) for p in rows["past_papers"]]
        )
        added["repair records"] = add_table(connection, "cs_work_records", rows["work"])
        added["arrival dates"] = add_table(connection, "cs_storm_intake", rows["intake"])
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed, so this was undone.")
    added["storm reports"] = send_reports(settings, rows["reports"])
    with transaction(settings.database_path) as connection:
        ids = {
            row["submission_id"]: row["claim_id"]
            for row in connection.execute("SELECT submission_id, claim_id FROM fnol_submissions")
        }
        added["papers"] = add_papers(
            connection, [(p, ids[p["submission_id"]], False) for p in rows["papers"]]
        )
        added["papers listed"] = list_papers(connection, rows["papers"])
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed, so the papers weren't added.")
        if any(added.values()):
            record_audit(
                connection,
                actor_id="theo.martin",
                action="storm_week5.load",
                entity_type="storm_week5",
                entity_id="storm_week5",
                details=added,
            )
    return added


def on_a_copy(settings: Settings, rows: dict[str, list[dict]]) -> None:
    """Do it all on a throwaway copy. Anything that would go wrong goes wrong there."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / settings.database_path.name
        source, target = sqlite3.connect(settings.database_path), sqlite3.connect(copy)
        with target:
            source.backup(target)
        source.close()
        target.close()
        trial = dataclasses.replace(
            settings, database_path=copy, outbox_ledger_path=Path(folder) / "ledger.log"
        )
        apply(trial, rows)


def load(settings: Settings, root: Path = WEEK5) -> dict[str, int]:
    rows, path = read_set(root), ready_database(settings)
    with connect(path) as connection:
        if "cs_work_records" not in tables(connection):
            raise Stop("The first storm pack goes in first: python -m scripts.claims_set load")
    on_a_copy(settings, rows)
    backup = back_up(path)
    try:
        added = apply(settings, rows)
    except BaseException:
        print(
            "It stopped partway. Run it again and it carries on from there. "
            f"Your database from just before is here: {backup}"
        )
        raise
    if not any(added.values()):
        backup.unlink()
        print("Already loaded. Nothing was added.")
        return added
    print(f"Copy of your database, from just before: {backup}")
    for name, count in added.items():
        print(f"  {name:<22} {count} added")
    print("Rows you already had: unchanged.")
    return added


def graph(root: Path = WEEK5) -> int:
    from scripts import graph_load

    with graph_load.open_driver() as driver:
        total = graph_load.load(driver, root / "records")
    print(f"{total:,} new. Run your own loader on fixtures/storm_week5/records/ too, for:")
    print(f"  {', '.join(graph_load.YOURS)}")
    return total


def check(settings: Settings, root: Path = WEEK5) -> list[str]:
    """Problems with the files, as plain sentences. An empty list means they are whole."""
    problems = []
    for name, digest in json.loads((root / "manifest.json").read_text("utf-8"))["files"].items():
        if not (root / name).exists():
            problems.append(f"{name} is missing.")
        elif digest_of(root / name) != digest:
            problems.append(f"{name} has been changed.")
    if not problems:
        rows = read_set(root)
        mine = {report["submissionId"] for report in rows["reports"]}
        print(f"Files: {len(mine)} storm claims, {len(rows['papers'])} papers.")
        if settings.database_path.exists():
            with connect(settings.database_path) as connection:
                found = connection.execute("SELECT submission_id FROM fnol_submissions")
                here = {row["submission_id"] for row in found}
            print(f"Your database: {len(mine & here)} of {len(mine)} loaded.")
    for problem in problems:
        print(f"  Problem: {problem}")
    print("The files are whole." if not problems else f"{len(problems)} problems.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add the six Week 5 storm files. It only adds.")
    parser.add_argument("command", choices=["load", "graph", "check"])
    command, settings = parser.parse_args(argv).command, Settings.from_env()
    try:
        if command == "load":
            load(settings)
        elif command == "graph":
            graph()
        else:
            return 1 if check(settings) else 0
    except sqlite3.OperationalError as error:
        if "locked" not in str(error):
            raise
        raise Stop("Something else is using the database. Stop the app, then try again.") from error
    return 0


if __name__ == "__main__":
    sys.exit(main())
