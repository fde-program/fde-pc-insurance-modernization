# The claims book

One supervisor's desk at Juniper Vale Mutual, as it stood at the end of October 23, 2026. A new database has it from the start.

| What | How much |
| --- | --- |
| Open claims | 400, with the three that were already in the seed |
| Decided claims | 1,600, reported from January 2024 to October 2026, with the two that were already there |
| Policies | 1,730 home and car policies, and the document for every term a claim needs |
| Records on the claims | About 8,100 |

Home claims are wind, hail, fallen trees, burst pipes and leaks, drains that back up, fire and flood. Car claims are crashes, theft, broken glass, vandalism and storm damage.

## Your database

`uv run python -m scripts.reset_db` starts you over with the book in it. If you made your database before the book was here, this adds it, keeps every row you have, and saves a copy first:

```bash
uv run python -m scripts.claims_book load
```

For a small database with only the five first claims, set `LOSS_DESK_CLAIMS_BOOK=0` before you reset.

## The policies

Loss Desk holds what the overnight mirror carries: two limits and one deductible for a home, one limit and one deductible for a car. Everything else is in the customer's policy document, in the same layout as `fixtures/policy_documents`. Write them all to `.local/policy_folder`, or read one as it stood on a day:

```bash
uv run python -m scripts.claims_book folder
uv run python -m scripts.claims_book policy JVM-HO-83011 2024-01-05
```

In code, `app.claims_book.policy_document(policy_number, day)` gives you the same text. The five claims that were there first have theirs in `fixtures/policy_documents`.

## Good to know

- Claims decided before January 15, 2026 came over from the old system, so they carry the older coverage snapshot and only two lines of history. On a few, the limits never made it across.
- Claims from 2026 have their whole timeline: every record, check, request and change of status.
- Loss Desk says Eli Brooks on every claim. The team sheet says who really has it.
- Claim, record and payment numbers in the book stay clear of every other set here. Your next claim is still `JVM-CL-260017`.

## The files

`policies.jsonl`, `claims.jsonl` and `papers.jsonl` hold the rows, and `forms/` holds the policy wording. `app/claims_book.py` puts them together.

Every person, address, company, policy and claim here is made up.
