from __future__ import annotations

import json
import shutil
import sqlite3

import pytest

from app.config import Settings
from app.db import connect, transaction
from app.main import create_app
from app.seed import seed_database
from scripts import claims_set
from scripts.claims_set import DEFAULT_SET, Stop, check, fingerprint, load, storm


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


def test_every_photo_was_checked_by_a_person_and_belongs_to_a_claim():
    photos = DEFAULT_SET / "photos"
    names = {file.stem for file in photos.glob("*.jpg")}
    listed = json.loads((photos / "photos.manifest.json").read_text())["photos"]
    first, all_claims = (
        {
            json.loads(line)["submissionId"]
            for name in names_of_files
            for line in (DEFAULT_SET / "storm" / name).read_text().splitlines()
        }
        for names_of_files in (
            ["first_12.jsonl"],
            ["first_12.jsonl", "practice_28.jsonl", "rest_60.jsonl"],
        )
    )
    replies = (DEFAULT_SET / "storm" / "customer_replies.jsonl").read_text().splitlines()
    attached = {json.loads(line).get("attach") for line in replies} - {None}
    assert len(names) == 83
    assert set(json.loads((photos / "masks.json").read_text())) == names
    assert {photo["photo"] for photo in listed} == names
    with_photos = {photo["claim_submission"] for photo in listed}
    assert first <= with_photos <= all_claims
    assert len(with_photos) == 40
    assert {photo["photo"] for photo in listed if photo["comes_with"] == "reply"} == attached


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
    taken = json.loads(
        (DEFAULT_SET / "past_claims.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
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


def test_line_endings_from_windows_are_not_a_change(settings, tmp_path):
    copy = tmp_path / "set"
    shutil.copytree(DEFAULT_SET, copy)
    file = copy / "past_claims.jsonl"
    file.write_bytes(file.read_bytes().replace(b"\n", b"\r\n"))
    assert check(settings, copy) == []
    file.write_bytes(file.read_bytes().replace(b"Hail", b"Snow", 1))
    assert check(settings, copy) == ["past_claims.jsonl has been changed."]


def test_a_busy_database_gets_a_plain_message(worked_on, monkeypatch):
    monkeypatch.setenv("LOSS_DESK_DB", str(worked_on.database_path))
    holder = sqlite3.connect(worked_on.database_path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(claims_set, "connect", lambda path: sqlite3.connect(path, timeout=0.1))
    with pytest.raises(Stop, match="Stop the app"):
        claims_set.main(["load"])
    holder.close()
