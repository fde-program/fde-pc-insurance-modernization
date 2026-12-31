from __future__ import annotations

import json
import shutil

import pytest

from app.config import Settings
from app.db import connect, transaction
from app.main import create_app
from app.seed import seed_database
from scripts.practice_claims import (
    PRACTICE,
    Stop,
    check,
    fingerprint,
    folders,
    load,
    read,
)


@pytest.fixture
def settings(tmp_path):
    made = Settings(database_path=tmp_path / "desk.db", outbox_ledger_path=tmp_path / "ledger.log")
    seed_database(made.database_path)
    return made


def my_claim(settings):
    app = create_app(settings)
    actor = app.state.repositories.get_actor("maya.chen")
    number = app.state.claim_service.create_claim(
        actor=actor,
        policy_number="JVM-HO-20481",
        incident_date="2026-10-29",
        loss_type="Windstorm",
        summary="My own test claim, please keep it.",
        location="Garage",
    )
    evidence = app.state.evidence_service.add(
        actor=actor,
        claim_number=number,
        title="My note",
        category="statement",
        source="Me",
        body="Evidence I added by hand.",
    )
    return number, int(evidence[-6:])


def rows(settings):
    with connect(settings.database_path) as connection:
        return fingerprint(connection)


def test_the_files_are_whole(settings):
    assert folders()
    assert check(settings) == []


def test_a_changed_file_is_noticed(settings, tmp_path):
    shutil.copytree(PRACTICE, tmp_path / "copy")
    name = next(iter(folders()))
    (tmp_path / "copy" / name / "data" / "people.jsonl").write_text("changed")
    assert check(settings, tmp_path / "copy") == [f"{name}/data/people.jsonl has been changed."]


def test_it_only_adds_and_a_second_run_adds_nothing(settings):
    my_claim(settings)
    with transaction(settings.database_path) as connection:
        connection.execute("CREATE TABLE my_own_notes (id INTEGER PRIMARY KEY, body TEXT)")
        connection.execute("INSERT INTO my_own_notes(body) VALUES ('a draft waiting for approval')")
    before = rows(settings)
    added = load(settings)
    assert added["claims"] == sum(len(read(f, "claims")) for f in folders().values())
    assert added["papers"] == sum(len(read(f, "documents")) for f in folders().values())
    with connect(settings.database_path) as connection:
        assert fingerprint(connection, before) == before
    after = rows(settings)
    assert not any(load(settings).values())
    assert rows(settings) == after


def test_one_folder_at_a_time_comes_to_the_same(settings):
    total = sum(load(settings, name)["claims"] for name in folders())
    assert total == sum(len(read(f, "claims")) for f in folders().values())
    assert not any(load(settings).values())


def test_your_evidence_numbers_carry_on_from_your_own(settings):
    _, mine = my_claim(settings)
    load(settings)
    assert my_claim(settings)[1] == mine + 1


@pytest.mark.parametrize("table", ["evidence", "policies", "pc_people"])
def test_a_taken_number_stops_it_before_anything_is_written(settings, table):
    my_claim(settings)
    folder = next(iter(folders().values()))
    paper = read(folder, "documents")[0]["document_id"]
    policy = read(folder, "policies")[0]["policy_number"]
    with transaction(settings.database_path) as connection:
        if table == "evidence":
            connection.execute(
                "UPDATE evidence SET evidence_number = ? WHERE title = 'My note'", (paper,)
            )
        elif table == "policies":
            connection.execute(
                "UPDATE policies SET policy_number = ? WHERE policy_number = 'JVM-HO-20481'",
                (policy,),
            )
        else:
            connection.execute("CREATE TABLE pc_people (mine TEXT)")
    before = rows(settings)
    with pytest.raises(Stop):
        load(settings)
    assert rows(settings) == before


def test_a_loaded_claim_opens_in_the_desk_with_its_papers(settings):
    load(settings)
    repositories = create_app(settings).state.repositories
    for folder in folders().values():
        papers = read(folder, "documents")
        for claim in read(folder, "claims"):
            with connect(settings.database_path) as connection:
                row = connection.execute(
                    "SELECT p.claim_number, p.typed_json, c.summary, c.created_by, "
                    "(SELECT COUNT(*) FROM evidence e WHERE e.claim_id = c.id) AS papers "
                    "FROM pc_claims p JOIN claims c ON c.claim_number = p.claim_number "
                    "WHERE p.submission_id = ?",
                    (claim["submission_id"],),
                ).fetchone()
            assert row["summary"] == claim["summary"]
            assert json.loads(row["typed_json"]) == claim["typed"]
            mine = [p for p in papers if p["submission_id"] == claim["submission_id"]]
            assert row["papers"] == len(mine)
            partner = claim["channel"].endswith("-BRIDGE")
            assert row["created_by"] == ("fnol.bridge" if partner else "maya.chen")
            assert repositories.get_claim(row["claim_number"]) is not None


def test_a_search_index_of_your_own_doesnt_stop_it(settings):
    with transaction(settings.database_path) as connection:
        connection.execute("CREATE VIRTUAL TABLE my_search USING fts5(body)")
        connection.execute("INSERT INTO my_search(body) VALUES ('water damage')")
        connection.execute("CREATE TABLE my_cache (key TEXT PRIMARY KEY, body TEXT) WITHOUT ROWID")
        connection.execute("INSERT INTO my_cache VALUES ('roof', 'my saved answer')")
    before = rows(settings)
    assert before["my_cache"]
    load(settings)
    with connect(settings.database_path) as connection:
        assert fingerprint(connection, before) == before
        assert connection.execute("SELECT COUNT(*) AS n FROM my_search").fetchone()["n"] == 1
    with transaction(settings.database_path) as connection:
        connection.execute("UPDATE my_cache SET body = 'changed'")
        assert fingerprint(connection, before) != before


def test_a_column_you_added_doesnt_stop_the_next_folder(settings):
    first, second = list(folders())[:2]
    load(settings, first)
    with transaction(settings.database_path) as connection:
        connection.execute("ALTER TABLE pc_claims ADD COLUMN my_note TEXT")
    assert load(settings, second)["claims"]
    assert not any(load(settings, first).values())
