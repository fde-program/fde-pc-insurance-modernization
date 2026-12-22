# The fuller claims set

You started with a handful of simple claims. Now that several parts work on each claim together, Juniper Vale is handing over a fuller set: a hundred claims from the storm of October 29, 2026, a hundred older claims that were already decided, and the papers that go with them.

Everything here is made up: every person, home, firm, product and amount.

## Add it to your copy

Your fork gets these files the usual way: **Sync fork**, or `git fetch upstream` and `git merge upstream/main`. Then:

```bash
uv run python -m scripts.claims_set load     # homes, past claims, work records
uv run python -m scripts.claims_set storm    # the first 12 storm reports
uv run python -m scripts.claims_set check
```

It only adds. It copies your database to `.local/backups/` first, never edits or deletes a row you already have, and adds nothing the second time. `scripts.reset_db` still clears everything, this set included, so run `load` again after a reset.

| Size | Command | Use it for |
| --- | --- | --- |
| 12 claims | `storm` | Your everyday run. Photos for these come later. |
| 40 claims | `storm --practice` | Measuring your agents. Full papers. |
| 100 claims | `storm --all` | Lookups, the queue and the graph. |

Add `--papers` to file each claim's papers as evidence at once. Leave it off if your own system takes papers in as they arrive.

A claim takes roughly 8 model calls, so 40 claims is about 320 of your 1,000 a day. Run the 12 while you build.

## What is in it

| File | What one row is |
| --- | --- |
| `policies.jsonl` | a policy as the mirror had it on the storm date |
| `policy_documents/` | policy documents in the same layout as `fixtures/policy_documents/`, for the homes that are new |
| `past_claims.jsonl`, `past_documents.jsonl` | a decided claim, and its papers |
| `work_records.csv` | a job done on a home, and the product batch it used |
| `product_batches.csv` | a batch, and the batch it was made from if it was split or relabeled |
| `maker_notices.csv`, `notice_batches.csv` | a warning from a maker, and the batches it names |
| `storm/first_12.jsonl`, `practice_28.jsonl`, `rest_60.jsonl` | storm reports in the v1 bridge format |
| `storm/intake.jsonl` | the day each report reached the partner, and through whom |
| `storm/documents.jsonl` | estimates, invoices, notes and messages, in the order they arrived |
| `storm/papers/` | the estimates, invoices and receipts of the first 40 claims as page images, named by document id |
| `storm/customer_replies.jsonl` | what a customer answers when asked for more |

## The records room

`records/` is Juniper Vale's older filing, put into linked tables: about 2,000 past decisions on 1,500 more homes, the policy version each home held, the clauses in it, the papers with their page numbers, the work done, the products and batches used, and the makers' guides and notices. Nothing loads it into the app, and reading it costs no model calls. It is there for Week 5.

| Files | What they hold |
| --- | --- |
| `homes`, `places` | a home, its street, and the town, county and region that street is in |
| `policy_versions`, `version_endorsements` | each version of a policy, the version it replaced, and the cover added to it |
| `clauses`, `clause_refers`, `clause_bears_on` | a clause with its page, the clauses it sends you to, and the parts and causes it is about |
| `claims`, `decisions`, `corrections` | a decided claim, the clause and page the decision rested on, the earlier decision it followed, and decisions later found wrong |
| `storm_claims`, `storm_parts`, `storm_cites` | the hundred storm claims, the parts and cause as first reported, and any older decision quoted in the file |
| `documents`, `pages`, `page_mentions` | a paper, its pages, and what each page names |
| `parts`, `causes` | a part and the part it belongs to; a cause and the kind of cause it is |
| `work`, `batches`, `products`, `notices`, `notice_names` | a job, the batch it used, the batch that one was made from, and the warnings that name it |

There are no customers' names and no contractors in these tables. Devon Price's line still holds: do not create relationships that imply fraud, identity, or real-world household membership.

Three things to know:

- Claim numbers are given out by your own app, so they differ from fork to fork. Match storm files on the submission id.
- A claim's `created_at` is the moment you ran the replay. For the date a loss was reported, use `received_on`.
- The new policy documents are not in `fixtures/policy_documents/`, so your Week 2 results stay as they were. Point your search at both folders when you want it to cover the new homes.
