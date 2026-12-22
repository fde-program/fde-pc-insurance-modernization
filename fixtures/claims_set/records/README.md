# The records room

This is Juniper Vale's older filing, put into linked tables: about 2,000 past decisions on 1,500 more homes, the policy version each home held, the clauses in it, the papers with their page numbers, the work done, the products and batches used, and the makers' guides and notices. Nothing loads it into the app, and reading it costs no model calls. It is there for Week 5.

| Files | What they hold |
| --- | --- |
| `homes`, `places` | a home, its street, and the town, county and region that street is in |
| `policy_versions`, `version_endorsements` | each version of a policy, the version it replaced, and the cover added to it |
| `clauses`, `clause_refers`, `clause_bears_on` | a clause with its page, the clauses it sends you to, and the parts and causes it is about |
| `claims`, `decisions`, `decision_follows`, `corrections` | a decided claim, the clause and page the decision rested on, the earlier decisions it followed, and decisions later found wrong |
| `storm_claims`, `storm_parts`, `storm_cites` | the hundred storm claims, the parts and cause as first reported, and any older decision quoted in the file |
| `documents`, `pages`, `page_mentions` | a paper, its pages, and what each page names |
| `parts`, `causes` | a part and the part it belongs to; a cause and the kind of cause it is |
| `work`, `batches`, `batch_made_from`, `products`, `notices`, `notice_names` | a job, the batch it used, the batches that one was made from, and the warnings that name it |

For the full room, about five times as many rows, run `uv run python -m scripts.records_bulk`. It writes to `.local/records/` from a seed, so everyone gets the same files, and it stays out of git.

There are no customers' names and no contractors in these tables. Devon Price's line still holds: do not create relationships that imply fraud, identity, or real-world household membership.
