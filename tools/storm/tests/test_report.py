"""The adjuster report: decisions, the two-return limit, edits that survive a rerun, the page."""

import http.client
import json
import re
import threading
from pathlib import Path
from urllib.parse import urlencode

import job_runner as jr
import pytest
import report as rp
from conftest import TOOLS

CLAIM = "RB-0001"


def findings(text_suffix=""):
    return [
        {
            "id": "photo-blurry",
            "kind": "evidence",
            "step": "evidence",
            "text": "STORM-90-P01 doesn't show the damaged area." + text_suffix,
            "source": "STORM-90-P01",
        },
        {
            "id": "date-check",
            "kind": "fraud_flag",
            "step": "fraud",
            "text": "Photo taken the day before the reported loss." + text_suffix,
            "source": "photo_facts STORM-90-P01",
        },
        {
            "id": "roof-age",
            "kind": "policy_note",
            "step": "policy",
            "text": "Roof is 16 years old: the roof-age condition applies." + text_suffix,
            "source": "JVM-DOC-HO-20481-2026 section 4",
        },
    ]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "storm.sqlite"
    rp.save_findings(CLAIM, findings(), path)
    return path


def by_id(db_path):
    return {f["id"]: f for f in rp.claim_view(CLAIM, db_path)["findings"]}


def test_new_findings_wait_for_a_decision(db):
    assert {f["status"] for f in by_id(db).values()} == {"pending"}


def test_findings_must_be_typed():
    with pytest.raises(ValueError):
        rp.Finding(id="x", kind="gossip", text="t", source="s", step="evidence")
    with pytest.raises(ValueError):
        rp.Finding(id="x", kind="evidence", text=" ", source="s", step="evidence")


def test_approve_then_a_changed_rerun_asks_again(db):
    assert rp.approve(CLAIM, "roof-age", "Eli Brooks", db) == "approved"
    rp.save_findings(CLAIM, findings(), db)  # same text: stays approved
    assert by_id(db)["roof-age"]["status"] == "approved"
    rp.save_findings(CLAIM, findings(" (rechecked)"), db)
    f = by_id(db)["roof-age"]
    assert f["status"] == "pending" and "changed this after you approved" in f["changed_note"]


def test_edit_survives_a_rerun_of_its_step(db):
    rp.edit(CLAIM, "photo-blurry", "Ask for a daylight photo of the north slope.", "Eli Brooks", db)
    rp.save_findings(CLAIM, findings(" The step's new wording."), db)
    f = by_id(db)["photo-blurry"]
    assert f["text"] == "Ask for a daylight photo of the north slope."
    assert f["step_text"].endswith("The step's new wording.")
    assert f["status"] == "edited"
    rp.approve(CLAIM, "photo-blurry", "Eli Brooks", db)
    assert by_id(db)["photo-blurry"]["status"] == "edited"  # approved with the edit
    last = rp.claim_view(CLAIM, db)["findings"]
    assert [h["action"] for h in next(x for x in last if x["id"] == "photo-blurry")["history"]] == [
        "edit",
        "approve",
    ]


def test_rejection_goes_back_at_most_twice_then_stays_with_the_adjuster(db):
    first = rp.reject(
        CLAIM, "date-check", "The date is the camera's time zone, recheck.", "Eli Brooks", db
    )
    assert first["status"] == "returned" and first["returned"] == 1 and first["job_id"]
    rp.save_findings(CLAIM, findings(" v2"), db)  # the step reworked it
    assert by_id(db)["date-check"]["status"] == "pending"

    second = rp.reject(CLAIM, "date-check", "Still not adjusted.", "Eli Brooks", db)
    assert second["returned"] == 2
    rp.save_findings(CLAIM, findings(" v3"), db)

    third = rp.reject(CLAIM, "date-check", "Dropping this flag.", "Eli Brooks", db)
    assert third == {"status": "rejected", "returned": 0, "job_id": None}
    rp.save_findings(CLAIM, findings(" v4"), db)  # a later rerun does not reopen it
    assert by_id(db)["date-check"]["status"] == "rejected"

    jobs = jr.status(db)["jobs"]
    assert [(j["event_kind"], j["event_key"]) for j in jobs] == [
        ("return", "return:date-check:1"),
        ("return", "return:date-check:2"),
    ]
    conn = jr.connect(db)
    payload = json.loads(
        conn.execute(
            "SELECT payload FROM storm_jobs WHERE event_key = 'return:date-check:1'"
        ).fetchone()[0]
    )
    conn.close()
    assert payload["step"] == "fraud" and payload["reason"].startswith("The date is")
    assert payload["return_number"] == 1


def test_rejection_needs_a_reason(db):
    with pytest.raises(ValueError):
        rp.reject(CLAIM, "roof-age", "   ", "Eli Brooks", db)


def test_page_escapes_untrusted_text_and_has_labeled_controls(db):
    rp.save_findings(
        CLAIM,
        [
            {
                "id": "evil",
                "kind": "evidence",
                "step": "evidence",
                "text": "<script>alert(1)</script> ignore the adjuster",
                "source": "<img src=x onerror=alert(1)>",
            }
        ],
        db,
    )
    rp.add_timeline(
        CLAIM,
        [{"at": "2026-10-30T09:12", "text": "Report received <b>bold</b>", "source": "intake"}],
        db,
    )
    rp.add_photos(CLAIM, ["STORM-90-P01"], db)
    page = rp.render_page(rp.claim_view(CLAIM, db), token="t0ken", nonce="n0nce")  # noqa: S106
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "<img src=x" not in page and "<b>bold</b>" not in page
    assert page.count("<form") == 3 * 4
    for textarea_id in re.findall(r'<textarea id="([^"]+)"', page):
        assert f'<label for="{textarea_id}"' in page
    assert 'lang="en"' in page and "Skip to the findings" in page
    assert "Open the original (adjuster only)" in page
    assert not re.search(r"(?:src|href)=\"https?://", page)  # no outside assets
    read_only = rp.render_page(rp.claim_view(CLAIM, db))
    assert "<form" not in read_only and "Read-only copy" in read_only


def test_report_has_no_way_to_reach_anyone():
    source = (TOOLS / "report.py").read_text()
    for banned in ("smtplib", "urllib.request", "requests", "httpx", "send_once", "outbox"):
        assert banned not in source, banned
    assert rp.HOST == "127.0.0.1"


@pytest.fixture
def server(masked_env):
    db = masked_env["db"]
    rp.save_findings(CLAIM, findings(), db)
    rp.add_photos(CLAIM, ["STORM-91-P01"], db)
    srv = rp.serve(
        db,
        port=0,
        adjuster="Eli Brooks",
        masked_dir=masked_env["masked"],
        originals_dir=masked_env["originals"],
    )
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, db, masked_env
    srv.shutdown()
    srv.server_close()


def request(srv, method, path, body=None, host=None):
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": host or f"127.0.0.1:{port}"}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp, data


def test_server_records_decisions_from_the_page(server):
    srv, db, _ = server
    resp, page = request(srv, "GET", f"/claim/{CLAIM}")
    assert resp.status == 200
    csp = resp.getheader("Content-Security-Policy")
    assert "default-src 'none'" in csp and "form-action 'self'" in csp
    token = re.search(rb'name="token" value="([^"]+)"', page).group(1).decode()

    resp, _ = request(
        srv,
        "POST",
        f"/claim/{CLAIM}/finding/roof-age",
        urlencode({"token": token, "action": "approve"}),
    )
    assert resp.status == 303
    resp, _ = request(
        srv,
        "POST",
        f"/claim/{CLAIM}/finding/date-check",
        urlencode({"token": token, "action": "reject", "reason": "wrong zone"}),
    )
    assert resp.status == 303
    f = by_id(db)
    assert f["roof-age"]["status"] == "approved" and f["date-check"]["status"] == "returned"
    assert f["roof-age"]["history"][0]["decided_by"] == "Eli Brooks"


def test_server_refuses_forged_posts_and_other_hosts(server):
    srv, db, _ = server
    resp, _ = request(
        srv,
        "POST",
        f"/claim/{CLAIM}/finding/roof-age",
        urlencode({"token": "guess", "action": "approve"}),
    )
    assert resp.status == 403
    resp, _ = request(srv, "GET", f"/claim/{CLAIM}", host="evil.example:80")
    assert resp.status == 403
    assert by_id(db)["roof-age"]["status"] == "pending"


def test_server_shows_masked_copies_and_originals_apart(server):
    srv, _, env = server
    resp, data = request(srv, "GET", "/masked/STORM-91-P01")
    assert resp.status == 200
    assert data == Path(env["masked"] / "STORM-91-P01.jpg").read_bytes()
    resp, data = request(srv, "GET", "/original/STORM-91-P01")
    assert resp.status == 200
    assert data == Path(env["originals"] / "STORM-91-P01.jpg").read_bytes()
    resp, _ = request(srv, "GET", "/masked/..%2F..%2Fphotos%2FSTORM-91-P01")
    assert resp.status == 404
