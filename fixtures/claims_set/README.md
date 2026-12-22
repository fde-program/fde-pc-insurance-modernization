# The fuller claims set

You started with a handful of simple claims. Now that several parts work on each claim together, Juniper Vale is handing over a fuller set: a hundred claims from the storm of October 29, 2026, a hundred older claims that were already decided, and the papers that go with them.

Everything here is made up: every person, home, firm, product and amount.

## Add it to your copy

The pack on your Week 4 page put these files here and loaded the first part. It only adds: run it again and it adds nothing, or with `--undo` to take its files out. To load or check the set by hand:

```bash
uv run python -m scripts.claims_set load     # homes, past claims, work records
uv run python -m scripts.claims_set storm    # the first 12 storm reports
uv run python -m scripts.claims_set check
```

It only adds. It copies your database to `.local/backups/` first, never edits or deletes a row you already have, and adds nothing the second time. `scripts.reset_db` still clears everything, this set included, so run `load` again after a reset.

| Size | Command | Use it for |
| --- | --- | --- |
| 12 claims | `storm` | Your everyday run. All 12 have photos. |
| 40 claims | `storm --practice` | Measuring your agents. Full papers, and photos on 20 of the 40. |
| 100 claims | `storm --all` | Lookups, the queue and the graph. Photos on 40 of them. |

Add `--papers` to file each claim's papers as evidence at once. Leave it off if your own system takes papers in as they arrive.

A claim takes roughly 8 model calls, so 40 claims is about 320 of your 1,000 a day. Run the 12 while you build. Photos cost tokens too, so send an agent only the photos for the claim it's on.

## What is in it

| File | What one row is |
| --- | --- |
| `policies.jsonl` | a policy as the mirror had it on the storm date |
| `policy_documents/` | policy documents in the same layout as `fixtures/policy_documents/`, for the homes that are new |
| `past_claims.jsonl`, `past_documents.jsonl` | a decided claim, and its papers |
| `work_records.csv` | a job done on a home, and the product batch it used |
| `product_batches.csv` | a batch of product, as the maker or seller recorded it |
| `maker_notices.csv`, `notice_batches.csv` | a warning from a maker, and the batches it names |
| `storm/first_12.jsonl`, `practice_28.jsonl`, `rest_60.jsonl` | storm reports in the v1 bridge format |
| `storm/intake.jsonl` | the day each report reached the partner, and through whom |
| `storm/documents.jsonl` | estimates, invoices, notes and messages, in the order they arrived |
| `storm/papers/` | the estimates, invoices and receipts of the first 40 claims as page images, named by document id |
| `photos/` | 83 photos sent with 40 of the claims, 1 to 4 each, with `masks.json` for the masking tool in `tools/storm/`. `photos.manifest.json` says which claim each photo came with, and where the pictures are from |
| `storm/customer_replies.jsonl` | what a customer answers when asked for more |

The `records/` folder, older files for a graph, comes with Week 5. It has its own README.

Three things to know:

- Claim numbers are given out by your own app, so they differ from fork to fork. Match storm files on the submission id.
- A claim's `created_at` is the moment you ran the replay. For the date a loss was reported, use `received_on`.
- The new policy documents are not in `fixtures/policy_documents/`, so your Week 2 results stay as they were. Point your search at both folders when you want it to cover the new homes.
