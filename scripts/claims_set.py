"""Add Juniper Vale's fuller claims set to your copy of the Loss Desk. It only adds.

    uv run python -m scripts.claims_set load              # homes, past claims, work records
    uv run python -m scripts.claims_set storm             # 12 storm reports, through the v1 bridge
    uv run python -m scripts.claims_set storm --practice  # those 12 and 28 more
    uv run python -m scripts.claims_set storm --all       # all 100
    uv run python -m scripts.claims_set check             # are the files whole, and what is loaded

Add `--papers` to `storm` to file each claim's papers as evidence too. Running anything twice adds
nothing.

What keeps your work safe:
- a copy of your database goes to .local/backups/ before the first row is added;
- every insert is new. No UPDATE, DELETE, DROP or reset is run on your rows;
- before it commits, `load` compares every row you already had with a fingerprint taken at the
  start, and undoes itself if one changed;
- if a claim, home or evidence number is already used for something else, it stops and adds
  nothing.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.config import FIXTURES_DIR, Settings
from app.db import connect, transaction
from app.seed import SEED_VERSION, seed_database
from app.services.common import record_audit

DEFAULT_SET = FIXTURES_DIR / "claims_set"
CS_TABLES = {
    "cs_work_records": (
        "work_id",
        ("work_id", "policy_number", "done_on", "kind", "contractor", "batch_id", "follows"),
    ),
    "cs_product_batches": ("batch_id", ("batch_id", "product", "maker", "made_on", "made_from")),
    "cs_maker_notices": ("notice_id", ("notice_id", "maker", "issued_on", "status", "subject")),
    "cs_notice_batches": ("notice_id, batch_id", ("notice_id", "batch_id")),
    "cs_storm_intake": ("submission_id", ("submission_id", "received_on", "channel")),
}
CSV_FILES = {
    "cs_work_records": "work_records.csv",
    "cs_product_batches": "product_batches.csv",
    "cs_maker_notices": "maker_notices.csv",
    "cs_notice_batches": "notice_batches.csv",
}
STORM_FILES = {
    "first": ("first_12.jsonl",),
    "practice": ("first_12.jsonl", "practice_28.jsonl"),
    "all": ("first_12.jsonl", "practice_28.jsonl", "rest_60.jsonl"),
}


class Stop(SystemExit):
    """Nothing was written, and this is why."""

    def __init__(self, why: str) -> None:
        super().__init__(f"Stopped. Nothing was added.\n{why}")


def read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def digest_of(path: Path) -> str:
    """Git on Windows can turn line endings into CRLF. That isn't a change to the file."""
    data = path.read_bytes()
    if path.suffix not in (".png", ".jpg"):
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def ready_database(settings: Settings) -> Path:
    """Use the learner's database as it is; make the seeded one only when there is none."""
    path = settings.database_path
    if not path.exists():
        seed_database(path)
        return path
    with connect(path) as connection:
        try:
            row = connection.execute(
                "SELECT value FROM app_meta WHERE key = 'seed_version'"
            ).fetchone()
        except sqlite3.OperationalError as error:
            if "locked" in str(error):
                raise
            row = None
    if row is None or row["value"] != SEED_VERSION:
        raise Stop(
            f"{path} was seeded with a different version from app/seed.py. Starting the app would "
            "clear its rows, so sort that out first and keep a copy of the file."
        )
    return path


def tables(connection: sqlite3.Connection) -> list[str]:
    return [
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]


def fingerprint(connection: sqlite3.Connection, only: dict[str, dict] | None = None) -> dict:
    """One hash per row of every table. With `only`, just the rows that were there before."""
    result: dict[str, dict] = {}
    for table in tables(connection) if only is None else only:
        rows = connection.execute(f'SELECT rowid AS _row, * FROM "{table}"')  # noqa: S608
        result[table] = {
            row["_row"]: hashlib.sha256(repr(tuple(row)).encode()).hexdigest()
            for row in rows
            if only is None or row["_row"] in only[table]
        }
    return result


def back_up(path: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = path.parent / "backups" / f"{path.stem}-before-claims-set-{stamp}.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    source, copy = sqlite3.connect(path), sqlite3.connect(target)
    with copy:
        source.backup(copy)
    source.close()
    copy.close()
    return target


def add(connection: sqlite3.Connection, table: str, key: str, row: dict, compare: tuple) -> int:
    """Insert one row, or accept that the same row is there. Anything else stops the load."""
    existing = connection.execute(
        f'SELECT * FROM "{table}" WHERE {key} = ?',  # noqa: S608
        (row[key],),
    ).fetchone()
    if existing is not None:
        if any(existing[name] != row[name] for name in compare):
            raise Stop(f"{table} already has {row[key]}, and it isn't the one in this set.")
        return 0
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    connection.execute(
        f'INSERT INTO "{table}" ({names}) VALUES ({marks})',  # noqa: S608
        tuple(row.values()),
    )
    return 1


def room_for_numbers(connection: sqlite3.Connection, claims: list, papers: list) -> None:
    """New claims and evidence take the next number after the last row, so ours must sit above."""
    mine = {claim["claim_number"] for claim in claims}
    first = min(int(n[-6:]) for n in mine if n[-6:] >= "260000")
    for table, column, ours, floor in (
        ("claims", "claim_number", mine, first),
        (
            "evidence",
            "evidence_number",
            {paper["document_id"] for paper in papers},
            min(int(paper["document_id"][-6:]) for paper in papers),
        ),
    ):
        used = [
            int(row[column].split("-")[-1])
            for row in connection.execute(f"SELECT {column} FROM {table}")  # noqa: S608
            if row[column] not in ours
        ]
        already = connection.execute(
            f"SELECT 1 FROM {table} WHERE {column} = ?",  # noqa: S608
            (max(ours),),
        ).fetchone()
        if already is None and max(used, default=0) >= floor:
            raise Stop(f"Your own {table} numbers reach {max(used)}, inside this set's range.")


def load(settings: Settings, folder: Path) -> dict[str, int]:
    homes = read_jsonl(folder / "policies.jsonl")
    claims = read_jsonl(folder / "past_claims.jsonl")
    papers = read_jsonl(folder / "past_documents.jsonl")
    # New numbers follow the last row added, so the highest claim number has to go in last.
    claims.sort(key=lambda claim: claim["claim_number"])
    path = ready_database(settings)
    backup = back_up(path)
    added: dict[str, int] = {}
    with transaction(path) as connection:
        before = fingerprint(connection)
        room_for_numbers(connection, claims, papers)
        for table, (key, columns) in CS_TABLES.items():
            body = ", ".join(f"{name} TEXT NOT NULL" for name in columns)
            connection.execute(f"CREATE TABLE IF NOT EXISTS {table} ({body}, PRIMARY KEY ({key}))")
            found = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
            if not set(columns) <= found:
                raise Stop(f"A table called {table} is already here with other columns.")
            rows = (
                read_csv(folder / CSV_FILES[table])
                if table in CSV_FILES
                else read_jsonl(folder / "storm" / "intake.jsonl")
            )
            marks = ", ".join("?" for _ in columns)
            count = connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]  # noqa: S608
            connection.executemany(
                f"INSERT OR IGNORE INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
                [tuple(row[name] for name in columns) for row in rows],
            )
            total = connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]  # noqa: S608
            added[table] = total - count
        added["policies"] = sum(_add_home(connection, home) for home in homes)
        added["claims"] = sum(_add_claim(connection, claim) for claim in claims)
        added["evidence"] = sum(_add_paper(connection, paper, "past") for paper in papers)
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed, so the load was undone.")
        if any(added.values()):
            record_audit(
                connection,
                actor_id="theo.martin",
                action="claims_set.load",
                entity_type="claims_set",
                entity_id=folder.name,
                details=added,
            )
    if not any(added.values()):
        backup.unlink()
        print("Already loaded. Nothing was added.")
        return added
    print(f"Copy of your database, from just before: {backup}")
    for table, count in added.items():
        print(f"  {table:<20} {count} added")
    print("Rows you already had: unchanged.")
    return added


def _add_home(connection: sqlite3.Connection, home: dict) -> int:
    """A home already in the mirror stays exactly as the mirror has it."""
    if connection.execute(
        "SELECT 1 FROM policies WHERE policy_number = ?", (home["policy_number"],)
    ).fetchone():
        return 0
    names = ("policy_number", "holder_name", "property_address", "effective_date", "expiry_date")
    row = {name: home[name] for name in (*names, "status")}
    row["coverage_json"] = json.dumps(home["coverage"], sort_keys=True)
    row["mirror_updated_at"] = "2026-10-30T02:00:00Z"
    return add(connection, "policies", "policy_number", row, ())


def _add_claim(connection: sqlite3.Connection, claim: dict) -> int:
    policy = connection.execute(
        "SELECT id FROM policies WHERE policy_number = ?", (claim["policy_number"],)
    ).fetchone()
    number = claim["claim_number"]
    row = {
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
        "decided_at": f"{claim['decided_on']}T16:00:00Z",
        "legacy_case_ref": f"AS400-{500000 + int(number[-6:])}",
    }
    if not add(connection, "claims", "claim_number", row, ("incident_date", "summary")):
        return 0
    claim_id = connection.execute(
        "SELECT id FROM claims WHERE claim_number = ?", (number,)
    ).fetchone()["id"]
    connection.executemany(
        "INSERT INTO claim_events(claim_id, event_type, from_status, to_status, note, actor_id, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (
                claim_id,
                "CLAIM_CREATED",
                None,
                "SUBMITTED",
                "Brought over from the claims archive; steps in between were not kept.",
                "maya.chen",
                row["created_at"],
            ),
            (
                claim_id,
                "HUMAN_DECISION",
                "READY_DECISION",
                claim["status"],
                claim["decision_reason"],
                "eli.brooks",
                row["decided_at"],
            ),
        ],
    )
    if claim["paid_cents"]:
        instruction = f"JVM-PI-{int(number[-6:]):06d}"
        payload = {
            "msgVersion": "payment-instruction/v1",
            "instructionId": instruction,
            "claimNo": number,
            "polNo": claim["policy_number"],
            "legacyCaseRef": row["legacy_case_ref"],
            "amtCents": claim["paid_cents"],
            "currency": "USD",
            "approvedAt": row["decided_at"],
        }
        paid = {
            "instruction_id": instruction,
            "message_version": "payment-instruction/v1",
            "claim_id": claim_id,
            "payload_json": json.dumps(payload, sort_keys=True),
            "status": "DISPATCHED",  # paid long ago, so the dispatcher never picks it up
            "created_at": row["decided_at"],
            "dispatch_attempts": 1,
            "dispatched_at": f"{claim['decided_on']}T23:00:00Z",
        }
        add(connection, "payment_instructions", "instruction_id", paid, ("payload_json",))
    return 1


def _add_paper(connection: sqlite3.Connection, paper: dict, kind: str) -> int:
    column, value = (
        ("c.claim_number", paper["claim_number"])
        if kind == "past"
        else ("s.submission_id", paper["submission_id"])
    )
    claim = connection.execute(
        "SELECT c.id FROM claims c "  # noqa: S608
        f"LEFT JOIN fnol_submissions s ON s.claim_id = c.id WHERE {column} = ?",
        (value,),
    ).fetchone()
    if claim is None:
        return 0  # its report was not accepted, or has not been replayed
    past = kind == "past"
    when = f"{paper.get('arrives_on', paper['dated'])}T15:30:00Z"
    row = {
        "evidence_number": paper["document_id"],
        "claim_id": claim["id"],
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
    return add(connection, "evidence", "evidence_number", row, ("body",))


def storm(settings: Settings, folder: Path, which: str, papers: bool) -> list[tuple[str, str]]:
    """Send storm reports through the real v1 bridge, skipping any it already has."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    path = ready_database(settings)
    names = STORM_FILES[which] if (folder / "storm" / "first_12.jsonl").exists() else None
    files = (
        [folder / "storm" / name for name in names]
        if names
        else sorted((folder / "storm").glob("*_[0-9]*.jsonl"))
    )
    reports = [report for file in files for report in read_jsonl(file)]
    with connect(path) as connection:
        if "cs_work_records" not in tables(connection):
            raise Stop("The homes come first: uv run python -m scripts.claims_set load")
        have = {
            row["submission_id"]
            for row in connection.execute("SELECT submission_id FROM fnol_submissions")
        }
    waiting = [report for report in reports if report["submissionId"] not in have]
    outcomes = []
    if waiting:
        back_up(path)
        with TestClient(create_app(settings)) as client:
            for report in waiting:
                answer = client.post(
                    "/api/v1/fnol", json=report, headers={"X-Bridge-Key": settings.bridge_key}
                ).json()
                outcomes.append((report["submissionId"], answer.get("errCd") or answer["claimNo"]))
    accepted = [item for item in outcomes if item[1].startswith("JVM-CL-")]
    print(f"{len(reports)} reports: {len(accepted)} new claims, {len(reports) - len(waiting)} here")
    for submission, code in outcomes:
        if not code.startswith("JVM-CL-"):
            print(f"  {submission} refused by the bridge: {code}")
    if ("RB-7804", "NOPOLICY") in outcomes:
        print("  RB-7804: Polaris extract 0043 cancelled that policy the day after the storm.")
        print("  The bridge checks today's mirror, not the loss date. Ask the client about it.")
    if papers:
        wanted = {report["submissionId"] for report in reports}
        rows = [
            row
            for row in read_jsonl(folder / "storm" / "documents.jsonl")
            if row["submission_id"] in wanted
        ]
        rows.sort(key=lambda row: row["document_id"])
        with transaction(path) as connection:
            count = sum(_add_paper(connection, row, "storm") for row in rows)
        print(f"  {count} papers filed as evidence")
    return outcomes


def check(settings: Settings, folder: Path) -> list[str]:
    """Problems with the files, as plain sentences. An empty list means they are whole."""
    problems = []
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        file = folder / name
        if not file.exists():
            problems.append(f"{name} is missing.")
        elif digest_of(file) != digest:
            problems.append(f"{name} has been changed.")
    homes = {row["policy_number"] for row in read_jsonl(folder / "policies.jsonl")}
    homes |= {"JVM-HO-20481", "JVM-HO-19307", "JVM-HO-17254"}
    past = read_jsonl(folder / "past_claims.jsonl")
    batches = {row["batch_id"]: row for row in read_csv(folder / "product_batches.csv")}
    work = read_csv(folder / "work_records.csv")
    papers = read_jsonl(folder / "storm" / "documents.jsonl")
    reports = [
        row
        for file in sorted((folder / "storm").glob("*_[0-9]*.jsonl"))
        for row in read_jsonl(file)
    ]
    known = {row["submissionId"] for row in reports}
    intake = {row["submission_id"] for row in read_jsonl(folder / "storm" / "intake.jsonl")}
    if intake != known:
        problems.append("Storm reports and storm/intake.jsonl don't list the same submissions.")
    checks = (
        ("past claim", (row["policy_number"] for row in past), homes),
        ("work record", (row["policy_number"] for row in work), homes),
        ("storm report", (row["polNo"] for row in reports), homes),
        ("storm paper", (row["submission_id"] for row in papers), known),
        ("batch", (row["made_from"] for row in batches.values() if row["made_from"]), batches),
        (
            "work record",
            (row["batch_id"] for row in work if row["batch_id"] not in ("", "000000")),
            batches,
        ),
    )
    for what, values, allowed in checks:
        for value in sorted({value for value in values if value not in allowed}):
            problems.append(f"A {what} points to {value}, which isn't in the set.")
    print(
        f"Files: {len(homes)} homes, {len(past)} past claims, {len(reports)} storm reports, "
        f"{len(papers)} storm papers, {len(work)} work records, {len(batches)} batches."
    )
    if settings.database_path.exists():
        with connect(settings.database_path) as connection:
            if "cs_work_records" in tables(connection):
                marks = ", ".join("?" for _ in known)
                got = connection.execute(
                    f"SELECT COUNT(*) AS n FROM fnol_submissions WHERE submission_id IN ({marks})",  # noqa: S608
                    tuple(sorted(known)),
                ).fetchone()["n"]
                numbers = {row["claim_number"] for row in past}
                rows = connection.execute("SELECT claim_number FROM claims").fetchall()
                loaded = sum(row["claim_number"] in numbers for row in rows)
                print(f"Your database: {loaded} past claims and {got} storm claims from this set.")
            else:
                print("Your database: not loaded yet.")
    for problem in problems:
        print(f"  Problem: {problem}")
    print("The files are whole." if not problems else f"{len(problems)} problems.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add the fuller claims set. It only adds.")
    parser.add_argument("command", choices=["load", "storm", "check"])
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--practice", action="store_true", help="40 storm reports")
    size.add_argument("--all", action="store_true", help="100 storm reports")
    parser.add_argument("--papers", action="store_true", help="file storm papers as evidence")
    parser.add_argument("--from", dest="folder", type=Path, default=DEFAULT_SET)
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    try:
        if args.command == "load":
            load(settings, args.folder)
        elif args.command == "storm":
            which = "all" if args.all else "practice" if args.practice else "first"
            storm(settings, args.folder, which, args.papers)
        else:
            return 1 if check(settings, args.folder) else 0
    except sqlite3.OperationalError as error:
        if "locked" not in str(error):
            raise
        raise Stop("Something else is using the database. Stop the app, then try again.") from error
    return 0


if __name__ == "__main__":
    sys.exit(main())
