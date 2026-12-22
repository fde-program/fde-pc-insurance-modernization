from __future__ import annotations

import json
import sqlite3

import pytest

from app.config import Settings
from app.db import connect, transaction
from app.main import create_app
from app.seed import seed_database
from scripts import claims_set
from scripts.claims_set import DEFAULT_SET, Stop, check, fingerprint, load, read_csv, storm


@pytest.fixture
def settings(tmp_path):
    return Settings(database_path=tmp_path / "desk.db", outbox_ledger_path=tmp_path / "ledger.log")


@pytest.fixture
def worked_on(settings):
    """A database a learner has used: a claim, evidence, and tables of their own."""
    seed_database(settings.database_path)
    app = create_app(settings)
    actor = app.state.repositories.get_actor("maya.chen")
    number = app.state.claim_service.create_claim(
        actor=actor,
        policy_number="JVM-HO-20481",
        incident_date="2026-10-29",
        loss_type="Windstorm",
        summary="My own test claim from Week 3, please keep it.",
        location="Garage",
    )
    app.state.evidence_service.add(
        actor=actor,
        claim_number=number,
        title="My note",
        category="statement",
        source="Me",
        body="Evidence I added by hand in Week 3.",
    )
    with transaction(settings.database_path) as connection:
        connection.execute("CREATE TABLE agent_drafts (id INTEGER PRIMARY KEY, body TEXT)")
        connection.execute("INSERT INTO agent_drafts(body) VALUES ('a draft waiting for approval')")
    return settings


def snapshot(settings):
    with connect(settings.database_path) as connection:
        return fingerprint(connection)


def unchanged(settings, before):
    with connect(settings.database_path) as connection:
        return fingerprint(connection, before) == before


def test_files_are_whole(settings):
    assert check(settings, DEFAULT_SET) == []


def test_load_and_storm_leave_existing_rows_alone(worked_on):
    before = snapshot(worked_on)
    load(worked_on, DEFAULT_SET)
    outcomes = storm(worked_on, DEFAULT_SET, "all", True)
    assert len(outcomes) == 100 and all(code.startswith("JVM-CL-") for _, code in outcomes)
    assert unchanged(worked_on, before)


def test_everything_twice_changes_nothing(worked_on):
    load(worked_on, DEFAULT_SET)
    storm(worked_on, DEFAULT_SET, "practice", True)
    before = snapshot(worked_on)
    assert not any(load(worked_on, DEFAULT_SET).values())
    assert storm(worked_on, DEFAULT_SET, "practice", True) == []
    assert snapshot(worked_on) == before


def test_your_next_claim_still_gets_a_free_number(worked_on):
    load(worked_on, DEFAULT_SET)
    storm(worked_on, DEFAULT_SET, "first", True)
    app = create_app(worked_on)
    actor = app.state.repositories.get_actor("maya.chen")
    number = app.state.claim_service.create_claim(
        actor=actor,
        policy_number="JVM-HO-20481",
        incident_date="2026-10-29",
        loss_type="Windstorm",
        summary="A claim taken by phone after the load.",
        location="Fence",
    )
    evidence = app.state.evidence_service.add(
        actor=actor,
        claim_number=number,
        title="Call note",
        category="statement",
        source="Phone",
        body="Taken over the phone after the load.",
    )
    with connect(worked_on.database_path) as connection:
        for table, column, mine in (
            ("claims", "claim_number", number),
            ("evidence", "evidence_number", evidence),
        ):
            top = connection.execute(f"SELECT MAX({column}) AS top FROM {table}").fetchone()["top"]  # noqa: S608
            assert top == mine
    # and the rest of the set still fits around it
    storm(worked_on, DEFAULT_SET, "all", True)


def test_a_clash_stops_and_adds_nothing(worked_on):
    taken = json.loads((DEFAULT_SET / "past_claims.jsonl").read_text().splitlines()[0])
    with transaction(worked_on.database_path) as connection:
        connection.execute(
            "UPDATE claims SET claim_number = ? WHERE summary LIKE 'My own test claim%'",
            (taken["claim_number"],),
        )
    before = snapshot(worked_on)
    with pytest.raises(Stop, match="isn't the one in this set"):
        load(worked_on, DEFAULT_SET)
    assert snapshot(worked_on) == before


def test_a_different_seed_version_stops_before_the_app_can_clear_rows(worked_on):
    with transaction(worked_on.database_path) as connection:
        connection.execute("UPDATE app_meta SET value = 'mine' WHERE key = 'seed_version'")
    before = snapshot(worked_on)
    for run in (
        lambda: load(worked_on, DEFAULT_SET),
        lambda: storm(worked_on, DEFAULT_SET, "first", False),
    ):
        with pytest.raises(Stop, match="different version"):
            run()
    assert snapshot(worked_on) == before


def test_a_changed_row_undoes_the_load(worked_on, monkeypatch):
    before = snapshot(worked_on)
    real = claims_set._add_home

    def careless(connection, home):
        connection.execute("UPDATE evidence SET title = 'oops' WHERE title = 'My note'")
        return real(connection, home)

    monkeypatch.setattr(claims_set, "_add_home", careless)
    with pytest.raises(Stop, match="would have changed"):
        load(worked_on, DEFAULT_SET)
    assert snapshot(worked_on) == before


def test_the_copy_taken_first_opens_and_holds_the_old_rows(worked_on):
    load(worked_on, DEFAULT_SET)
    copies = list((worked_on.database_path.parent / "backups").glob("*.db"))
    assert len(copies) == 1
    with sqlite3.connect(copies[0]) as connection:
        assert connection.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 6
        assert connection.execute("SELECT COUNT(*) FROM agent_drafts").fetchone()[0] == 1


def test_nothing_was_added_to_the_folders_week_2_reads():
    documents = DEFAULT_SET.parent / "policy_documents"
    assert len(list(documents.rglob("JVM-DOC-*.md"))) == 215
    assert len(list((DEFAULT_SET.parent / "polaris").glob("*.psv"))) == 3


def test_a_cancelled_mirror_refuses_one_storm_report(worked_on, capsys):
    from app.config import FIXTURES_DIR
    from app.legacy.polaris import import_extract

    import_extract(worked_on.database_path, FIXTURES_DIR / "polaris" / "extract_0043.psv")
    load(worked_on, DEFAULT_SET)
    outcomes = dict(storm(worked_on, DEFAULT_SET, "first", False))
    assert outcomes["RB-7804"] == "NOPOLICY"
    assert "extract 0043" in capsys.readouterr().out


def test_every_link_in_the_records_room_leads_somewhere():
    folder = DEFAULT_SET / "records"
    rows = {path.stem: read_csv(path) for path in folder.glob("*.csv")}
    ids = lambda table, field: {row[field] for row in rows[table]}  # noqa: E731
    links = [
        ("homes", "place", "places", "place"),
        ("policy_versions", "home", "homes", "home"),
        ("policy_versions", "replaces", "policy_versions", "document_id"),
        ("clause_refers", "refers_to", "clauses", "clause"),
        ("claims", "home", "homes", "home"),
        ("storm_claims", "home", "homes", "home"),
        ("decisions", "claim", "claims", "claim"),
        ("decisions", "relied_on_page", "pages", "page_id"),
        ("decisions", "follows", "decisions", "decision"),
        ("storm_cites", "decision", "decisions", "decision"),
        ("pages", "document_id", "documents", "document_id"),
        ("page_mentions", "page_id", "pages", "page_id"),
        ("batches", "made_from", "batches", "batch_id"),
        ("notice_names", "batch_id", "batches", "batch_id"),
    ]
    for table, field, target, key in links:
        assert ids(table, field) - {""} <= ids(target, key), (table, field)
    assert ids("work", "batch_id") - ids("batches", "batch_id") == {"", "000000"}
    columns = {name for table in rows.values() for name in table[0]}
    assert not columns & {"contractor", "customer", "insured", "phone", "flag"}
