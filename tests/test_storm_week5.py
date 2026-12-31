from __future__ import annotations

import csv
import json
import shutil

import pytest

from app.config import FIXTURES_DIR, Settings
from app.db import connect, transaction
from app.main import create_app
from app.seed import seed_database
from scripts import claims_set, graph_load, storm_week5
from scripts.claims_set import Stop, fingerprint
from scripts.records_bulk import SOURCE
from scripts.storm_week5 import WEEK5, check, load, read_set

GUIDELINES = FIXTURES_DIR / "company_guidelines" / "week-5"


@pytest.fixture
def settings(tmp_path):
    made = Settings(database_path=tmp_path / "desk.db", outbox_ledger_path=tmp_path / "ledger.log")
    seed_database(made.database_path)
    claims_set.load(made, claims_set.DEFAULT_SET)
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
    return int(number[-6:]), evidence


def rows_of(folder):
    tables = {}
    for path in folder.glob("*.csv"):
        with path.open(encoding="utf-8", newline="") as handle:
            tables[path.stem] = list(csv.DictReader(handle))
    return tables


def test_the_files_are_whole(settings):
    assert check(settings) == []


def test_a_changed_file_is_noticed(settings, tmp_path):
    shutil.copytree(WEEK5, tmp_path / "copy")
    (tmp_path / "copy" / "work_records.csv").write_text("changed")
    assert check(settings, tmp_path / "copy") == ["work_records.csv has been changed."]


def test_loading_adds_once_and_changes_nothing_you_had(settings):
    my_claim(settings)
    with connect(settings.database_path) as connection:
        before = fingerprint(connection)
    added = load(settings)
    assert added["storm reports"] == 6
    assert added["papers"] == len(read_set()["papers"])
    assert not any(load(settings).values())
    with connect(settings.database_path) as connection:
        assert fingerprint(connection, before) == before


def test_your_next_claim_number_carries_on_from_the_last_one(settings):
    first, _ = my_claim(settings)
    load(settings)
    second, _ = my_claim(settings)
    assert second == first + 7  # six storm reports came in between, through the bridge


def test_a_number_that_is_taken_stops_before_your_database_is_opened(settings):
    with transaction(settings.database_path) as connection:
        connection.execute(
            "INSERT INTO cs_work_records VALUES ('WR-9001', 'JVM-HO-20481', '2026-01-01', "
            "'Mine', '', '', '')"
        )
    with connect(settings.database_path) as connection:
        before = {name: len(rows) for name, rows in fingerprint(connection).items()}
    with pytest.raises(Stop):
        load(settings)
    with connect(settings.database_path) as connection:
        after = {name: len(rows) for name, rows in fingerprint(connection).items()}
    assert after == before


def test_every_link_in_the_new_records_leads_somewhere():
    old, new = rows_of(SOURCE), rows_of(WEEK5 / "records")
    assert set(new) == set(old)
    both = {name: old[name] + new[name] for name in old}
    ids = lambda table, field: {row[field] for row in both[table]}  # noqa: E731
    for table, field, target, key in (
        ("homes", "place", "places", "place"),
        ("policy_versions", "home", "homes", "home"),
        ("claims", "home", "homes", "home"),
        ("claims", "part", "parts", "part"),
        ("storm_claims", "home", "homes", "home"),
        ("storm_claims", "cause", "causes", "cause"),
        ("storm_parts", "part", "parts", "part"),
        ("work", "home", "homes", "home"),
        ("pages", "document_id", "documents", "document_id"),
        ("page_mentions", "page_id", "pages", "page_id"),
    ):
        assert ids(table, field) <= ids(target, key), (table, field)
    assert ids("work", "batch_id") - ids("batches", "batch_id") == {"", "000000"}
    for table, _, key, _ in graph_load.NODES:
        found = [row[key] for row in both[table]]
        assert len(found) == len(set(found)), table


def test_the_database_and_the_records_tell_the_same_story():
    rows, records = read_set(), rows_of(WEEK5 / "records")
    homes = {row["policy_number"] for row in rows["homes"]}
    assert homes == {row["home"] for row in records["homes"]}
    assert {r["submissionId"]: r["polNo"] for r in rows["reports"]} == {
        r["submission_id"]: r["home"] for r in records["storm_claims"]
    }
    assert [
        (w["work_id"], w["policy_number"], w["done_on"], w["batch_id"]) for w in rows["work"]
    ] == [(w["work_id"], w["home"], w["done_on"], w["batch_id"]) for w in records["work"]]
    documents = {path.stem for path in (WEEK5 / "policy_documents").glob("*.md")}
    assert documents == {row["document_id"] for row in records["policy_versions"]}
    for home in rows["homes"]:
        name = home["policy_number"].replace("JVM-HO", "JVM-DOC-HO")
        text = (WEEK5 / "policy_documents" / f"{name}-2026.md").read_text(encoding="utf-8")
        for value in (home["holder_name"], home["property_address"]):
            assert value in text
        assert f"${home['coverage']['dwelling']:,}" in text
        assert home["effective_date"] <= "2026-10-29" <= home["expiry_date"]


def test_the_graph_step_sends_only_the_new_records(monkeypatch):
    sent = []

    class Off:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(graph_load, "open_driver", Off)
    monkeypatch.setattr(graph_load, "load", lambda _, folder: sent.append(folder) or 5)
    assert storm_week5.graph() == 5
    assert sent == [WEEK5 / "records"]


def test_each_new_guideline_says_who_may_read_it():
    for name in ("JVM-GUIDE-BATCHES-E1", "JVM-GUIDE-FILES-E1"):
        text = (GUIDELINES / f"{name}.md").read_text(encoding="utf-8")
        assert "**Who may read it:**" in text
        assert "**Policy number:** None" in text


def test_nothing_in_the_new_records_names_a_person_or_a_contractor():
    records = rows_of(WEEK5 / "records")
    columns = {name for table in records.values() for row in table for name in row}
    assert not columns & {"contractor", "customer", "insured", "phone", "flag"}
    names = {home["holder_name"] for home in read_set()["homes"]}
    assert not any(name in json.dumps(records) for name in names)


def test_papers_added_to_the_week_4_list_are_counted(settings):
    from scripts import storm_addon

    load(settings)
    storm_addon.load(settings)
    assert load(settings)["papers listed"] == len(read_set()["papers"])
    assert not any(load(settings).values())
