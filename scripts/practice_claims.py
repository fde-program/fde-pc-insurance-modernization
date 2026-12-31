"""Add the practice claims to your copy of the Loss Desk. It only adds.

    uv run python -m scripts.practice_claims list               # the folders and their claims
    uv run python -m scripts.practice_claims load               # every folder you have
    uv run python -m scripts.practice_claims load 1-start-here  # one folder
    uv run python -m scripts.practice_claims check              # are the files whole, what's loaded

Running anything twice adds nothing.

What keeps your work safe:
- the whole load runs on a copy of your database first. If a number is already taken, or a row you
  had would change, it stops there and your own database isn't touched;
- a copy goes to .local/backups/ before the first row is added;
- no UPDATE, DELETE, DROP or reset is run on your rows;
- evidence you add afterwards carries on from your own last number.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sqlite3
import sys
import tempfile
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

from app.config import FIXTURES_DIR, Settings
from app.db import connect, transaction
from app.legacy.fnol_v1 import FnolBridgeService, to_v1_date
from app.repositories import Repositories
from app.seed import SEED_VERSION, seed_database
from app.services.claims import ClaimService

PRACTICE = FIXTURES_DIR / "practice_claims"
POLICY = ("policy_number", "holder_name", "property_address", "effective_date", "expiry_date")
# What the app has no place for goes in tables of its own. Each: its key, then its columns.
NEW_TABLES = {
    "pc_claims": (
        "submission_id",
        "submission_id claim_number received_on channel loss_cause_code picked_type typed_json",
    ),
    "pc_filing": ("submission_id, at", "submission_id at result note"),
    "pc_people": ("submission_id, role, name", "submission_id role name about"),
    "pc_papers": (
        "document_id",
        "document_id submission_id kind written_by dated arrived_on filed_under_json",
    ),
    "pc_other_claims": (
        "claim_id",
        "claim_id policy_number incident_date opened_on kind status summary",
    ),
    "pc_other_papers": (
        "document_id",
        "document_id claim_id kind category title written_by dated body",
    ),
}


class Stop(SystemExit):
    def __init__(self, why: str) -> None:
        super().__init__(f"Stopped. Nothing was added.\n{why}")


def read(folder: Path, name: str) -> list[dict]:
    text = (folder / "data" / f"{name}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def folders(root: Path = PRACTICE) -> dict[str, Path]:
    return {p.parent.name: p.parent for p in sorted(root.glob("*/manifest.json"))}


def tables(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    )
    return [row["name"] for row in rows]


def fingerprint(connection: sqlite3.Connection, only: dict | None = None) -> dict:
    """One hash per row of every table. With `only`, just the rows that were there before.

    A search index you built is left out: SQLite keeps it in virtual tables, which may have no row
    ids. A table made WITHOUT ROWID has none either, so there the hash stands in for the id."""
    result = {}
    kinds = connection.execute("SELECT name, wr FROM pragma_table_list WHERE type = 'table'")
    no_ids = {row["name"]: row["wr"] for row in kinds}
    for table in tables(connection) if only is None else only:
        if table not in no_ids:
            continue
        row_id = "NULL" if no_ids[table] else "rowid"
        found = {}
        for row in connection.execute(f'SELECT {row_id} AS _row, * FROM "{table}"'):  # noqa: S608
            digest = hashlib.sha256(repr(tuple(row)).encode()).hexdigest()
            key = digest if no_ids[table] else row["_row"]
            if only is None or key in only[table]:
                found[key] = digest
        result[table] = found
    return result


def add(connection: sqlite3.Connection, table: str, keys: str, row: dict, same: tuple = ()) -> int:
    """Add one row. If the key is taken, it has to be this same row already."""
    names = keys.split(", ")
    where = " AND ".join(f"{name} = ?" for name in names)
    found = connection.execute(
        f"SELECT * FROM {table} WHERE {where}",  # noqa: S608
        tuple(row[name] for name in names),
    ).fetchone()
    if found is not None:
        if any(found[name] != row[name] for name in same or row):
            raise Stop(f"{row[names[0]]} is already used in {table} for something else.")
        return 0
    connection.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",  # noqa: S608
        tuple(row.values()),
    )
    return 1


def pick(table: str, row: dict, **more: str) -> dict:
    return {name: more.get(name, row.get(name)) for name in NEW_TABLES[table][1].split()}


def new_tables(connection: sqlite3.Connection) -> None:
    for table, (key, columns) in NEW_TABLES.items():
        body = ", ".join(f"{name} TEXT NOT NULL" for name in columns.split())
        connection.execute(f"CREATE TABLE IF NOT EXISTS {table} ({body}, PRIMARY KEY ({key}))")
        found = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        if not set(columns.split()) <= found:
            raise Stop(f"A table called {table} is already here without the columns this needs.")


def add_claim(connection: sqlite3.Connection, settings: Settings, claim: dict) -> str:
    """The app's own steps record the claim: the partner bridge for a partner's report, and the
    first notice form for everybody else."""
    repositories = Repositories(settings.database_path)
    service = ClaimService(repositories)
    if claim["channel"].endswith("-BRIDGE"):
        report = {
            "submissionId": claim["submission_id"],
            "polNo": claim["policy_number"],
            "dtIncident": to_v1_date(claim["incident_date"]),
            "lossCause": claim["loss_cause_code"],
            "lossDesc": claim["summary"],
            "lossLoc": claim["location"],
        }

        # The bridge opens its own transaction. Give it this one, so it's all or nothing.
        class Joined(Repositories):
            def write(self):
                return nullcontext(connection)

        joined = Joined(settings.database_path)
        _, answer = FnolBridgeService(joined, service).submit(report)
        if answer["status"] != "ACCEPTED":
            raise Stop(f"The bridge refused {claim['submission_id']}: {answer}")
        return answer["claimNo"]
    return service.create_claim(
        actor=repositories.get_actor("maya.chen"),
        policy_number=claim["policy_number"],
        incident_date=claim["incident_date"],
        loss_type=claim["picked_type"],
        summary=claim["summary"],
        location=claim["location"],
        connection=connection,
    )


def add_papers(connection: sqlite3.Connection, papers: list[dict], numbers: dict) -> int:
    """New papers go in below your first one, so your own numbering carries on."""
    first = connection.execute("SELECT MIN(id) AS n FROM evidence").fetchone()["n"]
    next_id = min(first if first is not None else 1, 1) - len(papers)
    count = 0
    for offset, paper in enumerate(papers):
        claim = connection.execute(
            "SELECT id FROM claims WHERE claim_number = ?", (numbers[paper["submission_id"]],)
        ).fetchone()
        checked = paper["status"] == "VERIFIED"
        when = f"{paper['arrived_on']}T15:30:00Z"
        row = {
            "id": next_id + offset,
            "claim_id": claim["id"],
            "evidence_number": paper["document_id"],
            "title": paper["title"],
            "category": paper["category"],
            "body": paper["body"],
            "source": paper["written_by"],
            "status": "VERIFIED" if checked else "RECEIVED",
            "added_by": "maya.chen",
            "created_at": when,
            "verified_by": "priya.nair" if checked else None,
            "verified_at": when if checked else None,
            "sha256": hashlib.sha256(paper["body"].encode()).hexdigest(),
        }
        count += add(connection, "evidence", "evidence_number", row, ("claim_id", "body"))
        listed = pick("pc_papers", paper, filed_under_json=json.dumps(paper["filed_under"]))
        add(connection, "pc_papers", "document_id", listed)
    return count


def apply(settings: Settings, chosen: list[Path]) -> dict[str, int]:
    added = dict.fromkeys(("policies", "claims", "papers", "other claims", "their papers"), 0)
    with connect(settings.database_path) as connection:
        before = fingerprint(connection)
    with transaction(settings.database_path) as connection:
        new_tables(connection)
        for folder in chosen:
            # The app keeps one row a policy, so it gets the newest term.
            newest = {p["policy_number"]: p for p in read(folder, "policies")}
            for policy in newest.values():
                row = {name: policy[name] for name in (*POLICY, "status")}
                row["coverage_json"] = json.dumps(policy["coverage"], sort_keys=True)
                row["mirror_updated_at"] = "2026-10-31T02:00:00Z"
                added["policies"] += add(connection, "policies", "policy_number", row, POLICY)
            numbers = {}
            for claim in read(folder, "claims"):
                name = claim["submission_id"]
                mine = connection.execute(
                    "SELECT claim_number FROM pc_claims WHERE submission_id = ?", (name,)
                ).fetchone()
                if mine:
                    numbers[name] = mine["claim_number"]
                    continue
                numbers[name] = add_claim(connection, settings, claim)
                typed = json.dumps(claim["typed"], sort_keys=True)
                row = pick("pc_claims", claim, claim_number=numbers[name], typed_json=typed)
                added["claims"] += add(connection, "pc_claims", "submission_id", row)
            added["papers"] += add_papers(connection, read(folder, "documents"), numbers)
            for table, source, count in (
                ("pc_filing", "filing", None),
                ("pc_people", "people", None),
                ("pc_other_claims", "other_claims", "other claims"),
                ("pc_other_papers", "other_claims_documents", "their papers"),
            ):
                for row in read(folder, source):
                    new = add(connection, table, NEW_TABLES[table][0], pick(table, row))
                    if count:
                        added[count] += new
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed, so this was undone.")
    return added


def copy_database(source: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    here, there = sqlite3.connect(source), sqlite3.connect(target)
    with there:
        here.backup(there)
    here.close()
    there.close()
    return target


def on_a_copy(settings: Settings, work: Callable[[Settings], object]) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = copy_database(settings.database_path, Path(folder) / "copy.db")
        work(dataclasses.replace(settings, database_path=copy))


def ready(settings: Settings) -> Path:
    path = settings.database_path
    if not path.exists():
        seed_database(path)
    with connect(path) as connection:
        row = None
        if "app_meta" in tables(connection):
            row = connection.execute(
                "SELECT value FROM app_meta WHERE key = 'seed_version'"
            ).fetchone()
    if row is None or row["value"] != SEED_VERSION:
        raise Stop(
            f"{path} was seeded with a different version from app/seed.py. Starting the app would "
            "clear its rows, so sort that out first and keep a copy of the file."
        )
    return path


def load(settings: Settings, which: str = "all", root: Path = PRACTICE) -> dict[str, int]:
    known = folders(root)
    if which != "all" and which not in known:
        raise Stop(f"There's no folder called {which}. Pick one of: {', '.join(known)}")
    chosen = [folder for name, folder in known.items() if which in ("all", name)]
    path = ready(settings)
    on_a_copy(settings, lambda copy: apply(copy, chosen))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.parent / "backups" / f"{path.stem}-before-practice-claims-{stamp}.db"
    copy_database(path, backup)
    added = apply(settings, chosen)
    if not any(added.values()):
        backup.unlink()
        print("Already loaded. Nothing was added.")
        return added
    print(f"Copy of your database, from just before: {backup}")
    for name, count in added.items():
        print(f"  {name:<14} {count} added")
    print("Rows you already had: unchanged.")
    return added


def digest_of(path: Path) -> str:
    """Git on Windows can turn line endings into CRLF. That isn't a change to the file."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def check(settings: Settings, root: Path = PRACTICE) -> list[str]:
    """Problems with the files, as plain sentences. An empty list means they are whole."""
    problems = []
    here: set[str] = set()
    if settings.database_path.exists():
        with connect(settings.database_path) as connection:
            if "pc_claims" in tables(connection):
                rows = connection.execute("SELECT submission_id FROM pc_claims")
                here = {row["submission_id"] for row in rows}
    for name, folder in folders(root).items():
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        for file, digest in manifest["files"].items():
            if not (folder / file).exists():
                problems.append(f"{name}/{file} is missing.")
            elif digest_of(folder / file) != digest:
                problems.append(f"{name}/{file} has been changed.")
        if any(problem.startswith(name) for problem in problems):
            continue
        claims = {claim["submission_id"] for claim in read(folder, "claims")}
        papers = len(read(folder, "documents"))
        print(f"{name}: {len(claims)} claims, {papers} papers, {len(claims & here)} loaded.")
    for problem in problems:
        print(f"  Problem: {problem}")
    print("The files are whole." if not problems else f"{len(problems)} problems.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add the practice claims. It only adds.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    sub.add_parser("load").add_argument("folder", nargs="?", default="all")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    try:
        if args.command == "list":
            for name, folder in folders().items():
                ids = ", ".join(claim["submission_id"] for claim in read(folder, "claims"))
                print(f"{name}: {ids}")
        elif args.command == "load":
            load(settings, args.folder)
        else:
            return 1 if check(settings) else 0
    except sqlite3.OperationalError as error:
        if "locked" not in str(error):
            raise
        raise Stop("Something else is using the database. Stop the app, then try again.") from error
    return 0


if __name__ == "__main__":
    sys.exit(main())
