# Repository map

```text
.
├── app/
│   ├── legacy/          # Inherited surfaces: snapshot generations, Polaris import, FNOL v1
│   ├── modernization/   # Extension contracts and local baselines
│   ├── routes/          # HTML, read-only JSON, and the pinned /api/v1 bridge adapter
│   ├── services/        # Transactional claim/evidence workflows and the payment outbox
│   ├── static/          # Local design tokens, application CSS, progressive JS
│   ├── templates/       # Role-aware Jinja workbench
│   ├── auth.py          # Actor, CSRF, and permission enforcement
│   ├── claims_book.py   # Adds the claims book to the seed, and writes its policy documents
│   ├── db.py            # SQLite schema and transaction helper
│   ├── domain.py        # Roles, permissions, statuses, transition rules
│   ├── main.py          # FastAPI application factory
│   ├── repositories.py  # Joined reads, operations posture, transactional write facade
│   └── seed.py          # Deterministic mixed-generation seed
├── docs/                # Architecture, security, operations, handoff, ADRs
├── fixtures/            # Polaris extracts, FNOL v1 surge traffic, policy documents, company guidelines, the claims book, each week's claims
├── graph/               # Neo4j on your own computer
├── handoff/             # Producer evidence contract plus payments-compatible projection
├── scripts/             # Reset, pressure, mirror import, outbox dispatch, docs checks
├── tests/               # Journey, security, fixture, page, seam, legacy-contract, handoff tests
├── tools/storm/         # Photo masking, local storage, a job runner and the adjuster report
├── training/evaluation/ # Retrieval evaluation cases
├── pyproject.toml       # Runtime and validation dependencies
└── run.py               # Loopback development entry point
```

## Dependency direction

```text
run.py
  -> app.main
     -> routes
        -> auth + domain
        -> claim/evidence services
           -> repositories
              -> SQLite transaction helper
```

Templates and static assets depend on route-provided view models. They do not call the database or own authorization. Modernization adapters depend on contracts and read repositories but cannot record claim decisions.

## Start points by task

| Task | Start here | Follow next |
|---|---|---|
| Run the product | `README.md` | `run.py`, `app/main.py` |
| Change a workflow rule | `app/domain.py` | relevant service and journey test |
| Change a page | relevant route | template, CSS, page/security tests |
| Extend a modernization seam | `app/modernization/contracts.py` | `app/modernization/local_baseline.py`, `docs/architecture.md` limits |
| Reproduce an operational pressure | `docs/operations.md` | `scripts/pressure.py`, `scripts/mirror_import.py`, `scripts/dispatch_outbox.py` |
| Touch a legacy contract | `docs/adr/0004-fnol-v1-compatibility.md` | `app/legacy/`, `tests/test_fnol_v1.py`, `tests/test_mirror_import.py` |
| Inspect security | `docs/roles-and-security.md` | `app/auth.py`, route mutation, security tests |
| Validate the team handoff | `docs/handoff.md` | producer manifest, payments projection, handoff tests |
| Reset local data | `scripts/reset_db.py` | `app/seed.py` |
