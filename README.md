# Juniper Vale Mutual Loss Desk

Loss Desk is Juniper Vale Mutual's property-and-casualty policy, claim, and evidence application. It is an inherited modular monolith: Python 3.12, FastAPI, server-rendered Jinja templates with progressive JavaScript, and SQLite.

A service representative confirms coverage and records first notice of loss. Evidence is appended and reviewed. An adjuster moves a claim through guarded states and records a human decision with a settlement amount. A technical lead inspects the modernization seams and the operational posture of three inherited integrations: a sequenced Polaris policy mirror, a frozen 2019 FNOL partner bridge contract, and a transactional payment outbox. Claims decided before the 2026-01 migration still carry their AS400-generation coverage snapshots, and the code accepts both generations.

All organizations, people, addresses, policies, claims, documents, and messages in this repository are fictional.

## Set up your fork

A fork does not copy the upstream repository's branch rules, so add them once before you start work.

1. In your fork, create a `dev` branch from `main`.
2. Open **Settings** › **Rules** › **Rulesets** › **New ruleset** › **New branch ruleset**. Name it `main`, set Enforcement to **Active**, and under target branches choose **Include default branch**.
3. Turn on **Restrict deletions**, **Block force pushes** and **Require a pull request before merging** with 0 required approvals. Press **Create**.
4. Make a second ruleset the same way, named `dev`, targeting **Include by pattern** `dev`.

To pick up upstream changes later, press **Sync fork** on your fork's main page, or run:

```bash
git remote add upstream https://github.com/fde-program/fde-pc-insurance-modernization.git   # once
git fetch upstream
git merge upstream/main
```

## Run locally

Requirements: Python 3.12+ and [`uv`](https://docs.astral.sh/uv/). Docker, Node, cloud credentials, model credentials, and email are not required.

```bash
uv sync --locked --group dev
uv run python -m scripts.reset_db
uv run python run.py
```

Confirm the app is up:

```bash
curl -s http://127.0.0.1:8765/api/health
```

Expected response:

```json
{"status":"ok","application":"juniper-vale-loss-desk","environment":"local"}
```

Then visit `http://127.0.0.1:8765/welcome` and choose a role.

## First business journey

1. Choose **Maya Chen**, the policy service representative.
2. Open policy `JVM-HO-20481` and inspect the overnight-mirror timestamp and coverage.
3. Record a new first notice. The service copies a frozen coverage snapshot into the claim.
4. Append an evidence record.
5. Switch to **Priya Nair**, the evidence reviewer, and verify received evidence.
6. Switch to **Eli Brooks**, the adjuster, and move the claim through its allowed states. Two verified records are required before decision review.
7. Record an approval with a settlement amount (checked against the frozen snapshot and queued to the payments outbox) or a denial with a rationale.
8. Switch to **Theo Martin**, the technical lead, and inspect System evidence (mirror, bridge, outbox, and backfill posture).

Every mutation is authorized on the server, recorded in `claim_events`, and appended to `audit_log`.

## Second journey: the inherited operations

Open `JVM-CL-250871` and `JVM-CL-250902` to see pre-migration claims: generation-1 coverage snapshots, an unmigrated limit, the `AS400-000000` sentinel case reference, and evidence awaiting the paused checksum backfill. Then reproduce the three operational pressures:

```bash
uv run python -m scripts.pressure surge                                      # duplicate + drifting bridge intake
uv run python -m scripts.mirror_import fixtures/polaris/extract_0043.psv     # cancellation + quarantined row
uv run python -m scripts.dispatch_outbox --crash-after 1                     # interrupted payment dispatch
uv run python -m scripts.dispatch_outbox                                     # resume; note the duplicate ledger line
```

Each pressure, its trigger/masking/symptom breakdown, and where its evidence lands are documented in [docs/operations.md](docs/operations.md).

## Policy documents

Declarations pages and policy wording, as plain-text Markdown, are in [fixtures/policy_documents](fixtures/policy_documents/README.md). The app does not read them yet.

Juniper Vale's fuller claims set, for when several parts work on each claim together, is in [fixtures/claims_set](fixtures/claims_set/README.md). It is not loaded unless you ask for it, and loading it only adds rows. The Neo4j setup for the records that go with it is in [graph](graph/README.md).

## Inspect state

The local SQLite file is `.local/loss-desk.db` and is ignored by Git.

```bash
sqlite3 .local/loss-desk.db '.tables'
sqlite3 -header -column .local/loss-desk.db 'select claim_number,status,legacy_case_ref from claims;'
```

Reset it at any time with `uv run python -m scripts.reset_db`.

## Tests and checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run python -m scripts.check_docs
```

The tests cover business behavior, direct authorization failures, CSRF, escaped evidence output, deterministic fixtures, retrieval limits, security headers, handoff schemas, and pages. `scripts.check_docs` checks that the required docs exist and that their local links resolve.

## What is built and what is not

| Kind | Included |
| --- | --- |
| Built | policy/claim/evidence journey, role authorization, CSRF, audit log, deterministic mixed-generation seed, same-origin UI/API, sequenced Polaris mirror import, pinned FNOL v1 bridge with dedupe/drift conflicts, transactional payment outbox with at-least-once dispatcher |
| Local stand-ins | extractive summary fallback, keyword evidence retrieval, recorded surge replay, extract fixtures, file-ledger dispatch |
| Inherited legacy | generation-1 coverage snapshots and the unmigrated-limit sentinel, paused evidence-checksum backfill, AS400 case references, the v1 wire dialect |
| Not built yet | model provider gateway, semantic retrieval and evaluation, agent tooling, durable orchestration, graph store, cloud deployment |

SQLite is not PostgreSQL. The keyword retriever is not semantic retrieval. The relationship export is not a graph database. The outbox ledger file is not Kafka. The mirror import reads committed fixtures, not a live feed. The role picker is not production authentication. See [docs/architecture.md](docs/architecture.md).

## Documentation

- [Architecture and limits](docs/architecture.md)
- [Operations runbook](docs/operations.md)
- [Roles and security](docs/roles-and-security.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Repository map](docs/repository-map.md)
- [Engineering evidence handoff](docs/handoff.md)
- [Architecture decisions](docs/adr/0001-modular-monolith.md)

No credential, production URL, model response, or customer record is committed.
