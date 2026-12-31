from __future__ import annotations

import re
from collections import Counter

import pytest

from app.claims_book import BookClash, add_book, claims, papers, policies, policy_document
from app.config import FIXTURES_DIR, Settings
from app.db import connect, transaction
from app.main import create_app
from app.seed import CLAIMS, seed_database
from scripts import claims_book, claims_set
from scripts.claims_set import fingerprint


@pytest.fixture
def settings(tmp_path):
    return Settings(database_path=tmp_path / "desk.db", outbox_ledger_path=tmp_path / "ledger.log")


@pytest.fixture
def full(settings):
    seed_database(settings.database_path, book=True)
    return settings


def test_a_new_database_has_400_open_and_1600_decided(full):
    with connect(full.database_path) as connection:
        counts = Counter(row["status"] for row in connection.execute("SELECT status FROM claims"))
    decided = counts["APPROVED"] + counts["DENIED"]
    assert (counts.total() - decided, decided) == (400, 1600)


def test_the_five_first_claims_are_untouched_and_your_next_numbers_follow_them(full):
    app = create_app(full)
    actor = app.state.repositories.get_actor("maya.chen")
    latest = [
        claim["claim_number"] for claim in app.state.repositories.dashboard()["recent_claims"]
    ]
    assert latest[:3] == ["JVM-CL-260016", "JVM-CL-260015", "JVM-CL-260014"]
    for claim in CLAIMS:
        assert (
            app.state.repositories.get_claim(claim["claim_number"])["summary"] == claim["summary"]
        )
    number = app.state.claim_service.create_claim(
        actor=actor,
        policy_number="JVM-HO-20481",
        incident_date="2026-10-29",
        loss_type="Windstorm",
        summary="A claim taken by phone after the reset.",
        location="Fence",
    )
    record = app.state.evidence_service.add(
        actor=actor,
        claim_number=number,
        title="Call note",
        category="statement",
        source="Phone",
        body="Taken over the phone after the reset.",
    )
    assert (number, record) == ("JVM-CL-260017", "JVM-EV-260044")


def test_loading_it_later_keeps_what_you_did_and_twice_adds_nothing(settings):
    seed_database(settings.database_path)
    with transaction(settings.database_path) as connection:
        connection.execute("UPDATE claims SET summary = 'mine' WHERE claim_number LIKE '%260014'")
        connection.execute("CREATE TABLE my_drafts (id INTEGER PRIMARY KEY, body TEXT)")
        connection.execute("INSERT INTO my_drafts(body) VALUES ('waiting for approval')")
        before = fingerprint(connection)
    assert claims_book.load(settings)["claims"] == len(claims())
    with connect(settings.database_path) as connection:
        assert fingerprint(connection, before) == before
    assert not any(claims_book.load(settings).values())


def test_a_number_you_used_stops_it(settings):
    seed_database(settings.database_path)
    taken = claims()[0]["claim_number"]
    with pytest.raises(BookClash), transaction(settings.database_path) as connection:
        connection.execute(
            "UPDATE claims SET claim_number = ? WHERE claim_number LIKE '%260014'", (taken,)
        )
        add_book(connection)


def test_week_4_still_fits_on_top(full):
    assert claims_set.load(full, claims_set.DEFAULT_SET)["claims"] == 100


def test_every_claim_has_a_policy_document_for_its_day():
    for claim in claims():
        text = policy_document(claim["policy_number"], claim["incident_date"])
        assert text and claim["policy_number"] in text, claim["claim_number"]


def test_the_wording_is_the_one_the_other_policy_documents_have():
    ours = next(
        policy_document(policy["policy_number"], policy["terms"][-1]["effective"])
        for policy in policies()
        if policy["kind"] == "home" and policy["state"] == "OR" and policy["status"] == "ACTIVE"
    )
    theirs = (FIXTURES_DIR / "policy_documents" / "JVM-DOC-HO-20481-2026.md").read_text("utf-8")
    wording = [
        text[text.index("## Policy wording") : text.index("### Oregon amendatory")]
        for text in (ours, theirs)
    ]
    assert wording[0] == wording[1]


def test_estimates_add_up():
    for paper in papers():
        if paper["category"] in ("estimate", "invoice"):
            body = paper["body"].replace(",", "")
            lines = [int(cost) for cost in re.findall(r"^- .+: \$(\d+)$", body, re.M)]
            assert sum(lines) == int(re.search(r"Total: \$(\d+)", body)[1]), paper


def test_two_checked_records_before_a_decision():
    checked = Counter(p["claim_number"] for p in papers() if p["status"] == "VERIFIED")
    for claim in claims():
        if claim["status"] in ("READY_DECISION", "APPROVED", "DENIED"):
            assert checked[claim["claim_number"]] >= 2, claim["claim_number"]
