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

You have everything for Weeks 1 to 5 from the start, so you don't need to sync. If your trainer asks you to, press **Sync fork** on your fork's main page and choose **Update branch**. If it offers to discard your commits, say no: that throws away the work on that branch. The same update from the command line:

```bash
git remote add upstream https://github.com/fde-program/fde-pc-insurance-modernization.git   # once
git fetch upstream
git merge upstream/main
```

## Keep each pull request to its week

Look ahead whenever you like, and build ahead if you want to. Keep that work on a branch of its own, and leave it out of `dev` until its week comes. Each week's pull request holds what that week's requirements ask for and nothing from another week, so the person reviewing it can see what was asked and what you did.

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

Some claims in the seed are from before the 2026-01 migration. Open a few of them beside newer ones and compare what each one holds. Then reproduce the three operational pressures:

```bash
uv run python -m scripts.pressure surge                                      # duplicate + drifting bridge intake
uv run python -m scripts.mirror_import fixtures/polaris/extract_0043.psv     # cancellation + quarantined row
uv run python -m scripts.dispatch_outbox --crash-after 1                     # interrupted payment dispatch
uv run python -m scripts.dispatch_outbox                                     # resume; note the duplicate ledger line
```

Each pressure, its trigger/masking/symptom breakdown, and where its evidence lands are documented in [docs/operations.md](docs/operations.md).

## Policy documents and company guidelines

Declarations pages and policy wording, as plain-text Markdown, are in [fixtures/policy_documents](fixtures/policy_documents/README.md). The app does not read them yet.

Juniper Vale's own claims guidelines and bulletins are in [fixtures/company_guidelines](fixtures/company_guidelines/README.md). They are for staff, and each one says who may read it. The app does not read them yet either.

Policies in the claims book have documents too. `uv run python -m scripts.claims_book folder` writes them to `.local/policy_folder`.

## Files for each week

Apart from the claims book, nothing here loads by itself. Each folder has a README with the commands to load it, and each load only adds to your database.

| Week | Files |
| --- | --- |
| 1 | The app and its seed data, with [the claims book](fixtures/claims_book/README.md): 400 open claims, 1,600 decided ones and the policies behind them |
| 2 | [Policy documents](fixtures/policy_documents/README.md) and [company guidelines](fixtures/company_guidelines/README.md) |
| 3 | [Practice claims](fixtures/practice_claims/README.md) and the paper lists that go with them |
| 4 | [The storm claims](fixtures/claims_set/README.md), [more storm files to test with](fixtures/storm_addon/README.md), [the storm tools](tools/storm/README.md), and the papers in `fixtures/company_guidelines/week-4/` |
| 5 | [The records room](fixtures/claims_set/records/README.md), [Neo4j](graph/README.md), [six more storm files](fixtures/storm_week5/README.md), a starter for your look-ups in `app/claim_lookups.py`, and the papers in `fixtures/company_guidelines/week-5/` |

Load them in the order of the table: Week 4's storm claims, then its extra storm files, then Week 5's. Some of these READMEs mention a pack that you download. You already have those files. The storm README also says 1,000 requests a day, and the limit is now 3,000.

Mask the photos in the extra storm files into a folder of their own, because each run of the tool writes a new list of the photos your agents may see:

```bash
uv run --script tools/storm/mask_photos.py --photos fixtures/storm_addon/data/photos --out .local/storm/masked-addon --facts .local/storm/photo_facts-addon.json
```

It refuses one photo, `STORM-123-P91`, because nobody has checked it yet. In your code, read these with `agent_photo(photo_id, masked_dir=...)` and `adjuster_photo(photo_id, originals_dir=...)`, since both look in the first set's folders unless you say otherwise. To see how a partner answers, try `uv run python -m scripts.storm_addon reply RB-7905 partner`.

## Inspect state

The local SQLite file is `.local/loss-desk.db` and is ignored by Git.

```bash
sqlite3 .local/loss-desk.db '.tables'
sqlite3 -header -column .local/loss-desk.db 'select claim_number,status,legacy_case_ref from claims;'
```

Reset it at any time with `uv run python -m scripts.reset_db`. A database you made before the claims book was here keeps working as it is. To add the book to it without losing anything, run `uv run python -m scripts.claims_book load`.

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
| Inherited legacy | generation-1 coverage snapshots, paused evidence-checksum backfill, AS400 case references, the v1 wire dialect |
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
