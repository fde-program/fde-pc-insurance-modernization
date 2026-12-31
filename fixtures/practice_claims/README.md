# Practice claims

Everything here is made up: the insurer, the people, the addresses, the plates and the amounts. Plates are too long to be real, and VINs hold letters that real ones never use.

Each folder holds a few claims, in the same layout:

- `claims/`: one page per claim, for you to read.
- `data/`: the same claims for your code. `claims`, `documents`, `people`, `filing` and `policies`, one JSON row per line.
- `other-claims/`, with `data/other_claims.jsonl` and `data/other_claims_documents.jsonl`: other claims on the same policies, found by policy number. Most are old and closed.
- `data/policy_documents/`: the policy for each claim, by policy number and the year its term starts.

`WHAT-WE-COLLECT.md` and `checklists.json` are what our service reps tick off for each kind of claim.

## Load them

```bash
uv run python -m scripts.practice_claims list
uv run python -m scripts.practice_claims load 1-start-here
uv run python -m scripts.practice_claims check
```

| Folder | Use it for |
| --- | --- |
| `1-start-here` | Three claims to build with |
| `2-your-own-tests` | Four more, for the tests you write |
| `3-friday` | Six to run at the end of the week, when you've stopped changing things. Leave them closed until then. They only show how your work does on claims it hasn't seen if you haven't seen them either |

`load` with no folder name loads all three.

It only adds, and it copies your database first. Loading twice adds nothing. `scripts.reset_db` clears these claims too, so load them again after a reset.

| What | In your database |
| --- | --- |
| The claim, as the app records one | `claims` |
| Its number, channel, code, the kind that was picked and the typed answers | `pc_claims` |
| Its papers and their text | `evidence` |
| Which line of the list each paper was filed under, who wrote it and when it came | `pc_papers` |
| Who is on the claim, and each time the report was sent | `pc_people`, `pc_filing` |
| Other claims on the same policy, and their papers | `pc_other_claims`, `pc_other_papers` |

The app gives out claim numbers itself, so they differ from fork to fork. Match on the submission id.

## Good to know

- `filed_under` says which line of the checklist a paper was filed under. A person chose it.
- `typed` holds the answers given on the form on the day the claim came in.
- `picked_type` is what the customer or rep picked. `loss_cause_code` is the cause code on the report, and can be empty. Claims from a customer's form have one too, so look at `channel` to see who sent the report.
- `status` is `RECEIVED` until an evidence reviewer has checked a paper, then `VERIFIED`. Notes and messages have none in the files, and the app shows them as `RECEIVED`.
- Photos are written up in words, one line for each picture.
- `filing` shows each time the report was sent and whether we took it. When we refuse one, we don't keep what was in it.
- A claim's own page doesn't show the other claims on its policy. Your code has to look them up.
- For older claims we only keep the papers, not the policy term of that year.
- `people` are the only people the system shows on the claim.

Not every claim needs something. Some are ready as they are.
