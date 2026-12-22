# The approved contractor network

This came in after the work started. Dana sent it on Wednesday:

> We keep a list of contractors we've approved, so a customer doesn't have to find someone after a storm. When an adjuster opens a claim, can your agent say which approved contractors could do that repair? It has to be the right trade, they have to work where the house is, and we have to have approved them at the time. If nobody fits, say so. Please don't stretch it.

A contractor fits a damaged part when all of these hold:

- **Trade:** one of their approved trades repairs that part, or something the part belongs to. A roofer approved for the roof can do shingles.
- **Area:** they serve the street's town, county or region.
- **Approval:** it was in force on the date of loss, first and last day included, and not paused that day. The day a pause ends counts as approved again.

Two damaged parts can need two contractors.

| File | One row is |
| --- | --- |
| `firms.csv` | a contractor |
| `trades.csv`, `trade_repairs.csv` | a trade, and a part it repairs |
| `firm_areas.csv` | a town, county or region a contractor serves |
| `approvals.csv` | one contractor approved for one trade, from one day to another |
| `approval_pauses.csv` | days an approval was on hold, for paperwork such as a late insurance certificate |

Places, parts and homes are the ones in `../records/`.

These firms are all made up. They're for finding who can do a repair and nothing else: the list says nothing about any firm that isn't on it, and it never joins to the review flag or to a person. Devon Price's line still holds.
