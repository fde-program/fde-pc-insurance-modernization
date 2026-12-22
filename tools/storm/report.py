# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""The adjuster's report for one storm claim: findings to approve, edit or reject.

    uv run --script tools/storm/report.py load my_claim_findings.json
    uv run --script tools/storm/report.py serve --adjuster "Eli Brooks"
    # then open http://127.0.0.1:8777/ in your browser
    uv run --script tools/storm/report.py render --claim RB-0001 --out .local/storm/RB-0001.html
    uv run --script tools/storm/report.py show --claim RB-0001

Your own steps (the evidence, fraud and policy steps you build) write typed findings here with
save_findings(). This file never calls a model; it lays out what your steps found.

Each finding has: id (stable across reruns), kind (evidence, fraud_flag or policy_note),
text, source (the photo, paper or clause it rests on) and step (the step that wrote it).

What the adjuster can do with each finding:
  * Approve it.
  * Edit it. The edit is kept as an overlay keyed by the finding's id. When the step runs
    again and writes new text for that id, the adjuster's edit still wins; the step's newer
    text is shown under it for reference.
  * Reject it with a reason. The finding is sent back to the step that wrote it, with the
    reason, as a "return" job in the job runner's queue (key "return:<finding id>:<n>").
    That happens at most twice per finding. A third rejection stays with the adjuster: the
    finding is marked rejected and nothing is sent back.

Decisions are stored in .local/storm/storm.sqlite, apart from the app's database. A decision
here is about a finding. It does not change the claim's state; only the adjuster does that,
in the app. Nothing here can reach the customer: there is no mail, no message and no network
call, and `serve` listens on 127.0.0.1 only.

Every finding, timeline line and source is treated as untrusted text and escaped.
"""

from __future__ import annotations

import argparse
import html
import json
import secrets
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import (  # noqa: E402
    MASKED_DIR,
    ORIGINALS_DIR,
    PHOTO_SUFFIXES,
    STORM_DB,
    NotAllowedForAgent,
    adjuster_photo,
    agent_photo,
    load_agent_inputs,
    open_storm_db,
)

DEFAULT_DB = STORM_DB
KINDS = ("evidence", "fraud_flag", "policy_note")
KIND_LABELS = {"evidence": "Evidence", "fraud_flag": "Possible fraud", "policy_note": "Policy"}
MAX_RETURNS = 2
HOST = "127.0.0.1"
DEFAULT_PORT = 8777

SCHEMA = """
CREATE TABLE IF NOT EXISTS storm_findings (
    claim           TEXT NOT NULL,
    id              TEXT NOT NULL,
    kind            TEXT NOT NULL,
    step            TEXT NOT NULL,
    text            TEXT NOT NULL,
    source          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    returns         INTEGER NOT NULL DEFAULT 0,
    changed_note    TEXT,
    written_at      TEXT NOT NULL,
    PRIMARY KEY (claim, id)
);
CREATE TABLE IF NOT EXISTS storm_finding_edits (
    claim       TEXT NOT NULL,
    finding_id  TEXT NOT NULL,
    text        TEXT NOT NULL,
    edited_by   TEXT NOT NULL,
    edited_at   TEXT NOT NULL,
    PRIMARY KEY (claim, finding_id)
);
CREATE TABLE IF NOT EXISTS storm_decisions (
    id           INTEGER PRIMARY KEY,
    claim        TEXT NOT NULL,
    finding_id   TEXT NOT NULL,
    action       TEXT NOT NULL,
    reason       TEXT,
    text_seen    TEXT NOT NULL,
    returned     INTEGER NOT NULL DEFAULT 0,
    job_id       INTEGER,
    decided_by   TEXT NOT NULL,
    at           TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS storm_timeline (
    id      INTEGER PRIMARY KEY,
    claim   TEXT NOT NULL,
    at      TEXT NOT NULL,
    text    TEXT NOT NULL,
    source  TEXT,
    UNIQUE (claim, at, text)
);
CREATE TABLE IF NOT EXISTS storm_report_photos (
    claim     TEXT NOT NULL,
    photo_id  TEXT NOT NULL,
    PRIMARY KEY (claim, photo_id)
);
"""

STATUS_LABELS = {
    "pending": "Needs your decision",
    "approved": "Approved",
    "edited": "Approved with your edit",
    "returned": "Sent back to its step",
    "rejected": "Rejected, kept with you",
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(db: Path | str = DEFAULT_DB):
    conn = open_storm_db(db)
    conn.executescript(SCHEMA)
    return conn


@dataclass(frozen=True)
class Finding:
    """One typed finding from one of your steps."""

    id: str
    kind: str
    text: str
    source: str
    step: str

    def __post_init__(self) -> None:
        for name in ("id", "text", "source", "step"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"a finding needs a non-empty {name}")
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {self.kind!r}")

    @classmethod
    def from_any(cls, value) -> Finding:
        if isinstance(value, Finding):
            return value
        if hasattr(value, "model_dump"):  # a Pydantic model from structured output
            value = value.model_dump()
        return cls(**{k: value[k] for k in ("id", "kind", "text", "source", "step")})


# --------------------------------------------------------------------------- writing


def save_findings(claim: str, findings, db: Path | str = DEFAULT_DB) -> dict[str, str]:
    """Store what a step found. Call it every time the step runs; ids must stay stable.

    Returns finding id -> its status after the save. Rules:
      * new id: pending.
      * sent back (returned) and the step has now answered: pending again.
      * approved, and the step's text changed: pending again, with a note.
      * edited by the adjuster: stays edited; the edit still wins.
      * rejected and kept with the adjuster: stays rejected.
    """
    conn = connect(db)
    out = {}
    try:
        conn.execute("BEGIN IMMEDIATE")
        for raw in findings:
            f = Finding.from_any(raw)
            row = conn.execute(
                "SELECT * FROM storm_findings WHERE claim = ? AND id = ?", (claim, f.id)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO storm_findings (claim, id, kind, step, text, source, written_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (claim, f.id, f.kind, f.step, f.text, f.source, _now()),
                )
                out[f.id] = "pending"
                continue
            new_status, note = row["status"], row["changed_note"]
            if row["status"] == "returned":
                new_status, note = "pending", "The step reworked this after your rejection."
            elif row["status"] == "approved" and row["text"] != f.text:
                new_status, note = "pending", "The step changed this after you approved it."
            conn.execute(
                "UPDATE storm_findings SET kind = ?, step = ?, text = ?, source = ?, status = ?,"
                " changed_note = ?, written_at = ? WHERE claim = ? AND id = ?",
                (f.kind, f.step, f.text, f.source, new_status, note, _now(), claim, f.id),
            )
            out[f.id] = new_status
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return out


def add_timeline(claim: str, entries, db: Path | str = DEFAULT_DB) -> int:
    """Timeline lines: [{"at": "2026-10-30T09:12", "text": "...", "source": "..."}].

    A line already stored (same time and text) is ignored.
    """
    conn = connect(db)
    try:
        added = 0
        for e in entries:
            cur = conn.execute(
                "INSERT OR IGNORE INTO storm_timeline (claim, at, text, source)"
                " VALUES (?, ?, ?, ?)",
                (claim, str(e["at"]), str(e["text"]), e.get("source")),
            )
            added += cur.rowcount
        return added
    finally:
        conn.close()


def add_photos(claim: str, photo_ids, db: Path | str = DEFAULT_DB) -> None:
    """Masked photo ids (or masked copy paths) to show on the claim's page."""
    conn = connect(db)
    try:
        for p in photo_ids:
            conn.execute(
                "INSERT OR IGNORE INTO storm_report_photos (claim, photo_id) VALUES (?, ?)",
                (claim, Path(str(p)).stem),
            )
    finally:
        conn.close()


# --------------------------------------------------------------------------- decisions


def _get(conn, claim: str, finding_id: str):
    row = conn.execute(
        "SELECT * FROM storm_findings WHERE claim = ? AND id = ?", (claim, finding_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"no finding {finding_id!r} on {claim}")
    return row


def _effective(conn, row) -> str:
    edit = conn.execute(
        "SELECT text FROM storm_finding_edits WHERE claim = ? AND finding_id = ?",
        (row["claim"], row["id"]),
    ).fetchone()
    return edit["text"] if edit else row["text"]


def _log(conn, claim, finding_id, action, text_seen, by, reason=None, returned=0, job_id=None):
    conn.execute(
        "INSERT INTO storm_decisions (claim, finding_id, action, reason, text_seen, returned,"
        " job_id, decided_by, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (claim, finding_id, action, reason, text_seen, returned, job_id, by, _now()),
    )


def approve(claim: str, finding_id: str, by: str = "adjuster", db: Path | str = DEFAULT_DB) -> str:
    conn = connect(db)
    try:
        row = _get(conn, claim, finding_id)
        edited = conn.execute(
            "SELECT 1 FROM storm_finding_edits WHERE claim = ? AND finding_id = ?",
            (claim, finding_id),
        ).fetchone()
        status = "edited" if edited else "approved"
        conn.execute(
            "UPDATE storm_findings SET status = ?, changed_note = NULL WHERE claim = ? AND id = ?",
            (status, claim, finding_id),
        )
        _log(conn, claim, finding_id, "approve", _effective(conn, row), by)
        return status
    finally:
        conn.close()


def edit(
    claim: str, finding_id: str, text: str, by: str = "adjuster", db: Path | str = DEFAULT_DB
) -> str:
    """Save the adjuster's own wording. It wins over anything the step writes later."""
    if not text or not text.strip():
        raise ValueError("an edit needs text")
    conn = connect(db)
    try:
        _get(conn, claim, finding_id)
        conn.execute(
            "INSERT INTO storm_finding_edits (claim, finding_id, text, edited_by, edited_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT (claim, finding_id) DO UPDATE SET"
            " text = excluded.text, edited_by = excluded.edited_by, edited_at = excluded.edited_at",
            (claim, finding_id, text.strip(), by, _now()),
        )
        conn.execute(
            "UPDATE storm_findings SET status = 'edited', changed_note = NULL"
            " WHERE claim = ? AND id = ?",
            (claim, finding_id),
        )
        _log(conn, claim, finding_id, "edit", text.strip(), by)
        return "edited"
    finally:
        conn.close()


def reject(
    claim: str, finding_id: str, reason: str, by: str = "adjuster", db: Path | str = DEFAULT_DB
) -> dict:
    """Reject with a reason. Sent back to its step at most twice; after that it stays here.

    Returns {"status", "returned" (0, 1 or 2: which return this was), "job_id"}.
    """
    if not reason or not reason.strip():
        raise ValueError("a rejection needs a reason the step can act on")
    from job_runner import enqueue, return_key  # the same SQLite file holds the queue

    reason = reason.strip()
    conn = connect(db)
    try:
        row = _get(conn, claim, finding_id)
        text_seen = _effective(conn, row)
        if row["returns"] >= MAX_RETURNS:
            conn.execute(
                "UPDATE storm_findings SET status = 'rejected' WHERE claim = ? AND id = ?",
                (claim, finding_id),
            )
            _log(conn, claim, finding_id, "reject", text_seen, by, reason)
            return {"status": "rejected", "returned": 0, "job_id": None}
        number = row["returns"] + 1
        payload = {
            "finding_id": finding_id,
            "step": row["step"],
            "kind": row["kind"],
            "reason": reason,
            "text": text_seen,
            "source": row["source"],
            "return_number": number,
        }
        job_id = enqueue(claim, "return", return_key(finding_id, number), payload, db)
        conn.execute(
            "UPDATE storm_findings SET status = 'returned', returns = ? WHERE claim = ? AND id = ?",
            (number, claim, finding_id),
        )
        _log(conn, claim, finding_id, "reject", text_seen, by, reason, number, job_id)
        return {"status": "returned", "returned": number, "job_id": job_id}
    finally:
        conn.close()


# --------------------------------------------------------------------------- reading


def claim_view(claim: str, db: Path | str = DEFAULT_DB) -> dict:
    """Everything the page shows, as plain data."""
    conn = connect(db)
    try:
        findings = []
        for row in conn.execute(
            "SELECT * FROM storm_findings WHERE claim = ? ORDER BY"
            " CASE kind WHEN 'fraud_flag' THEN 0 WHEN 'evidence' THEN 1 ELSE 2 END, id",
            (claim,),
        ):
            edit_row = conn.execute(
                "SELECT text, edited_by, edited_at FROM storm_finding_edits"
                " WHERE claim = ? AND finding_id = ?",
                (claim, row["id"]),
            ).fetchone()
            history = [
                dict(d)
                for d in conn.execute(
                    "SELECT action, reason, returned, decided_by, at FROM storm_decisions"
                    " WHERE claim = ? AND finding_id = ? ORDER BY id",
                    (claim, row["id"]),
                )
            ]
            findings.append(
                {
                    **{
                        k: row[k]
                        for k in (
                            "id",
                            "kind",
                            "step",
                            "source",
                            "status",
                            "returns",
                            "changed_note",
                        )
                    },
                    "text": edit_row["text"] if edit_row else row["text"],
                    "step_text": row["text"],
                    "edited": dict(edit_row) if edit_row else None,
                    "history": history,
                }
            )
        timeline = [
            dict(r)
            for r in conn.execute(
                "SELECT at, text, source FROM storm_timeline WHERE claim = ? ORDER BY at, id",
                (claim,),
            )
        ]
        photos = [
            r["photo_id"]
            for r in conn.execute(
                "SELECT photo_id FROM storm_report_photos WHERE claim = ? ORDER BY photo_id",
                (claim,),
            )
        ]
        return {"claim": claim, "findings": findings, "timeline": timeline, "photos": photos}
    finally:
        conn.close()


def claims(db: Path | str = DEFAULT_DB) -> list[dict]:
    conn = connect(db)
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT claim, COUNT(*) AS findings,"
                " SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending"
                " FROM storm_findings GROUP BY claim ORDER BY claim"
            )
        ]
    finally:
        conn.close()


# --------------------------------------------------------------------------- the page

CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
       color: #1b1f24; background: #ffffff; }
a { color: #0b4f9c; }
a:focus-visible, button:focus-visible, textarea:focus-visible, summary:focus-visible {
  outline: 3px solid #0b4f9c; outline-offset: 2px; }
.skip { position: absolute; left: -999px; }
.skip:focus { left: 8px; top: 8px; background: #fff; padding: 4px 8px; }
main { max-width: 60rem; margin: 0 auto; padding: 1.5rem 1rem 4rem; }
h1 { font-size: 1.6rem; margin: 0 0 .25rem; }
h2 { font-size: 1.2rem; margin: 2rem 0 .75rem; border-bottom: 1px solid #c9cfd6; }
h3 { font-size: 1rem; margin: 0; }
.note { color: #3d4650; margin: 0 0 1rem; }
.finding { border: 1px solid #c9cfd6; border-radius: 6px; padding: 1rem; margin: 0 0 1rem; }
.meta { color: #3d4650; font-size: .9rem; margin: .25rem 0 .5rem; }
.status { display: inline-block; border: 1px solid #3d4650; border-radius: 4px;
          padding: 0 .4rem; font-size: .85rem; font-weight: 600; }
.status-pending { background: #fff4d6; }
.status-approved, .status-edited { background: #e3f4e8; }
.status-returned { background: #e8eefb; }
.status-rejected { background: #fbe9e9; }
.text { white-space: pre-wrap; margin: .5rem 0; }
.changed { background: #fff4d6; padding: .25rem .5rem; border-radius: 4px; }
form { margin: .5rem 0 0; }
label { display: block; font-weight: 600; margin: .5rem 0 .25rem; }
textarea { width: 100%; min-height: 4rem; font: inherit; padding: .4rem;
           border: 1px solid #5b6672; border-radius: 4px; }
button { font: inherit; padding: .35rem .9rem; border: 1px solid #1b1f24; border-radius: 4px;
         background: #f3f5f7; color: #1b1f24; cursor: pointer; margin-top: .4rem; }
button.primary { background: #0b4f9c; border-color: #0b4f9c; color: #ffffff; }
.actions { display: grid; gap: .75rem;
           grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); }
.photos { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fill, minmax(14rem, 1fr));
          list-style: none; padding: 0; }
.photos img { width: 100%; height: auto; border: 1px solid #c9cfd6; }
ol.timeline { padding-left: 1.25rem; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; border-bottom: 1px solid #c9cfd6; padding: .4rem; }
"""


def _e(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _finding_html(claim: str, f: dict, token: str | None) -> str:
    anchor = "f-" + quote(f["id"], safe="")
    action_url = f"/claim/{quote(claim, safe='')}/finding/{quote(f['id'], safe='')}"
    parts = [
        f'<article class="finding" id="{_e(anchor)}" aria-labelledby="{_e(anchor)}-h">',
        f'<h3 id="{_e(anchor)}-h">{_e(KIND_LABELS.get(f["kind"], f["kind"]))}: {_e(f["id"])}</h3>',
        f'<p class="meta">From step <strong>{_e(f["step"])}</strong>, source '
        f"<strong>{_e(f['source'])}</strong>. "
        f'<span class="status status-{_e(f["status"])}">'
        f"{_e(STATUS_LABELS.get(f['status'], f['status']))}</span>"
        f" Sent back {f['returns']} of {MAX_RETURNS} times.</p>",
    ]
    if f["changed_note"]:
        parts.append(f'<p class="changed">{_e(f["changed_note"])}</p>')
    parts.append(f'<p class="text">{_e(f["text"])}</p>')
    if f["edited"]:
        parts.append(
            f"<details><summary>Your edit ({_e(f['edited']['edited_by'])}, "
            f"{_e(f['edited']['edited_at'])}). Show the step's latest text.</summary>"
            f'<p class="text">{_e(f["step_text"])}</p></details>'
        )
    if f["history"]:
        rows = "".join(
            f"<li>{_e(h['at'])}: {_e(h['action'])} by {_e(h['decided_by'])}"
            + (f", reason: {_e(h['reason'])}" if h["reason"] else "")
            + (f" (sent back, return {h['returned']})" if h["returned"] else "")
            + "</li>"
            for h in f["history"]
        )
        parts.append(f"<details><summary>Decision history</summary><ul>{rows}</ul></details>")
    if token is not None:
        hidden = f'<input type="hidden" name="token" value="{_e(token)}">'
        fid = _e(anchor)
        reject_help = (
            f"It goes back to step {f['step']} with your reason."
            if f["returns"] < MAX_RETURNS
            else "It has been sent back twice already, so it stays with you as rejected."
        )
        parts.append(
            '<div class="actions">'
            f'<form method="post" action="{_e(action_url)}">{hidden}'
            '<input type="hidden" name="action" value="approve">'
            f'<button class="primary" type="submit" aria-describedby="{fid}-h">Approve</button>'
            "</form>"
            f'<form method="post" action="{_e(action_url)}">{hidden}'
            '<input type="hidden" name="action" value="edit">'
            f'<label for="{fid}-edit">Edit the wording</label>'
            f'<textarea id="{fid}-edit" name="text" required>{_e(f["text"])}</textarea>'
            '<button type="submit">Save edit</button></form>'
            f'<form method="post" action="{_e(action_url)}">{hidden}'
            '<input type="hidden" name="action" value="reject">'
            f'<label for="{fid}-reason">Reason for rejecting</label>'
            f'<textarea id="{fid}-reason" name="reason" required '
            f'aria-describedby="{fid}-reason-help"></textarea>'
            f'<p class="meta" id="{fid}-reason-help">{_e(reject_help)}</p>'
            '<button type="submit">Reject</button></form>'
            "</div>"
        )
    parts.append("</article>")
    return "".join(parts)


def _server_masked_url(photo_id: str) -> str:
    return "/masked/" + quote(photo_id, safe="")


def _server_original_url(photo_id: str) -> str:
    return "/original/" + quote(photo_id, safe="")


def render_page(
    view: dict,
    token: str | None = None,
    nonce: str | None = None,
    masked_url=_server_masked_url,
    original_url=_server_original_url,
) -> str:
    """The claim's page. With a token it has working forms (for `serve`); without, read-only.

    masked_url / original_url turn a photo id into a link; original_url may return None.
    """
    claim = view["claim"]
    nonce_attr = f' nonce="{_e(nonce)}"' if nonce else ""
    pending = sum(1 for f in view["findings"] if f["status"] == "pending")
    sections = []
    for kind in ("fraud_flag", "evidence", "policy_note"):
        items = [f for f in view["findings"] if f["kind"] == kind]
        title = {"fraud_flag": "Possible fraud", "evidence": "Evidence", "policy_note": "Policy"}[
            kind
        ]
        body = "".join(_finding_html(claim, f, token) for f in items) or "<p>None.</p>"
        sections.append(
            f'<section aria-labelledby="s-{kind}"><h2 id="s-{kind}">{title}'
            f" ({len(items)})</h2>{body}</section>"
        )
    photo_items = ""
    for p in view["photos"]:
        original = original_url(p)
        link = (
            f' <a href="{_e(original)}">Open the original (adjuster only)</a>'
            if original
            else " No original found."
        )
        photo_items += (
            f'<li><figure><img src="{_e(masked_url(p))}"'
            f' alt="Masked copy of photo {_e(p)}" loading="lazy">'
            f"<figcaption>{_e(p)}, masked copy.{link}</figcaption></figure></li>"
        )
    timeline = "".join(
        f"<li><strong>{_e(t['at'])}</strong>: {_e(t['text'])}"
        + (f' <span class="meta">({_e(t["source"])})</span>' if t["source"] else "")
        + "</li>"
        for t in view["timeline"]
    )
    mode = (
        ""
        if token is not None
        else '<p class="note">Read-only copy. Run <code>report.py serve</code> to decide.</p>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Claim {_e(claim)}: adjuster report</title>
<style{nonce_attr}>{CSS}</style>
</head>
<body>
<a class="skip" href="#main">Skip to the findings</a>
<main id="main">
<h1>Claim {_e(claim)}</h1>
<p class="note">{pending} finding(s) need your decision. Findings come from automated steps
and are suggestions for you. Only you change the claim's state, in the Loss Desk app.
Nothing on this page reaches the customer.</p>
{mode}
{"".join(sections)}
<section aria-labelledby="s-photos"><h2 id="s-photos">Photos ({len(view["photos"])})</h2>
{f'<ul class="photos">{photo_items}</ul>' if photo_items else "<p>None.</p>"}</section>
<section aria-labelledby="s-timeline"><h2 id="s-timeline">Timeline</h2>
{f'<ol class="timeline">{timeline}</ol>' if timeline else "<p>None.</p>"}</section>
</main>
</body>
</html>
"""


def render_index(rows: list[dict], nonce: str) -> str:
    body = "".join(
        f'<tr><td><a href="/claim/{_e(quote(r["claim"], safe=""))}">{_e(r["claim"])}</a></td>'
        f"<td>{r['findings']}</td><td>{r['pending']}</td></tr>"
        for r in rows
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Storm claims: adjuster reports</title><style nonce="{_e(nonce)}">{CSS}</style></head>
<body><main id="main"><h1>Storm claims</h1>
<table><caption class="note">Claims with findings from your steps</caption>
<thead><tr><th scope="col">Claim</th><th scope="col">Findings</th>
<th scope="col">Need a decision</th></tr></thead>
<tbody>{body or '<tr><td colspan="3">No findings yet.</td></tr>'}</tbody></table>
</main></body></html>
"""


# --------------------------------------------------------------------------- local server


def _listed_masked(requested: str, masked_dir: Path):
    """A masked copy by id, matched against agent_inputs.json; the URL never builds a path."""
    for photo_id in load_agent_inputs(masked_dir):
        if photo_id == requested:
            return agent_photo(photo_id, masked_dir)
    raise FileNotFoundError(requested)


def _listed_original(requested: str, originals_dir: Path) -> Path:
    """An original by id, matched against the folder's own listing."""
    if Path(originals_dir).is_dir():
        for entry in sorted(Path(originals_dir).iterdir()):
            if entry.stem == requested and entry.suffix.lower() in PHOTO_SUFFIXES:
                return adjuster_photo(entry.stem, originals_dir)
    raise FileNotFoundError(requested)


def _stored_ref(claim: str, finding_id: str, db: Path) -> tuple[str, str]:
    """The claim and finding id as stored, for the redirect after a decision."""
    conn = connect(db)
    try:
        row = _get(conn, claim, finding_id)
        return row["claim"], row["id"]
    finally:
        conn.close()


def make_handler(
    db: Path,
    adjuster: str,
    token: str,
    masked_dir: Path = MASKED_DIR,
    originals_dir: Path = ORIGINALS_DIR,
):
    class Handler(BaseHTTPRequestHandler):
        server_version = "storm-report"
        sys_version = ""

        def log_message(self, fmt, *args) -> None:  # keep finding text out of the console
            first = urlsplit(self.path).path.strip("/").split("/")[0] or "index"
            sys.stderr.write(f"{self.command} /{first}\n")

        def _headers_ok(self) -> bool:
            port = self.server.server_address[1]
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self._send(HTTPStatus.FORBIDDEN, b"wrong host", "text/plain")
                return False
            return True

        def _send(self, code, body: bytes, ctype: str, nonce: str | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            style = f"'nonce-{nonce}'" if nonce else "'none'"
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'none'; img-src 'self'; style-src {style}; form-action 'self';"
                " frame-ancestors 'none'; base-uri 'none'",
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if not self._headers_ok():
                return
            parts = [unquote(p) for p in urlsplit(self.path).path.split("/") if p]
            nonce = secrets.token_urlsafe(16)
            try:
                if not parts:
                    page = render_index(claims(db), nonce)
                    return self._send(
                        HTTPStatus.OK, page.encode(), "text/html; charset=utf-8", nonce
                    )
                if parts[0] == "claim" and len(parts) == 2:
                    page = render_page(claim_view(parts[1], db), token, nonce)
                    return self._send(
                        HTTPStatus.OK, page.encode(), "text/html; charset=utf-8", nonce
                    )
                if parts[0] == "masked" and len(parts) == 2:
                    photo = _listed_masked(parts[1], masked_dir)
                    return self._send(HTTPStatus.OK, photo.data, photo.media_type)
                if parts[0] == "original" and len(parts) == 2:
                    path = _listed_original(parts[1], originals_dir)
                    ctype = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
                    return self._send(HTTPStatus.OK, path.read_bytes(), ctype)
            except (FileNotFoundError, NotAllowedForAgent, ValueError):
                pass
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            if not self._headers_ok():
                return
            parts = [unquote(p) for p in urlsplit(self.path).path.split("/") if p]
            if len(parts) != 4 or parts[0] != "claim" or parts[2] != "finding":
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64_000:
                return self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"too large", "text/plain")
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8")).items()}
            if not secrets.compare_digest(form.get("token", ""), token):
                return self._send(HTTPStatus.FORBIDDEN, b"stale page: reload it", "text/plain")
            claim, finding_id = parts[1], parts[3]
            try:
                action = form.get("action")
                if action == "approve":
                    approve(claim, finding_id, adjuster, db)
                elif action == "edit":
                    edit(claim, finding_id, form.get("text", ""), adjuster, db)
                elif action == "reject":
                    reject(claim, finding_id, form.get("reason", ""), adjuster, db)
                else:
                    raise ValueError("unknown action")
            except (KeyError, ValueError) as exc:
                return self._send(HTTPStatus.BAD_REQUEST, str(exc).encode(), "text/plain")
            stored_claim, stored_id = _stored_ref(claim, finding_id, db)
            self.send_response(HTTPStatus.SEE_OTHER)
            where = f"/claim/{quote(stored_claim, safe='')}#f-{quote(stored_id, safe='')}"
            self.send_header("Location", where)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Handler


def serve(
    db: Path = DEFAULT_DB,
    port: int = DEFAULT_PORT,
    adjuster: str = "adjuster",
    masked_dir: Path = MASKED_DIR,
    originals_dir: Path = ORIGINALS_DIR,
) -> HTTPServer:
    """A server on 127.0.0.1 only. Call .serve_forever() on the result."""
    connect(db).close()
    token = secrets.token_urlsafe(24)
    return HTTPServer(
        (HOST, port), make_handler(Path(db), adjuster, token, masked_dir, originals_dir)
    )


# --------------------------------------------------------------------------- command line


def load_file(path: Path, db: Path = DEFAULT_DB) -> dict:
    """A JSON file: {"claim": "...", "findings": [...], "timeline": [...], "photos": [...]}."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    claim = data["claim"]
    statuses = save_findings(claim, data.get("findings", []), db)
    added = add_timeline(claim, data.get("timeline", []), db)
    add_photos(claim, data.get("photos", []), db)
    return {"claim": claim, "findings": statuses, "timeline_added": added}


def _file_original_url(photo_id: str, originals_dir: Path = ORIGINALS_DIR) -> str | None:
    try:
        return adjuster_photo(photo_id, originals_dir).as_uri()
    except (FileNotFoundError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The adjuster's report for storm claims.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="storm SQLite file")
    sub = parser.add_subparsers(dest="command", required=True)
    ld = sub.add_parser("load", help="store findings, timeline and photos from a JSON file")
    ld.add_argument("file", type=Path)
    sv = sub.add_parser("serve", help="open the report at http://127.0.0.1:PORT/")
    sv.add_argument("--port", type=int, default=DEFAULT_PORT)
    sv.add_argument("--adjuster", default="adjuster", help="name recorded with each decision")
    sv.add_argument("--masked", type=Path, default=MASKED_DIR, help="masked copies folder")
    sv.add_argument("--originals", type=Path, default=ORIGINALS_DIR, help="originals folder")
    rd = sub.add_parser("render", help="write a read-only HTML copy of one claim's page")
    rd.add_argument("--claim", required=True)
    rd.add_argument("--out", type=Path, required=True)
    rd.add_argument("--masked", type=Path, default=MASKED_DIR, help="masked copies folder")
    rd.add_argument("--originals", type=Path, default=ORIGINALS_DIR, help="originals folder")
    sh = sub.add_parser("show", help="print one claim's findings and decisions as JSON")
    sh.add_argument("--claim", required=True)
    args = parser.parse_args(argv)

    if args.command == "load":
        print(json.dumps(load_file(args.file, args.db), indent=1))
    elif args.command == "serve":
        server = serve(args.db, args.port, args.adjuster, args.masked, args.originals)
        print(f"Adjuster report at http://{HOST}:{server.server_address[1]}/ (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    elif args.command == "render":
        args.out.parent.mkdir(parents=True, exist_ok=True)
        page = render_page(
            claim_view(args.claim, args.db),
            token=None,
            masked_url=lambda p: (args.masked / f"{p}.jpg").resolve().as_uri(),
            original_url=lambda p: _file_original_url(p, args.originals),
        )
        args.out.write_text(page, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(json.dumps(claim_view(args.claim, args.db), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
