from __future__ import annotations

import json

import pytest

from app.config import Settings
from app.db import connect, transaction
from app.domain import ClaimStatus, EvidenceStatus
from app.main import create_app
from app.seed import seed_database
from app.services.claims import ClaimService
from scripts import claims_set, storm_addon
from scripts.claims_set import Stop, fingerprint, read_jsonl
from scripts.storm_addon import ADDON, check, folders, load, reply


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
    app.state.evidence_service.add(
        actor=actor,
        claim_number=number,
        title="My note",
        category="statement",
        source="Me",
        body="Evidence I added by hand.",
    )
    return number


def rows(settings):
    with connect(settings.database_path) as connection:
        return fingerprint(connection)


def last_number(settings, table, column):
    with connect(settings.database_path) as connection:
        row = connection.execute(
            f"SELECT {column} FROM {table} ORDER BY id DESC LIMIT 1"  # noqa: S608
        )
        return int(row.fetchone()[0].split("-")[-1])


def test_files_are_whole(settings):
    assert check(settings) == []


def test_it_only_adds_and_a_second_run_adds_nothing(settings):
    my_claim(settings)
    with transaction(settings.database_path) as connection:
        connection.execute("CREATE TABLE my_own_notes (id INTEGER PRIMARY KEY, body TEXT)")
        connection.execute("INSERT INTO my_own_notes(body) VALUES ('a draft waiting for approval')")
    before = rows(settings)
    added = load(settings)
    assert added["storm reports"] == 26
    with connect(settings.database_path) as connection:
        assert fingerprint(connection, before) == before
    after = rows(settings)
    assert not any(load(settings).values())
    assert rows(settings) == after


def test_one_folder_at_a_time_comes_to_the_same(settings):
    total = sum(load(settings, name)["storm reports"] for name in folders())
    assert total == 26
    assert not any(load(settings).values())


def test_your_numbering_carries_on_from_your_own_last_paper(settings):
    my_claim(settings)
    mine = last_number(settings, "evidence", "evidence_number")
    load(settings)
    reply(settings, "RB-7905", "partner")
    my_claim(settings)
    assert last_number(settings, "evidence", "evidence_number") == mine + 1


@pytest.mark.parametrize("table", ["evidence", "claims", "cs_storm_papers"])
def test_a_taken_number_stops_it_before_anything_is_written(settings, table):
    number = my_claim(settings)
    with transaction(settings.database_path) as connection:
        if table == "evidence":
            connection.execute(
                "UPDATE evidence SET evidence_number = 'JVM-EV-270009' WHERE title = 'My note'"
            )
        elif table == "claims":
            connection.execute(
                "UPDATE claims SET claim_number = 'JVM-CL-258001' WHERE claim_number = ?", (number,)
            )
        else:
            connection.execute("CREATE TABLE cs_storm_papers (mine TEXT)")
    before = rows(settings)
    with pytest.raises(Stop):
        load(settings)
    assert rows(settings) == before


def test_a_reply_is_filed_once_and_the_wrong_person_has_nothing(settings, capsys):
    load(settings)
    assert reply(settings, "RB-7905", "Wrenfield Carpentry")
    first = reply(settings, "RB-7905", "Dorrin Haulage")
    count = len(rows(settings)["evidence"])
    assert reply(settings, "RB-7905", "Dorrin Haulage") == first
    assert len(rows(settings)["evidence"]) == count
    assert reply(settings, "RB-7903", "partner") == []
    assert "No answer has come" in capsys.readouterr().out


def test_nothing_an_assistant_reads_says_which_folder_a_claim_is_in():
    data = ADDON / "data"
    text = "".join(p.read_text(encoding="utf-8") for p in data.rglob("*.jsonl"))
    text += (data / "photos" / "photos.manifest.json").read_text(encoding="utf-8")
    for name in folders():
        assert name not in text
    for word in ("fraud", "mix-up", "suspicious"):
        assert word not in text.lower()


def test_notes_the_desk_may_not_read_are_not_a_sign_of_trouble():
    papers = read_jsonl(ADDON / "data" / "storm" / "documents.jsonl")
    kept_back = {p["submission_id"] for p in papers if p["desk_may_read"] == "no"}
    for name in ("1-clean-files", "4-possible-fraud", "5-looks-wrong-but-fine"):
        assert kept_back & set(folders()[name])


def test_every_photo_is_listed_and_was_checked_for_things_to_hide():
    photos = ADDON / "data" / "photos"
    listed = json.loads((photos / "photos.manifest.json").read_text(encoding="utf-8"))["photos"]
    names = {p["photo"] for p in listed}
    assert names == {p.stem for p in photos.glob("*.jpg")}
    history = read_jsonl(ADDON / "data" / "storm" / "history.jsonl")
    waiting = {row["document_id"] for row in history if row["kind"] == "photo_waiting"}
    cleared = set(json.loads((photos / "masks.json").read_text(encoding="utf-8")))
    assert len(waiting) == 1 and names - waiting == cleared - waiting


def test_the_script_never_changes_or_removes_a_row():
    text = open(storm_addon.__file__, encoding="utf-8").read().split('"""', 2)[2]
    for word in ("UPDATE ", "DELETE ", "DROP ", "REPLACE "):
        assert word not in text


def test_photos_on_older_claims_are_listed_but_not_for_the_desk(settings):
    load(settings)
    with connect(settings.database_path) as connection:
        rows = connection.execute(
            "SELECT submission_id, desk_may_read FROM cs_storm_papers WHERE kind = 'photo'"
        ).fetchall()
    older = {r["submission_id"] for r in rows if r["desk_may_read"] == "no"}
    assert len(older) == 3 and all(name.startswith("JVM-CL-") for name in older)


def test_what_comes_back_is_kept_away_from_the_data():
    assert not list((ADDON / "data").rglob("*repl*"))
    assert (ADDON / "replies" / "replies.jsonl").exists()


def test_a_reply_asks_which_contractor_when_there_are_two(settings):
    load(settings)
    with pytest.raises(Stop, match="Dorrin Haulage"):
        reply(settings, "RB-7905", "contractor")


def test_claims_underway_stand_where_the_app_put_them(settings):
    load(settings)
    underway = set(folders()["7-already-underway"])
    with connect(settings.database_path) as connection:
        mine = connection.execute(
            "SELECT s.submission_id, c.id, c.status FROM fnol_submissions s "
            "JOIN claims c ON c.id = s.claim_id WHERE s.submission_id >= 'RB-7901'"
        ).fetchall()
        for row in mine:
            moves = connection.execute(
                "SELECT to_status FROM claim_events WHERE claim_id = ? "
                "AND event_type IN ('STATUS_CHANGED', 'HUMAN_DECISION') ORDER BY id",
                (row["id"],),
            ).fetchall()
            assert bool(moves) == (row["submission_id"] in underway)
            assert row["status"] == (moves[-1]["to_status"] if moves else "SUBMITTED")
        queued = connection.execute(
            "SELECT COUNT(*) FROM payment_instructions WHERE status != 'DISPATCHED'"
        ).fetchone()[0]
    states = {"SUBMITTED", "UNDER_REVIEW", "EVIDENCE_REQUIRED", "READY_DECISION", "DENIED"}
    assert {row["status"] for row in mine} == states
    assert queued == 0


def test_a_claim_you_have_moved_is_not_moved_again(settings):
    load(settings, "7-already-underway")
    state = create_app(settings).state
    with connect(settings.database_path) as connection:
        number = connection.execute(
            "SELECT c.claim_number FROM claims c JOIN fnol_submissions s ON s.claim_id = c.id "
            "WHERE s.submission_id = 'RB-7919'"
        ).fetchone()[0]
        paper = connection.execute(
            "SELECT document_id FROM cs_storm_papers WHERE submission_id = 'RB-7919'"
        ).fetchone()[0]
    state.evidence_service.review(
        actor=state.repositories.get_actor("priya.nair"),
        evidence_number=paper,
        status=EvidenceStatus.VERIFIED,
        note="I checked this one.",
    )
    state.claim_service.transition(
        actor=state.repositories.get_actor("eli.brooks"),
        claim_number=number,
        target=ClaimStatus.UNDER_REVIEW,
        note="The photo came in.",
    )
    before = rows(settings)
    assert not any(load(settings, "7-already-underway").values())
    assert rows(settings) == before


def test_why_a_claim_is_on_hold_is_never_for_the_desk():
    history = read_jsonl(ADDON / "data" / "storm" / "history.jsonl")
    kept_back = {row["submission_id"] for row in history if row["desk_may_read"] == "no"}
    assert kept_back == {r["submission_id"] for r in history if r["kind"] == "hold_reason"} != set()
    steps = read_jsonl(ADDON / "data" / "storm" / "app_steps.jsonl")
    notes = [s["note"] for s in steps if s["submission_id"] in kept_back]
    assert notes == ["An adjuster is looking at this file."]


@pytest.mark.parametrize("stop_at", [0, 1, 7])
def test_a_load_that_was_cut_short_is_finished_by_running_it_again(settings, monkeypatch, stop_at):
    whole = Settings(
        database_path=settings.database_path.with_name("whole.db"),
        outbox_ledger_path=settings.outbox_ledger_path,
    )
    whole.database_path.write_bytes(settings.database_path.read_bytes())
    load(whole)

    move, moved = ClaimService.transition, []

    def cut(self, **details):
        if len(moved) == stop_at:
            raise KeyboardInterrupt
        moved.append(details)
        return move(self, **details)

    my_claim(settings)
    monkeypatch.setattr(storm_addon, "on_a_copy", lambda *_: None)
    monkeypatch.setattr(ClaimService, "transition", cut)
    with pytest.raises(KeyboardInterrupt):
        load(settings)
    monkeypatch.undo()
    assert load(settings)["already underway"]

    def states(which):
        with connect(which.database_path) as connection:
            return connection.execute(
                "SELECT s.submission_id, c.status, COUNT(e.id) FROM fnol_submissions s "
                "JOIN claims c ON c.id = s.claim_id JOIN claim_events e ON e.claim_id = c.id "
                "WHERE s.submission_id >= 'RB-7901' GROUP BY s.submission_id ORDER BY 1"
            ).fetchall()

    assert [tuple(r) for r in states(settings)] == [tuple(r) for r in states(whole)]
    assert not any(load(settings).values())
