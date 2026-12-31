"""Add the test files that came after the first storm pack. It only adds.

    uv run python -m scripts.storm_addon list                   # the folders and their claims
    uv run python -m scripts.storm_addon load                   # all of them
    uv run python -m scripts.storm_addon load 1-clean-files     # one folder
    uv run python -m scripts.storm_addon reply RB-7905 partner  # what comes back if you ask
    uv run python -m scripts.storm_addon check                  # are the files whole, what's loaded

Running anything twice adds nothing.

What keeps your work safe:
- the whole load runs on a copy of your database first. If a number is already taken, or one row you
  had would change, it stops there and your own database is never opened for writing;
- a copy goes to .local/backups/ before the first row is added;
- no UPDATE, DELETE, DROP or reset is run on your rows. A few of the claims this pack adds are
  already underway, and the app's own steps move those;
- claim and evidence numbers you make afterwards carry on from your own last one.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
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

ADDON = FIXTURES_DIR / "storm_addon"
NEW_TABLES = {
    # Who is on each claim, so an assistant never makes a contact up.
    "cs_storm_people": ("submission_id, role, name", ("submission_id", "role", "name", "about")),
    # What is on each file and where it is kept. Open one paper from here, not all of them.
    "cs_storm_papers": (
        "document_id",
        (
            "document_id",
            "submission_id",
            "kind",
            "title",
            "written_by",
            "dated",
            "arrives_on",
            "desk_may_read",
            "stored_in",
        ),
    ),
    # What has already happened on a claim: requests, answers, holds, photos waiting for a check.
    "cs_storm_history": (
        "history_id",
        (
            "history_id",
            "submission_id",
            "happened_on",
            "kind",
            "role",
            "name",
            "text",
            "document_id",
            "desk_may_read",
        ),
    ),
}


def folders(root: Path = ADDON) -> dict[str, list[str]]:
    return json.loads((root / "folders.json").read_text(encoding="utf-8"))


def read_set(root: Path, claims: set[str]) -> dict[str, list[dict]]:
    data, storm = root / "data", root / "data" / "storm"
    reports = [r for r in read_jsonl(storm / "addon_26.jsonl") if r["submissionId"] in claims]
    homes = {r["polNo"] for r in reports}
    past = [r for r in read_jsonl(data / "past_claims.jsonl") if r["policy_number"] in homes]
    numbers = {r["claim_number"] for r in past}

    def on_claim(name: str) -> list[dict]:
        return [r for r in read_jsonl(storm / name) if r["submission_id"] in claims]

    return {
        "reports": reports,
        "homes": [r for r in read_jsonl(data / "policies.jsonl") if r["policy_number"] in homes],
        "past": past,
        "past_papers": [
            r for r in read_jsonl(data / "past_documents.jsonl") if r["claim_number"] in numbers
        ],
        "work": [r for r in read_csv(data / "work_records.csv") if r["policy_number"] in homes],
        "intake": on_claim("intake.jsonl"),
        "people": on_claim("people.jsonl"),
        "papers": on_claim("documents.jsonl"),
        "history": on_claim("history.jsonl"),
        "steps": on_claim("app_steps.jsonl"),
        "photos": [
            r
            for r in json.loads(
                (data / "photos" / "photos.manifest.json").read_text(encoding="utf-8")
            )["photos"]
            if (r["claim_submission"] in claims and r["comes_with"] in ("report", "later"))
            or r["claim_submission"] in numbers
        ],
    }


def same_or_add(connection: sqlite3.Connection, table: str, keys: tuple, row: dict) -> int:
    where = " AND ".join(f"{key} = ?" for key in keys)
    found = connection.execute(
        f"SELECT * FROM {table} WHERE {where}",  # noqa: S608
        tuple(row[key] for key in keys),
    ).fetchone()
    if found is not None:
        if any(found[name] != value for name, value in row.items()):
            raise Stop(f"{table} already has {row[keys[0]]}, and it isn't the one in this pack.")
        return 0
    connection.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",  # noqa: S608
        tuple(row.values()),
    )
    return 1


def lower_ids(connection: sqlite3.Connection, table: str, count: int):
    """The app numbers a new claim or paper after the row with the highest id. Rows from this pack
    go in below your first one, so your own numbering carries on as if they weren't there."""
    first = connection.execute(f"SELECT MIN(id) AS n FROM {table}").fetchone()["n"]  # noqa: S608
    start = min(first if first is not None else 1, 1) - count
    return iter(range(start, start + count))


def evidence_row(paper: dict, claim_id: int, past: bool) -> dict:
    when = f"{paper.get('arrives_on', paper['dated'])}T15:30:00Z"
    return {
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


def add_papers(connection: sqlite3.Connection, papers: list[tuple[dict, int, bool]]) -> int:
    ids = lower_ids(connection, "evidence", len(papers))
    count = 0
    for paper, claim_id, past in papers:
        row = {"id": next(ids), **evidence_row(paper, claim_id, past)}
        count += add(connection, "evidence", "evidence_number", row, ("claim_id", "body"))
    return count


def index_row(paper: dict) -> dict:
    return {name: paper[name] for name in NEW_TABLES["cs_storm_papers"][1] if name != "stored_in"}


def photo_row(photo: dict) -> dict:
    return {
        "document_id": photo["photo"],
        "submission_id": photo["claim_submission"],
        "kind": "photo",
        "title": photo["title"],
        "written_by": photo["sent_by"],
        "dated": photo["dated"],
        "arrives_on": photo["arrives_on"],
        # A photo on an older claim is part of that claim, so the desk side never sees it.
        "desk_may_read": "no" if photo["comes_with"] == "older claim" else "yes",
        "stored_in": f"fixtures/storm_addon/data/photos/{photo['file']}",
    }


def add_past(connection: sqlite3.Connection, claims: list[dict]) -> int:
    claim_ids = lower_ids(connection, "claims", len(claims))
    pay_ids = lower_ids(connection, "payment_instructions", len(claims))
    count = 0
    for claim in claims:
        number, digits = claim["claim_number"], int(claim["claim_number"][-6:])
        policy = connection.execute(
            "SELECT id FROM policies WHERE policy_number = ?", (claim["policy_number"],)
        ).fetchone()
        row = {
            "id": next(claim_ids),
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
            "legacy_case_ref": f"AS400-{500000 + digits}",
        }
        pay_id = next(pay_ids)
        same = ("policy_id", "incident_date", "summary")
        if not add(connection, "claims", "claim_number", row, same):
            continue
        count += 1
        for kind, before, after, note, who, when in (
            (
                "CLAIM_CREATED",
                None,
                "SUBMITTED",
                "Brought over from the claims archive; steps in between were not kept.",
                "maya.chen",
                row["created_at"],
            ),
            (
                "HUMAN_DECISION",
                "READY_DECISION",
                claim["status"],
                claim["decision_reason"],
                "eli.brooks",
                row["decided_at"],
            ),
        ):
            connection.execute(
                "INSERT INTO claim_events(claim_id, event_type, from_status, to_status, note, "
                "actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (row["id"], kind, before, after, note, who, when),
            )
        if claim["paid_cents"]:
            instruction = f"JVM-PI-{digits:06d}"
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
                "id": pay_id,
                "instruction_id": instruction,
                "message_version": "payment-instruction/v1",
                "claim_id": row["id"],
                "payload_json": json.dumps(payload, sort_keys=True),
                "status": "DISPATCHED",  # paid long ago, so nothing picks it up again
                "created_at": row["decided_at"],
                "dispatch_attempts": 1,
                "dispatched_at": f"{claim['decided_on']}T23:00:00Z",
            }
            add(connection, "payment_instructions", "instruction_id", paid, ("payload_json",))
    return count


def new_tables(connection: sqlite3.Connection) -> None:
    for table, (key, columns) in NEW_TABLES.items():
        body = ", ".join(f"{name} TEXT NOT NULL" for name in columns)
        connection.execute(f"CREATE TABLE IF NOT EXISTS {table} ({body}, PRIMARY KEY ({key}))")
        found = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        if found != set(columns):
            raise Stop(f"A table called {table} is already here with other columns.")


def first_part(settings: Settings, rows: dict, before: dict) -> dict[str, int]:
    """Homes, older claims and their papers, repair records and who is on each claim."""
    added: dict[str, int] = {}
    with transaction(settings.database_path) as connection:
        new_tables(connection)
        added["homes"] = 0
        for home in rows["homes"]:
            names = (
                "policy_number",
                "holder_name",
                "property_address",
                "effective_date",
                "expiry_date",
                "status",
            )
            row = {name: home[name] for name in names}
            row["coverage_json"] = json.dumps(home["coverage"], sort_keys=True)
            row["mirror_updated_at"] = "2026-10-30T02:00:00Z"
            added["homes"] += add(connection, "policies", "policy_number", row, names[:4])
        added["older claims"] = add_past(connection, rows["past"])
        ids = {
            row["claim_number"]: row["id"]
            for row in connection.execute("SELECT id, claim_number FROM claims")
        }
        added["older claims' papers"] = add_papers(
            connection, [(p, ids[p["claim_number"]], True) for p in rows["past_papers"]]
        )
        for name, table, source in (
            ("repair records", "cs_work_records", rows["work"]),
            ("arrival dates", "cs_storm_intake", rows["intake"]),
        ):
            key, columns = CS_TABLES[table]
            added[name] = sum(
                same_or_add(connection, table, (key,), {c: row[c] for c in columns})
                for row in source
            )
        added["people"] = sum(
            same_or_add(connection, "cs_storm_people", ("submission_id", "role", "name"), row)
            for row in rows["people"]
        )
        added["history"] = sum(
            same_or_add(connection, "cs_storm_history", ("history_id",), row)
            for row in rows["history"]
        )
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed, so this was undone.")
    return added


def reports_part(settings: Settings, rows: dict) -> int:
    """The storm reports, through the app's own bridge. Any it already has are skipped."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    with connect(settings.database_path) as connection:
        have = {
            row["submission_id"]: row
            for row in connection.execute(
                "SELECT s.submission_id, p.policy_number, c.summary FROM fnol_submissions s "
                "JOIN claims c ON c.id = s.claim_id JOIN policies p ON p.id = c.policy_id"
            )
        }
    for report in rows["reports"]:
        mine = have.get(report["submissionId"])
        if mine and mine["policy_number"] != report["polNo"]:
            raise Stop(f"{report['submissionId']} is already used for another home.")
    waiting = [r for r in rows["reports"] if r["submissionId"] not in have]
    if waiting:
        with TestClient(create_app(settings)) as client:
            for report in waiting:
                answer = client.post(
                    "/api/v1/fnol", json=report, headers={"X-Bridge-Key": settings.bridge_key}
                ).json()
                if not str(answer.get("claimNo", "")).startswith("JVM-CL-"):
                    raise Stop(f"The bridge refused {report['submissionId']}: {answer}")
    return len(waiting)


def papers_part(settings: Settings, papers: list[dict], photos: list[dict]) -> dict[str, int]:
    with transaction(settings.database_path) as connection:
        ids = {
            row["submission_id"]: row["claim_id"]
            for row in connection.execute("SELECT submission_id, claim_id FROM fnol_submissions")
        }
        count = add_papers(connection, [(p, ids[p["submission_id"]], False) for p in papers])
        listed = [{**index_row(p), "stored_in": "evidence"} for p in papers]
        listed += [photo_row(photo) for photo in photos]
        for row in listed:
            same_or_add(connection, "cs_storm_papers", ("document_id",), row)
    return {"papers": count}


def steps_left(connection: sqlite3.Connection, steps: list[dict]) -> list[tuple[str, dict]]:
    """The steps still to do, with the claim's number. If a load was cut short, it carries on from
    there. A claim you have worked on yourself is left alone."""
    left = []
    for submission in dict.fromkeys(step["submission_id"] for step in steps):
        mine = [step for step in steps if step["submission_id"] == submission]
        claim = connection.execute(
            "SELECT c.id, c.claim_number FROM claims c "
            "JOIN fnol_submissions s ON s.claim_id = c.id WHERE s.submission_id = ?",
            (submission,),
        ).fetchone()
        done = [
            row["note"]
            for row in connection.execute(
                "SELECT note FROM claim_events WHERE claim_id = ? "
                "AND event_type != 'CLAIM_CREATED' ORDER BY id",
                (claim["id"],),
            )
        ]
        ours = len(done) < len(mine) and all(
            note.endswith(step["note"]) for note, step in zip(done, mine, strict=False)
        )
        if ours:
            left += [(claim["claim_number"], step) for step in mine[len(done) :]]
    return left


def steps_part(settings: Settings, steps: list[dict]) -> int:
    """Bring the claims that are already underway to where they stand, with the app's own steps, so
    its rules, claim history and audit log all apply."""
    from app.domain import ClaimStatus, EvidenceStatus
    from app.main import create_app

    with connect(settings.database_path) as connection:
        left = steps_left(connection, steps)
        if not left:
            return 0
        before = fingerprint(connection)  # every row but the ones these steps are meant to move
        for number, step in left:
            row = connection.execute("SELECT id FROM claims WHERE claim_number = ?", (number,))
            before["claims"].pop(row.fetchone()["id"], None)
            if step["step"] == "verify":
                row = connection.execute(
                    "SELECT id FROM evidence WHERE evidence_number = ?", (step["value"],)
                )
                before["evidence"].pop(row.fetchone()["id"], None)
    state = create_app(settings).state
    adjuster = state.repositories.get_actor("eli.brooks")
    reviewer = state.repositories.get_actor("priya.nair")
    for claim, step in left:
        value, note = step["value"], step["note"]
        if step["step"] == "verify":
            state.evidence_service.review(
                actor=reviewer,
                evidence_number=value,
                status=EvidenceStatus.VERIFIED,
                note=note,
            )
        elif step["step"] == "to":
            state.claim_service.transition(
                actor=adjuster, claim_number=claim, target=ClaimStatus(value), note=note
            )
        else:
            state.claim_service.decide(
                actor=adjuster, claim_number=claim, decision=ClaimStatus(value), reason=note
            )
    with connect(settings.database_path) as connection:
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed.")
    return len({number for number, _ in left})


def apply(settings: Settings, rows: dict) -> dict[str, int]:
    with connect(settings.database_path) as connection:
        before = fingerprint(connection)
    added = first_part(settings, rows, before)
    added["storm reports"] = reports_part(settings, rows)
    added |= papers_part(settings, rows["papers"], rows["photos"])
    with connect(settings.database_path) as connection:
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed.")
    added["already underway"] = steps_part(settings, rows["steps"])
    if any(added.values()):
        with transaction(settings.database_path) as connection:
            record_audit(
                connection,
                actor_id="theo.martin",
                action="storm_addon.load",
                entity_type="storm_addon",
                entity_id="storm_addon",
                details=added,
            )
    return added


def on_a_copy(settings: Settings, work) -> None:
    """Do it all on a throwaway copy. Anything that would go wrong goes wrong there."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / settings.database_path.name
        source, target = sqlite3.connect(settings.database_path), sqlite3.connect(copy)
        with target:
            source.backup(target)
        source.close()
        target.close()
        work(
            dataclasses.replace(
                settings, database_path=copy, outbox_ledger_path=Path(folder) / "ledger.log"
            )
        )


def ready(settings: Settings) -> Path:
    path = ready_database(settings)
    with connect(path) as connection:
        if "cs_work_records" not in tables(connection):
            raise Stop(
                "The first storm pack goes in first: uv run python -m scripts.claims_set load"
            )
    return path


def load(settings: Settings, which: str = "all", root: Path = ADDON) -> dict[str, int]:
    known = folders(root)
    if which != "all" and which not in known:
        raise Stop(f"There's no folder called {which}. Pick one of: {', '.join(known)}")
    claims = {c for name, ids in known.items() if which in ("all", name) for c in ids}
    rows = read_set(root, claims)
    path = ready(settings)
    on_a_copy(settings, lambda copy: apply(copy, rows))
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


def reply(settings: Settings, claim: str, who: str, root: Path = ADDON) -> list[str]:
    """File what that person sends back, as new papers. Ask your adjuster page to send first."""
    storm, back = root / "data" / "storm", root / "replies"
    answers = [r for r in read_jsonl(back / "replies.jsonl") if r["submission_id"] == claim]
    if claim not in {c for ids in folders(root).values() for c in ids}:
        raise Stop(f"{claim} isn't one of this pack's claims.")
    firms = sorted({r["name"] for r in answers if r["role"] == who.lower() == "contractor"})
    if len(firms) > 1:
        raise Stop(f"{claim} has more than one contractor. Say which: {', '.join(firms)}")
    answer = next((r for r in answers if who.lower() in (r["name"].lower(), r["role"])), None)
    if answer is None:
        people = [r for r in read_jsonl(storm / "people.jsonl") if r["submission_id"] == claim]
        names = sorted({r["name"] if r["role"] == "contractor" else r["role"] for r in people})
        print(
            f"No answer has come from {who} on {claim}. People on this claim: {', '.join(names)}."
        )
        return []
    path = ready(settings)
    with connect(path) as connection:
        if not connection.execute(
            "SELECT 1 FROM fnol_submissions WHERE submission_id = ?", (claim,)
        ).fetchone():
            raise Stop(f"{claim} isn't loaded yet: uv run python -m scripts.storm_addon load")
    papers = [
        r for r in read_jsonl(back / "reply_documents.jsonl") if r["reply"] == answer["reply"]
    ]
    manifest = json.loads((root / "data/photos/photos.manifest.json").read_text(encoding="utf-8"))
    photos = [r for r in manifest["photos"] if r.get("reply") == answer["reply"]]

    def work(target: Settings) -> dict[str, int]:
        with connect(target.database_path) as connection:
            before = fingerprint(connection)
        with transaction(target.database_path) as connection:
            new_tables(connection)
        added = papers_part(target, papers, photos)
        with connect(target.database_path) as connection:
            if fingerprint(connection, before) != before:
                raise Stop("A row you already had would have changed.")
        return added

    on_a_copy(settings, work)
    backup = back_up(path)
    new = work(settings)["papers"]
    if not new:
        backup.unlink()
    names = [p["document_id"] for p in papers] + [p["photo"] for p in photos]
    print(f"{answer['name'] or answer['role']} on {claim}: {answer['text']}")
    print(f"{'Filed' if new else 'Already filed'}: {', '.join(names)}")
    return names


def check(settings: Settings, root: Path = ADDON) -> list[str]:
    """Problems with the files, as plain sentences. An empty list means they are whole."""
    problems = []
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        if not (root / name).exists():
            problems.append(f"{name} is missing.")
        elif digest_of(root / name) != digest:
            problems.append(f"{name} has been changed.")
    claims = {c for ids in folders(root).values() for c in ids}
    rows = read_set(root, claims)
    if {r["submissionId"] for r in rows["reports"]} != claims:
        problems.append("The reports and folders.json don't list the same claims.")
    for paper in rows["papers"]:
        total = (paper["fields"] or {}).get("total_cents")
        if total is not None and f"${total / 100:,.2f}" not in paper["body"]:
            problems.append(f"{paper['document_id']} says one total and holds another.")
        if not re.fullmatch(r"JVM-EV-27\d{4}", paper["document_id"]):
            problems.append(f"{paper['document_id']} is outside this pack's numbers.")
    photos = root / "data" / "photos"
    masks = json.loads((photos / "masks.json").read_text(encoding="utf-8"))
    waiting = {r["document_id"] for r in rows["history"] if r["kind"] == "photo_waiting"}
    if {p.stem for p in photos.glob("*.jpg")} - waiting != set(masks) - waiting:
        problems.append("A photo hasn't been checked for things to hide.")
    pictures = len(list(photos.glob("*.jpg")))
    print(
        f"Files: {len(claims)} claims, {len(rows['papers'])} papers, {pictures} photos, "
        f"{len(rows['past'])} older claims, {len(rows['homes'])} homes."
    )
    if settings.database_path.exists():
        with connect(settings.database_path) as connection:
            here = {
                row["submission_id"]
                for row in connection.execute("SELECT submission_id FROM fnol_submissions")
            }
        print(f"Your database: {len(claims & here)} of {len(claims)} claims loaded.")
        with connect(settings.database_path) as connection:
            left = steps_left(connection, [s for s in rows["steps"] if s["submission_id"] in here])
        if left:
            print("  Some claims aren't where they should stand yet. Run load again.")
    for problem in problems:
        print(f"  Problem: {problem}")
    print("The files are whole." if not problems else f"{len(problems)} problems.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add the extra storm test files. It only adds.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    one = sub.add_parser("load")
    one.add_argument("folder", nargs="?", default="all")
    back = sub.add_parser("reply")
    back.add_argument("claim")
    back.add_argument("who", help="policyholder, partner, or the contractor's name in quotes")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    try:
        if args.command == "list":
            for name, claims in folders().items():
                print(f"{name}: {', '.join(claims)}")
        elif args.command == "load":
            load(settings, args.folder)
        elif args.command == "reply":
            reply(settings, args.claim, args.who)
        else:
            return 1 if check(settings) else 0
    except sqlite3.OperationalError as error:
        if "locked" not in str(error):
            raise
        raise Stop("Something else is using the database. Stop the app, then try again.") from error
    return 0


if __name__ == "__main__":
    sys.exit(main())
