# More storm files to test with

26 more storm claims, sorted into folders so you know what each one is testing. Some have more papers than the files you had, and what one paper says tells you which to open next. The people, homes and papers are made up. Across both storm packs, some photos are real and some are made up too.

| Folder | What's in it | Claims |
| --- | --- | --- |
| [1-clean-files](1-clean-files/README.md) | Nothing wrong, nothing missing | RB-7903, RB-7908 |
| [2-something-is-missing](2-something-is-missing/README.md) | Find it in the file, or ask the right person | RB-7905, RB-7911, RB-7914 |
| [3-honest-mix-ups](3-honest-mix-ups/README.md) | A wrong paper, or one loss sent twice | RB-7902, RB-7907, RB-7915 |
| [4-possible-fraud](4-possible-fraud/README.md) | Things that don't agree, and matter | RB-7909, RB-7912, RB-7916, RB-7918 |
| [5-looks-wrong-but-fine](5-looks-wrong-but-fine/README.md) | A worry with a good explanation | RB-7904, RB-7906 |
| [6-mixed-no-labels](6-mixed-no-labels/README.md) | Like folders 1 to 5, but you're not told which | RB-7901, RB-7910, RB-7913, RB-7917 |
| [7-already-underway](7-already-underway/README.md) | Requests out, on hold, waiting or decided | RB-7919, RB-7920, RB-7921, RB-7922, RB-7923, RB-7924, RB-7925, RB-7926 |

Each folder has a README that says what a good result looks like, and one page per claim for you to read.

**Don't let your assistants read the folder names, those pages or `replies/`.** They'd be reading the answer. They should read your database, or `data/`, where nothing says which folder a claim came from.

## What it costs

About **one cent a claim** for both assistants together when Haiku does the work, or 10 to 40 cents for all 26. The same work on Sonnet is about 20 cents a claim. These are estimates, so check yours:

- **Run one claim first,** see what it cost, then run a folder.
- **Set a limit on look-ups,** about 15 for each assistant on each claim. When it's reached, stop and hand the claim to the adjuster with what's known. The longest file here needs about ten.
- **Mind the calls, not the page count.** These papers are short. What adds up is that every call sends the whole conversation again, so ask for papers together when you already know you need them. Older claims still go one at a time, with the reason written first.
- **Read each photo once** with Haiku and save what it said. Send it to Sonnet only when Haiku can't tell, or when the photo and the papers don't agree.
- **Use saved answers in your tests,** and keep real calls for the runs you want to look at.

## Where everything is

| What | In your database | In the files |
| --- | --- | --- |
| What was claimed | `fnol_submissions` and `claims`, sent through the partner bridge | `data/storm/addon_26.jsonl` |
| When it arrived | `cs_storm_intake` | `data/storm/intake.jsonl` |
| Who is on the claim | `cs_storm_people` | `data/storm/people.jsonl` |
| What's on file, without the text | `cs_storm_papers` | `data/storm/documents.jsonl` |
| The text of one paper | `evidence`, where `evidence_number` is the paper's `document_id` | `data/storm/documents.jsonl` |
| What has already happened | `cs_storm_history`, and each claim's status in `claims` | `data/storm/history.jsonl` |
| Photos | listed in `cs_storm_papers`, with the path in `stored_in` | `data/photos/` |
| Older claims, their papers and photos | `claims` and `evidence`, photos in `cs_storm_papers` | `data/past_claims.jsonl`, `data/past_documents.jsonl`, `data/photos/` |
| Repairs done on a home | `cs_work_records` | `data/work_records.csv` |
| Policies as they stood that day | `policies` | `data/policy_documents/` |

`data/` is laid out like `fixtures/claims_set/`, so code that takes that folder can take this one. Two things to change: add `addon_26.jsonl` to any list of report files, and add `data/policy_documents` to your policy search. For a photo on an older claim, `claim_submission` holds that claim's number.

## Claims that are already underway

Most of these claims arrive new. The ones in `7-already-underway` are caught partway, so your database holds a mix of states. Their status in `claims` was set with the app's own steps, so its rules and its record of changes apply. The app dates those steps on the day you load them, so go by `happened_on` in `cs_storm_history` for what came first.

Your app keeps requests, holds and photo checks in tables of its own, and this pack never writes to those. `cs_storm_history` holds the same facts, one row each, for you to read or copy across. **Until you do, your own limits and hold check will think nothing has happened,** and your assistant may ask a fourth time or write to someone whose claim is on hold. Never copy a `hold_reason` to anywhere the assistant that asks for things can read.

| `kind` | What it means |
| --- | --- |
| `request_sent` | someone was asked for something. `role` and `name` say who, `text` says what |
| `reply_received` | they answered. `document_id` is the paper |
| `on_hold` | an adjuster has the claim, so nothing goes out |
| `hold_reason` | why. The assistant that asks for things may never read this row |
| `photo_waiting` | no person has checked that photo for personal details, so it isn't in `masks.json` and no model may see it |
| `file_ready`, `decided` | it's waiting for the adjuster's decision, or has one |

## Six things to know

1. **Some claims have a written record in place of a photo.** 6 have pictures: RB-7902, RB-7906, RB-7909, RB-7916, RB-7918, RB-7923. Pictures go through your masking and clearing steps as usual. For the rest, a paper of kind `photo_record` is what an adjuster wrote down about a photo they've already cleared. Count it as a photo of whatever it describes.
2. **`desk_may_read` says who may open a paper.** Where it's `no`, the assistant that asks for things must never see it, or its title. Ordinary files have these notes too, so the mark alone doesn't tell you a file is odd. Older claims are never for that assistant. The mark is in `cs_storm_papers` and `cs_storm_history`, not in `evidence`, so look there first. A yes on a photo doesn't mean it's been cleared: check that it's in `masks.json`.
3. **Contractors and partners can answer now.** When your adjuster page sends a question, run `reply` below and the answer is filed as a new paper. Ask the wrong person and you'll get that answer instead.
4. **Compare photos with what else is on file, not with your idea of a fake.** The useful question is what doesn't match the report, the older photos, the bill or the dates. Never ask a model whether a picture looks made up. It guesses, and a wrong guess accuses someone honest. The season, plants and light in a photo aren't evidence here, and a blurred patch only hides a personal detail.
5. **Treat November 18, 2026 as today.** Some papers have a last day in them and some requests went out this week, and your computer's clock would say it has passed.
6. **The adjuster decides what gets paid.** Some of these are small, or below the deductible. Finish the file all the same.

## Commands

```bash
uv run python -m scripts.storm_addon list                        # folders and claims
uv run python -m scripts.storm_addon load                        # add them all
uv run python -m scripts.storm_addon load 1-clean-files          # or one folder
uv run python -m scripts.storm_addon reply RB-7903 partner       # what they send back if you ask
uv run python -m scripts.storm_addon check                       # are the files whole, what's loaded
uv run pytest tests/test_storm_addon.py                          # the pack's own tests
```

It only adds. It tries the whole load on a copy of your database first, keeps a copy in `.local/backups/`, and stops without touching anything if a number is already taken. Your own claims and papers keep their numbers, and your next ones carry on from your last.
