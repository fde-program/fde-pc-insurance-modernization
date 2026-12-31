# Six more storm files

Six storm claims that arrived late, for the case agent you're building this week. They have the same shape as the ones you have. The people, homes and papers are made up.

| Claim | What was reported |
| --- | --- |
| RB-7931 | Shingles came off the rear slope in rows. |
| RB-7932 | Shingles gone from the front slope. |
| RB-7933 | Hole in the roof over the stairs. |
| RB-7934 | Gutter torn loose along the back. |
| RB-7935 | Water came through the upstairs ceiling. |
| RB-7936 | Shingles off the south slope of the house. |

Part of what you need is in the records, and part of it is in what somebody wrote. Your agent has to use both, and it should say which paper or record each finding came from. These six were made for that, so don't read them as how often a storm brings a file like this.

## Load them

Load [Week 4's extra storm files](../storm_addon/README.md) first. They add the list that says who may open each paper, and these papers go on it too.

```bash
uv run python -m scripts.storm_week5 load
uv run python -m scripts.storm_week5 graph
```

`load` puts the claims and their papers in your app's database. It copies your database first, and it only adds. `graph` adds the matching records to Neo4j, so start Neo4j before you run it. Load the main records first with `uv run python -m scripts.graph_load load`: these six claims link to its places, parts and causes, and without them those links are left out. Then run your own loader on `fixtures/storm_week5/records/` as well, for the five tables you model yourself.

## Where everything is

| What | In your database | In the files |
| --- | --- | --- |
| What was claimed | `fnol_submissions` and `claims`, sent through the partner bridge | `storm/week5_6.jsonl` |
| When it arrived | `cs_storm_intake` | `storm/intake.jsonl` |
| The papers and their text | `evidence` | `storm/documents.jsonl` |
| An older claim and its paper | `claims` and `evidence` | `past_claims.jsonl`, `past_documents.jsonl` |
| Work done on a home | `cs_work_records` | `work_records.csv` |
| Policies as they stood that day | `policies` | `policy_documents/` |
| The same things as linked tables, for the graph | not in your database | `records/`, with the same tables and columns as `fixtures/claims_set/records/` |

The photos on these claims are written records of what a photo shows. There are no picture files.

## The company guidelines

Two more guidelines are in `fixtures/company_guidelines/week-5/`. Add them to the collection you already search, the same way. Each says at the top who may read it, and your code has to hold to that for a person and for an assistant.
