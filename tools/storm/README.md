# Storm tools

Four small tools for the storm claims work. They are ready to use, so you can spend your time on the parts that are yours to build: the plain-code checks, the agents and the defense of each step.

| Tool | What it does |
| --- | --- |
| `mask_photos.py` | Blacks out the boxes a person listed for each photo, strips all metadata, and lists the masked copies an agent may read. Saves each photo's date taken and GPS for your plain-code checks. |
| `storage.py` | Keeps originals and masked copies apart: one function for agents (masked copies only), one for the adjuster's view (originals). |
| `job_runner.py` | A background queue. A new photo, a customer reply or a timed wake-up wakes a claim's review, runs your LangGraph graph, survives a crash and never runs the same evidence twice. Tracks tokens per claim and stops a claim at its cap. |
| `report.py` | The adjuster's page for one claim: each finding with approve, edit or reject-with-reason, the photos, and the timeline. Records every decision. |

They are local tools. They read the fixtures, write only under `.local/storm/` (already git-ignored), and keep their own SQLite file, `.local/storm/storm.sqlite`. They never open or change the app's database, and they refuse to open a file that holds the app's tables. Nothing here sends anything to a customer or to any outside service.

## Running them

Each tool is a single script that lists its own dependencies at the top, so the project's `pyproject.toml` stays as it is. Run any of them with:

```bash
uv run --script tools/storm/<tool>.py --help
```

`storage.py` and `report.py` use only the standard library, and `job_runner.py` loads LangGraph only when it runs a graph, so you can also import them from your own code:

```python
import sys

sys.path.insert(0, "tools/storm")
from storage import agent_photo
from report import save_findings
from job_runner import JobRunner, send_once
```

Pinned versions: Pillow 13.0.0 (masking), LangGraph 1.3.5 and langgraph-checkpoint-sqlite 3.2.0 (runner), pytest 8.4.2 (tests). The scripts with dependencies also set `exclude-newer = "2026-12-22"`, so the packages those pull in stay the same from one machine to the next. Python 3.11 or newer.

## 1. Masking photos

The storm photos are in `fixtures/claims_set/photos/` with `photos.manifest.json` and `masks.json`, from the Week 4 pack. If they're missing, the tool says so and stops.

```bash
uv run --script tools/storm/mask_photos.py
```

Defaults: originals from `fixtures/claims_set/photos/`, boxes from `masks.json` in that folder, masked copies to `.local/storm/masked/`, facts to `.local/storm/photo_facts.json`. Use `--photos`, `--masks`, `--out` and `--facts` to change them, and `--max-side 1000` to shrink each masked copy (after masking) so it costs fewer tokens.

`masks.json` maps each photo id to the boxes to black out, in pixels, as the photo looks in a viewer:

```json
{
  "STORM-91-P01": [[300, 200, 380, 250]],
  "STORM-91-P02": [],
  "STORM-92-P01": [{"box": [10, 40, 200, 120], "why": "car plate"}]
}
```

- An empty list means a person checked the photo and found nothing to hide.
- A photo with no entry at all is **refused**: nobody checked it, so it never gets a masked copy. The tool exits with code 1 and lists every refused photo.
- A box that is outside the photo or has no area refuses that photo too.

What you get:

- `.local/storm/masked/<photo id>.jpg`: the masked copy. No EXIF, no GPS, no camera details, no comments, no color profile. Only pixels.
- `.local/storm/masked/agent_inputs.json`: the SHA-256 of each masked copy. Nothing else in that folder counts as an agent input.
- `.local/storm/photo_facts.json`: for your plain-code checks only, never for an agent. Per photo: `taken` (EXIF date taken), `gps` (decimal latitude and longitude), `original_sha256` (the same file sent on two claims shows up as the same hash), size, and how many boxes were masked.

### What masking does NOT do

Read this before you tell anyone the photos are safe.

- It does not find anything by itself. It has no face, plate, card or text detection. A person looks at each photo and lists the boxes. In the fixture the sensitive details were planted, so their boxes are known.
- A real deployment needs a detector to propose boxes **and** a person to check them. Even then it misses things: text at an angle or partly hidden, a reflection in a window or a car, and details that are only sensitive in context, like a house number on a mailbox or a street sign that gives away the address.
- It does not judge the photo. Whether the damage is real, old or matches the story is your agents' and the adjuster's job.

Two ideas are notes for the second project, not this week: masking with a managed service such as Amazon Rekognition (faces and text found for you, still checked by a person), and matching near-duplicate photos (the same picture cropped, resized or re-saved, which an exact hash misses).

## 2. Storage

```python
from storage import agent_photo, adjuster_photo

photo = agent_photo("STORM-91-P01")  # masked copy only
photo.data, photo.media_type  # the exact bytes that were checked; base64 these
adjuster_photo("STORM-91-P01")  # path to the original, for the adjuster's view
```

`agent_photo` refuses (raises `NotAllowedForAgent`) an original, a file outside the masked folder, a path that climbs out of it, a link, a file not listed in `agent_inputs.json`, and a masked copy changed after masking. Send the model `photo.data`, not a file you open again, so what the model sees is what was checked.

```bash
uv run --script tools/storm/storage.py list          # photo ids an agent may read
uv run --script tools/storm/storage.py check PATH    # ALLOWED or REFUSED, with the reason
```

Your test for "an unmasked original can't reach an agent" should call your own agent's loading path with an original and show it is refused.

## 3. The job runner

```bash
# queue evidence (photos must be masked copies)
uv run --script tools/storm/job_runner.py enqueue --claim RB-0001 --photo STORM-90-P02
uv run --script tools/storm/job_runner.py enqueue --replies fixtures/claims_set/storm/customer_replies.jsonl
uv run --script tools/storm/job_runner.py enqueue --claim RB-0002 --wake 2026-11-04

# run them through your graph, or the built-in example first
uv run --script tools/storm/job_runner.py run --graph example
uv run --with langchain-anthropic==<your version> --script tools/storm/job_runner.py run --graph my_review.graph:build

uv run --script tools/storm/job_runner.py status
```

Use the submission id (`RB-0001`) as the claim, since your app's claim numbers differ from other forks.

**Jobs.** One row per claim and event key, `UNIQUE(claim, event_key)`:

| Event | Key |
| --- | --- |
| a photo | `photo:` + its masked copy's SHA-256 |
| a customer reply | `reply:` + the reply's id (for the fixture file: `RB-0001:after-1`) |
| a timed wake-up | `wake:` + the day, once per claim per day |
| a finding the adjuster sent back | `return:` + finding id + which return (from `report.py`) |

Queueing the same evidence again adds nothing.

**Your graph.** `--graph module.path:name` points at either an uncompiled `StateGraph` or a function that takes a checkpointer and returns a compiled graph. Each job starts with this input; add the keys to your state:

```python
from job_runner import JobInput  # job_id, claim, event_kind, event_key, payload


class Review(JobInput, total=False):
    evidence_notes: list[str]
```

Each job runs on its own thread, `job-<id>`, with a SqliteSaver checkpointer in the same file, and with `durability="sync"`, so each step's checkpoint is saved before the next step starts. (LangGraph's default saves in the background; a crash right after a step can then lose that step's checkpoint and redo it. The tests caught exactly that.) If you keep a claim's history across events, keep it in your own store and read it in your first step.

**Crash and resume.** If the process dies, the job stays "running". The next `run` sees that the process holding it is gone (or its 15 minute lease ran out) and runs it again on the same thread. LangGraph picks up after the last step that finished, so finished steps are not redone. A job whose graph already finished is just marked done.

> **A step that crashed partway runs again from its start.** LangGraph saves between steps, not inside one. So anything with an effect outside the graph, above all a message to the customer, must be safe to repeat. Wrap every send in `send_once`:
>
> ```python
> from job_runner import send_once
> result = send_once(f"{claim}:evidence-request:{n}", my_send_function, message_text, claim=claim)
> ```
>
> `send_once` writes the key to the same SQLite file before it sends and marks it sent after, and never sends the same key twice. If an earlier try crashed or raised between the two, it does not guess: it returns `needs_check`, `status` lists it, and a person checks before running `job_runner.py forget-send KEY`.

**Pausing for a person.** If your graph calls `interrupt()`, the job is marked "waiting". `job_runner.py resume JOB_ID --value '{"approved": true}'` hands the answer back and the next `run` continues.

**Errors.** A step that raises is retried from its checkpoint, up to `--max-attempts` (3), then marked failed with the error. `retry JOB_ID` queues a failed or capped job again.

**Cost per claim.** Every model call made through LangChain inside a job is counted against its claim (input and output tokens, and dollars if you pass `--price-in` and `--price-out` per million tokens). With a cap (`--cap-tokens`, default 100,000 per claim, `0` for none, or `--cap-usd`), a claim at or over its cap gets no more model calls: the call that crosses the cap finishes, the next one is refused, and the job is marked "capped". Other claims keep running. `status` shows the spend for each claim. If you call a model some other way, record it with `record_usage(claim, input_tokens, output_tokens)`.

## 4. The adjuster report

Your steps write typed findings; the report lays them out. It never calls a model.

```python
from report import save_findings, add_timeline, add_photos

save_findings(
    "RB-0001",
    [
        {
            "id": "photo-dark",
            "kind": "evidence",
            "step": "evidence",
            "text": "STORM-90-P01 doesn't show the damaged area.",
            "source": "STORM-90-P01",
        },
    ],
)
add_timeline("RB-0001", [{"at": "2026-10-30T09:12", "text": "Report received", "source": "intake"}])
add_photos("RB-0001", ["STORM-90-P01"])
```

- `kind` is `evidence`, `fraud_flag` or `policy_note`. `source` is the photo, paper or clause the finding rests on. `step` is the step that wrote it.
- Keep each finding's `id` the same every time the step runs (for example, name the check, not the run). Edits and decisions are tied to it.
- You can also load a JSON file: `report.py load findings.json` with `{"claim", "findings", "timeline", "photos"}`.

```bash
uv run --script tools/storm/report.py serve --adjuster "Eli Brooks"   # http://127.0.0.1:8777/
uv run --script tools/storm/report.py render --claim RB-0001 --out .local/storm/RB-0001.html
uv run --script tools/storm/report.py show --claim RB-0001
```

`serve` listens on 127.0.0.1 only. `render` writes a read-only copy without forms.

What the adjuster can do with each finding:

- **Approve.**
- **Edit.** The edit is stored as an overlay keyed by the finding id. When the step runs again, the adjuster's text still wins; the step's newer text is shown under it.
- **Reject with a reason.** The finding goes back to its step as a `return` job in the queue, with the reason in its payload. That happens at most twice per finding. The third rejection stays with the adjuster: the finding is marked rejected and nothing is sent back. Route `event_kind == "return"` in your graph to the step named in `payload["step"]`.

When a step writes new text for a finding the adjuster had approved, it goes back to "needs your decision", with a note.

A decision on a finding is not a decision on the claim. Only the adjuster changes the claim's state, in the app.

The page has no outside assets and no scripts, escapes every finding as untrusted text, labels every field, works from the keyboard, and keeps text contrast high. The originals link is on the adjuster's page only.

## Tests

```bash
uv run --script tools/storm/tests/run_tests.py
```

This runs the tools' own tests (47) in their own environment, apart from the app's tests. They build made-up images and SQLite files in a temporary folder; no real photo, network or model is used. They cover masking (metadata gone, boxes black, refusals, the agent check), storage keeping originals from agents, the runner (dedupe, a real crash and resume, the per-claim cap, interrupts, retries) and `send_once`, and the report (decisions, the two-return limit, edits surviving a rerun, the page and the local server).
