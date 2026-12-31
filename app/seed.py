"""Deterministic local seed.

The seeded world is deliberately mixed-generation. Claims decided before the
2026-01 Polaris migration keep their generation-1 coverage snapshots, AS400
sentinel case references, and evidence rows that the paused checksum backfill
never reached. Decided claims are immutable and the audit trail is
append-only, so none of this history can be "cleaned up" to simplify new code.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.claims_book import add_book
from app.config import FIXTURES_DIR
from app.db import initialize, transaction

SEED_VERSION = "2026-10-31.1"
MIRROR_GENERATED_AT = "2026-10-29T02:10:00Z"

ACTORS = [
    ("maya.chen", "Maya Chen", "service_rep", "Policy service representative", "person"),
    ("eli.brooks", "Eli Brooks", "adjuster", "Claims adjuster", "person"),
    ("priya.nair", "Priya Nair", "evidence_reviewer", "Evidence reviewer", "person"),
    ("theo.martin", "Theo Martin", "technical_lead", "Technical lead", "person"),
    (
        "fnol.bridge",
        "FNOL Partner Bridge",
        "service_rep",
        "Legacy intake bridge (system)",
        "system",
    ),
]

# Policy rows mirror Polaris extract 0042 exactly; see fixtures/polaris/extract_0042.psv.
POLICIES = [
    (
        "JVM-HO-20481",
        "Avery Holloway",
        "418 Lantern Pine Road, Alder Fork, OR",
        "2026-01-01",
        "2026-12-31",
        "ACTIVE",
        {"schema_version": 2, "dwelling": 420000, "other_structures": 42000, "deductible": 2500},
    ),
    (
        "JVM-PA-18732",
        "Morgan Bell",
        "92 Quarry Lane, Bellwether, PA",
        "2026-04-15",
        "2027-04-14",
        "ACTIVE",
        {"schema_version": 2, "personal_auto_liability": 300000, "collision_deductible": 1000},
    ),
    (
        "JVM-HO-19307",
        "Riley North",
        "707 Moss Harbor Avenue, Cedar Reach, WA",
        "2025-11-20",
        "2026-11-19",
        "ACTIVE",
        {"schema_version": 2, "dwelling": 365000, "other_structures": 36500, "deductible": 1500},
    ),
    (
        "JVM-HO-17254",
        "Rowan Ellery",
        "15 Grey Saddle Court, Alder Fork, OR",
        "2024-11-01",
        "2025-10-31",
        "EXPIRED",
        {"schema_version": 2, "dwelling": 338000, "other_structures": 33800, "deductible": 1500},
    ),
]

# Pre-migration claims come first so insert order matches claim-number order.
CLAIMS = [
    {
        "claim_number": "JVM-CL-250871",
        "policy": "JVM-HO-17254",
        "incident_date": "2025-07-19",
        "loss_type": "Hail",
        "summary": "Hail broke the south-facing skylight and bruised two shingle courses.",
        "location": "Primary dwelling roof",
        "status": "APPROVED",
        "assigned": "eli.brooks",
        "created_by": "maya.chen",
        "created_at": "2025-07-19T18:40:00Z",
        "legacy_case_ref": "AS400-771203",
        "snapshot": {
            "schemaVersion": 1,
            "covLines": [{"cd": "DWEL", "lim": 33800000}, {"cd": "OS", "lim": 3380000}],
            "dedAmt": 150000,
        },
        "decision": {
            "decision": "APPROVED",
            "reason": "Hail impact verified by estimate and inspection; payable under dwelling.",
            "decided_at": "2025-08-30T15:12:00Z",
        },
        "migrated": True,
    },
    {
        "claim_number": "JVM-CL-250902",
        "policy": "JVM-HO-19307",
        "incident_date": "2025-12-08",
        "loss_type": "Water discharge",
        "summary": "Long-term seepage was found behind the laundry wall during renovation.",
        "location": "Laundry room wall cavity",
        "status": "DENIED",
        "assigned": "eli.brooks",
        "created_by": "maya.chen",
        "created_at": "2025-12-08T10:22:00Z",
        "legacy_case_ref": "AS400-000000",
        "snapshot": {"schemaVersion": 1, "covLines": [{"cd": "DWEL", "lim": 0}], "dedAmt": 0},
        "decision": {
            "decision": "DENIED",
            "reason": "Gradual seepage over months is excluded; sudden discharge not established.",
            "decided_at": "2026-01-04T16:45:00Z",
        },
        "migrated": True,
    },
    {
        "claim_number": "JVM-CL-260014",
        "policy": "JVM-HO-20481",
        "incident_date": "2026-10-24",
        "loss_type": "Wind and falling branch",
        "summary": "A wind-thrown branch opened a section of the detached garage roof.",
        "location": "Detached garage at insured property",
        "status": "UNDER_REVIEW",
        "assigned": "eli.brooks",
        "created_by": "maya.chen",
        "created_at": "2026-10-24T16:18:00Z",
        "legacy_case_ref": "AS400-884219",
        "snapshot": None,
        "decision": None,
        "migrated": False,
    },
    {
        "claim_number": "JVM-CL-260015",
        "policy": "JVM-PA-18732",
        "incident_date": "2026-10-26",
        "loss_type": "Low-speed collision",
        "summary": "The insured vehicle was struck while stopped at a signed intersection.",
        "location": "Stonebridge Avenue and 4th Street",
        "status": "EVIDENCE_REQUIRED",
        "assigned": "eli.brooks",
        "created_by": "maya.chen",
        "created_at": "2026-10-26T21:42:00Z",
        "legacy_case_ref": "AS400-884227",
        "snapshot": None,
        "decision": None,
        "migrated": False,
    },
    {
        "claim_number": "JVM-CL-260016",
        "policy": "JVM-HO-19307",
        "incident_date": "2026-10-28",
        "loss_type": "Water discharge",
        "summary": "A supply line released water into the kitchen cabinet and flooring area.",
        "location": "Kitchen at insured property",
        "status": "SUBMITTED",
        "assigned": "eli.brooks",
        "created_by": "maya.chen",
        "created_at": "2026-10-28T13:05:00Z",
        "legacy_case_ref": "AS400-884233",
        "snapshot": None,
        "decision": None,
        "migrated": False,
    },
]

EVIDENCE = [
    {
        "evidence_number": "JVM-EV-250118",
        "claim": "JVM-CL-250871",
        "title": "Roof inspection report",
        "category": "report",
        "body": "[AS400 DMS migration 2026-01-15] Inspection: hail spatter on south "
        "slope, skylight lens fractured, two shingle courses bruised.",
        "source": "Field inspection archive",
        "status": "VERIFIED",
        "added_by": "maya.chen",
        "created_at": "2025-07-24T11:05:00Z",
        "verified_by": "priya.nair",
        "verified_at": "2025-07-26T09:18:00Z",
        "backfilled": True,
    },
    {
        "evidence_number": "JVM-EV-250119",
        "claim": "JVM-CL-250871",
        "title": "Skylight replacement estimate",
        "category": "estimate",
        "body": "[AS400 DMS migration 2026-01-15] Estimate: replace skylight unit and "
        "flashing, example total $5,625 before deductible.",
        "source": "Contractor archive",
        "status": "VERIFIED",
        "added_by": "maya.chen",
        "created_at": "2025-08-02T14:30:00Z",
        "verified_by": "priya.nair",
        "verified_at": "2025-08-04T10:02:00Z",
        "backfilled": False,
    },
    {
        "evidence_number": "JVM-EV-250163",
        "claim": "JVM-CL-250902",
        "title": "Renovation discovery statement",
        "category": "statement",
        "body": "[AS400 DMS migration 2026-01-15] Statement: contractor found dark "
        "staining and soft framing behind the laundry wall; damage appears long-standing.",
        "source": "Recorded call transcript archive",
        "status": "VERIFIED",
        "added_by": "maya.chen",
        "created_at": "2025-12-09T09:40:00Z",
        "verified_by": "priya.nair",
        "verified_at": "2025-12-11T15:55:00Z",
        "backfilled": False,
    },
    {
        "evidence_number": "JVM-EV-260041",
        "claim": "JVM-CL-260014",
        "title": "Repair estimate",
        "category": "estimate",
        "body": "Estimate: replace 180 square feet of roofing and inspect sheathing. "
        "Example total $4,800 before deductible review.",
        "source": "Policyholder portal simulation",
        "status": "VERIFIED",
        "added_by": "maya.chen",
        "created_at": "2026-10-25T09:12:00Z",
        "verified_by": "priya.nair",
        "verified_at": "2026-10-25T15:30:00Z",
        "backfilled": True,
    },
    {
        "evidence_number": "JVM-EV-260042",
        "claim": "JVM-CL-260014",
        "title": "Loss statement",
        "category": "statement",
        "body": "Statement: wind began after 14:00 local time. A branch was observed "
        "on the garage roof after the storm passed.",
        "source": "Recorded call transcript simulation",
        "status": "VERIFIED",
        "added_by": "maya.chen",
        "created_at": "2026-10-24T16:29:00Z",
        "verified_by": "priya.nair",
        "verified_at": "2026-10-25T15:34:00Z",
        "backfilled": True,
    },
    {
        "evidence_number": "JVM-EV-260043",
        "claim": "JVM-CL-260015",
        "title": "Driver statement",
        "category": "statement",
        "body": "Statement: the vehicle was stationary at the sign when contact occurred "
        "at the rear bumper.",
        "source": "Policyholder portal simulation",
        "status": "RECEIVED",
        "added_by": "maya.chen",
        "created_at": "2026-10-27T08:05:00Z",
        "verified_by": None,
        "verified_at": None,
        "backfilled": True,
    },
]

# One historical instruction shows the outbox contract predates the current team.
PAYMENT_INSTRUCTIONS = [
    {
        "instruction_id": "JVM-PI-000001",
        "claim": "JVM-CL-250871",
        "amount_cents": 412500,
        "approved_at": "2025-08-30T15:12:00Z",
        "dispatched_at": "2025-09-02T02:00:04Z",
    }
]

TABLES_IN_DELETE_ORDER = (
    "payment_instructions",
    "fnol_submissions",
    "mirror_import_rejects",
    "mirror_extracts",
    "backfill_jobs",
    "audit_log",
    "claim_events",
    "evidence",
    "claims",
    "policies",
    "actors",
)


def seed_database(path: Path, *, force: bool = False, book: bool = False) -> None:
    """Make a fresh database. A database that already has this seed is left as it is.

    `book` adds the claims book: about 2,000 more claims, with their policies and papers.
    """
    initialize(path)
    with transaction(path) as connection:
        existing = connection.execute(
            "SELECT value FROM app_meta WHERE key = 'seed_version'"
        ).fetchone()
        if existing and existing["value"] == SEED_VERSION and not force:
            return
        for table in TABLES_IN_DELETE_ORDER:
            connection.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed internal names
        connection.executemany(
            "INSERT INTO actors(id, name, role, title, kind) VALUES (?, ?, ?, ?, ?)", ACTORS
        )
        for policy in POLICIES:
            connection.execute(
                """
                INSERT INTO policies(
                    policy_number, holder_name, property_address, effective_date,
                    expiry_date, status, coverage_json, mirror_updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (*policy[:6], json.dumps(policy[6], sort_keys=True), MIRROR_GENERATED_AT),
            )
        policy_rows = {
            row["policy_number"]: row
            for row in connection.execute("SELECT id, policy_number, coverage_json FROM policies")
        }
        for claim in CLAIMS:
            snapshot = claim["snapshot"]
            snapshot_json = (
                json.dumps(snapshot, sort_keys=True)
                if snapshot is not None
                else policy_rows[claim["policy"]]["coverage_json"]
            )
            decision = claim["decision"] or {}
            connection.execute(
                """
                INSERT INTO claims(
                    claim_number, policy_id, incident_date, loss_type, summary, location,
                    coverage_snapshot_json, status, assigned_actor_id, created_by, created_at,
                    legacy_case_ref, decision, decision_reason, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    claim["claim_number"],
                    policy_rows[claim["policy"]]["id"],
                    claim["incident_date"],
                    claim["loss_type"],
                    claim["summary"],
                    claim["location"],
                    snapshot_json,
                    claim["status"],
                    claim["assigned"],
                    claim["created_by"],
                    claim["created_at"],
                    claim["legacy_case_ref"],
                    decision.get("decision"),
                    decision.get("reason"),
                    decision.get("decided_at"),
                ),
            )
        claim_ids = {
            row["claim_number"]: row["id"]
            for row in connection.execute("SELECT id, claim_number FROM claims")
        }
        for item in EVIDENCE:
            sha256 = hashlib.sha256(item["body"].encode()).hexdigest() if item["backfilled"] else ""
            connection.execute(
                """
                INSERT INTO evidence(
                    evidence_number, claim_id, title, category, body, source, status,
                    added_by, created_at, verified_by, verified_at, sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["evidence_number"],
                    claim_ids[item["claim"]],
                    item["title"],
                    item["category"],
                    item["body"],
                    item["source"],
                    item["status"],
                    item["added_by"],
                    item["created_at"],
                    item["verified_by"],
                    item["verified_at"],
                    sha256,
                ),
            )
        for claim in CLAIMS:
            claim_id = claim_ids[claim["claim_number"]]
            created_note = (
                "Migrated from AS400 DMS on 2026-01-15; intermediate status history "
                "was not migrated."
                if claim["migrated"]
                else f"Seed created {claim['claim_number']}."
            )
            connection.execute(
                """
                INSERT INTO claim_events(
                    claim_id, event_type, from_status, to_status, note, actor_id, created_at
                ) VALUES (?, 'CLAIM_CREATED', NULL, ?, ?, ?, ?)
                """,
                (
                    claim_id,
                    "SUBMITTED" if claim["decision"] else claim["status"],
                    created_note,
                    claim["created_by"],
                    claim["created_at"],
                ),
            )
            if claim["decision"]:
                connection.execute(
                    """
                    INSERT INTO claim_events(
                        claim_id, event_type, from_status, to_status, note, actor_id, created_at
                    ) VALUES (?, 'HUMAN_DECISION', 'READY_DECISION', ?, ?, ?, ?)
                    """,
                    (
                        claim_id,
                        claim["decision"]["decision"],
                        claim["decision"]["reason"],
                        claim["assigned"],
                        claim["decision"]["decided_at"],
                    ),
                )
        for instruction in PAYMENT_INSTRUCTIONS:
            claim = next(item for item in CLAIMS if item["claim_number"] == instruction["claim"])
            payload = {
                "msgVersion": "payment-instruction/v1",
                "instructionId": instruction["instruction_id"],
                "claimNo": instruction["claim"],
                "polNo": claim["policy"],
                "legacyCaseRef": claim["legacy_case_ref"],
                "amtCents": instruction["amount_cents"],
                "currency": "USD",
                "approvedAt": instruction["approved_at"],
            }
            connection.execute(
                """
                INSERT INTO payment_instructions(
                    instruction_id, message_version, claim_id, payload_json, status,
                    created_at, dispatch_attempts, dispatched_at
                ) VALUES (?, 'payment-instruction/v1', ?, ?, 'DISPATCHED', ?, 1, ?)
                """,
                (
                    instruction["instruction_id"],
                    claim_ids[instruction["claim"]],
                    json.dumps(payload, sort_keys=True),
                    instruction["approved_at"],
                    instruction["dispatched_at"],
                ),
            )
        unbackfilled = sum(1 for item in EVIDENCE if not item["backfilled"])
        backfilled_legacy = sum(
            1 for item in EVIDENCE if item["backfilled"] and item["claim"].startswith("JVM-CL-25")
        )
        connection.execute(
            """
            INSERT INTO backfill_jobs(
                job_name, description, started_at, completed_at,
                processed_count, remaining_count, notes
            ) VALUES (?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                "evidence-sha256-backfill",
                "Compute checksums for evidence migrated from the AS400 document store.",
                "2026-01-16T09:00:00Z",
                backfilled_legacy,
                unbackfilled,
                "Paused when the DMS export licence lapsed. Migrated evidence without a "
                "checksum keeps sha256 = '' until the backfill resumes.",
            ),
        )
        extract_path = FIXTURES_DIR / "polaris" / "extract_0042.psv"
        connection.execute(
            """
            INSERT INTO mirror_extracts(
                sequence, extract_file, extract_sha256, generated_at, applied_at,
                row_count, applied_count, rejected_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                42,
                extract_path.name,
                hashlib.sha256(extract_path.read_bytes()).hexdigest(),
                MIRROR_GENERATED_AT,
                "2026-10-29T02:10:09Z",
                4,
                4,
                0,
            ),
        )
        connection.execute(
            "INSERT OR REPLACE INTO app_meta(key, value) VALUES ('seed_version', ?)",
            (SEED_VERSION,),
        )
        if book:
            add_book(connection)
