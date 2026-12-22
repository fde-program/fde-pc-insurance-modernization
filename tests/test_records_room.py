from __future__ import annotations

import csv

import pytest

from scripts import graph_load, records_bulk
from scripts.records_bulk import SOURCE


def rows_of(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@pytest.mark.parametrize("full", [False, True])
def test_every_link_in_the_records_room_leads_somewhere(tmp_path, full):
    folder = SOURCE
    if full:
        records_bulk.write(500, tmp_path / "records")
        folder = tmp_path / "records"
    rows = {path.stem: rows_of(path) for path in folder.glob("*.csv")}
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
        ("decision_follows", "decision", "decisions", "decision"),
        ("decision_follows", "follows", "decisions", "decision"),
        ("storm_cites", "decision", "decisions", "decision"),
        ("pages", "document_id", "documents", "document_id"),
        ("page_mentions", "page_id", "pages", "page_id"),
        ("batch_made_from", "batch_id", "batches", "batch_id"),
        ("batch_made_from", "made_from", "batches", "batch_id"),
        ("notice_names", "batch_id", "batches", "batch_id"),
    ]
    for table, field, target, key in links:
        assert ids(table, field) - {""} <= ids(target, key), (table, field)
    assert ids("work", "batch_id") - ids("batches", "batch_id") == {"", "000000"}
    columns = {name for table in rows.values() for name in table[0]}
    assert not columns & {"contractor", "customer", "insured", "phone", "flag"}


def test_the_full_records_room_is_the_same_every_time(tmp_path):
    first = records_bulk.write(500, tmp_path / "a" / "records")
    assert first == records_bulk.write(500, tmp_path / "b" / "records")
    assert first == records_bulk.write(500, tmp_path / "b" / "records")
    assert records_bulk.write(records_bulk.HOMES, tmp_path / "c")[1] == records_bulk.EXPECTED


def test_the_full_records_room_never_replaces_a_folder_it_did_not_make(tmp_path):
    mine = tmp_path / "records" / "mine.csv"
    mine.parent.mkdir()
    mine.write_text("keep")
    with pytest.raises(SystemExit):
        records_bulk.write(500, mine.parent)
    assert mine.read_text() == "keep"


def test_the_loader_knows_every_table_or_leaves_it_to_you():
    named = {table for table, *_ in graph_load.NODES} | {table for table, *_ in graph_load.LINKS}
    assert named | set(graph_load.YOURS) == {path.stem for path in SOURCE.glob("*.csv")}


def test_the_contractor_list_uses_places_and_parts_that_exist():
    network = SOURCE.parent / "network"
    names = {
        table: {row[column] for row in rows_of(folder / f"{table}.csv")}
        for folder, table, column in (
            (SOURCE, "places", "place"),
            (SOURCE, "parts", "part"),
            (network, "firms", "firm"),
            (network, "trades", "trade"),
            (network, "approvals", "approval"),
        )
    }
    for table, column, target in (
        ("firm_areas", "firm", "firms"),
        ("firm_areas", "place", "places"),
        ("trade_repairs", "trade", "trades"),
        ("trade_repairs", "part", "parts"),
        ("approvals", "firm", "firms"),
        ("approvals", "trade", "trades"),
        ("approval_pauses", "approval", "approvals"),
    ):
        assert {row[column] for row in rows_of(network / f"{table}.csv")} <= names[target], table
    jobs = rows_of(SOURCE.parent / "work_records.csv")
    firms = {row["name"] for row in rows_of(network / "firms.csv")}
    assert not firms & {row["contractor"] for row in jobs}
