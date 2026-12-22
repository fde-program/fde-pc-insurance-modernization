"""Make the full records room: fixtures/claims_set/records/ plus many more rows, from a seed.

    uv run python -m scripts.records_bulk                  # 16,000 more homes
    uv run python -m scripts.records_bulk --homes 200000   # bigger, if you want to push it

The same number of homes always makes the same files, on any computer. It writes only to
`.local/records/`, and nothing goes into the app's database.

The new rows are made up, like the rest: more homes, jobs, batches, claims and decisions from
Juniper Vale's older files. There are no people, contractors or fraud flags in them. Some batches
are blended from two earlier ones, and many decisions lean on more than one earlier decision, so
two claims can be connected by more than one route.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from app.config import FIXTURES_DIR, PROJECT_ROOT

SOURCE = FIXTURES_DIR / "claims_set" / "records"
TARGET = PROJECT_ROOT / ".local" / "records"
HOMES = 16_000
MARK = "made-by-records-bulk.txt"
# What the default size should come to. A different answer means a file was changed.
EXPECTED = "0ec5aad7615f1a79b749cf5f6e268d644c58cc1f2cd4eddd3970eaf79ffecf53"
SEED = 20261029
# cause, part, clause when paid, clause when denied, how often
LOSSES = [
    ("gust", "shingles", "PERIL", "WEAR", 24),
    ("gust", "siding", "PERIL", "WEAR", 9),
    ("gust", "gutter", "PERIL", "WEAR", 6),
    ("wind-thrown limb", "fence", "LIMB", "NOTICE", 8),
    ("wind-thrown limb", "decking", "LIMB", "NEGLECT", 6),
    ("wind-driven rain", "ceiling", "OPENING", "OPENING", 9),
    ("hail", "shingles", "PERIL", "WEAR", 9),
    ("hail", "skylight", "PERIL", "WEAR", 3),
    ("supply line break", "supply line", "PERIL", "SEEP", 9),
    ("appliance hose", "floor", "PERIL", "SEEP", 6),
    ("water heater split", "water heater", "PERIL", "SEEP", 4),
    ("drain backup", "floor", "E208", "E208", 4),
    ("cooking fire", "cabinets", "PERIL", "DED", 3),
]


def read(name: str) -> list[dict]:
    with (SOURCE / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def make(homes: int) -> dict[str, list[tuple]]:
    """The extra rows, table by table, in the column order of the files they join."""
    pick = random.Random(SEED)  # noqa: S311
    rows: dict[str, list[tuple]] = {}
    streets = [row["place"] for row in read("places") if row["kind"] == "street"]
    products = [row["product"] for row in read("products")]
    home = [f"BH-{100001 + i}" for i in range(homes)]
    rows["homes"] = [(name, pick.choice(streets)) for name in home]

    # Batches in the order they were made. What is left of one is often worked into a later one.
    count, first = max(200, homes // 15), date(2010, 1, 4)
    made_on = [first + timedelta(days=5600 * i // count) for i in range(count)]
    batch = [f"{products[i % len(products)][3:5]}-{600001 + i}" for i in range(count)]
    rows["batches"] = [
        (batch[i], products[i % len(products)], made_on[i].isoformat()) for i in range(count)
    ]
    rows["batch_made_from"] = []
    for i in range(count):
        parents = pick.choices((0, 1, 2), (42, 38, 20))[0]
        earlier = {i - len(products) * pick.randint(1, 12) for _ in range(parents)}
        rows["batch_made_from"] += [(batch[i], batch[j]) for j in sorted(earlier) if j >= 0]
    rows["notices"], rows["notice_names"] = [], []
    for i, j in enumerate(sorted(pick.sample(range(count), max(20, count // 40)))):
        notice = f"MN-{9001 + i}"
        issued = made_on[j] + timedelta(days=pick.randint(200, 900))
        rows["notices"].append((notice, issued.isoformat(), "ACTIVE" if i % 6 else "WITHDRAWN"))
        rows["notice_names"].append((notice, batch[j]))
    rows["work"] = []
    for i in range(homes * 2):
        j = pick.randrange(count)
        done = min(made_on[j] + timedelta(days=pick.randint(40, 700)), date(2026, 6, 1))
        rows["work"].append((f"BW-{100001 + i}", pick.choice(home), done.isoformat(), batch[j]))

    # Claims in the order they were decided. A decision leans on earlier ones about the same clause.
    total, opened = homes * 14 // 10, date(2012, 1, 9)
    weights = [loss[4] for loss in LOSSES]
    rows["claims"], rows["decisions"], rows["decision_follows"] = [], [], []
    same_clause: dict[str, list[str]] = {}
    archive: dict[str, list[tuple[str, str]]] = {}
    for row in read("decisions"):
        name = row["clause"].split("@")[0]
        archive.setdefault(name, []).append((row["decided_on"], row["decision"]))
    for i in range(total):
        cause, part, yes, no, _ = pick.choices(LOSSES, weights)[0]
        lost = opened + timedelta(days=5300 * i // total)
        paid = pick.random() < 0.72
        claim, decision = f"BC-{100001 + i}", f"BD-{100001 + i}"
        cents = pick.randrange(40_000, 1_500_000, 500) if paid else 0
        status = "APPROVED" if paid else "DENIED"
        rows["claims"].append(
            (claim, pick.choice(home), lost.isoformat(), cause, part, status, cents)
        )
        clause = yes if paid else no
        edition = "07/19" if lost < date(2024, 1, 1) else "01/24"
        decided = (lost + timedelta(days=40)).isoformat()
        rows["decisions"].append((decision, claim, decided, status, f"{clause}@{edition}", ""))
        earlier, leans = same_clause.setdefault(clause, []), set()
        for _ in range(pick.choices((0, 1, 2, 3), (30, 40, 22, 8))[0]):
            back = 1 + int(pick.random() ** 2 * 150)
            if back <= len(earlier):
                leans.add(earlier[-back])
        if pick.random() < 0.02:
            older = [name for day, name in archive.get(clause, []) if day < decided]
            leans |= {older[-1 - pick.randrange(min(60, len(older)))]} if older else set()
        rows["decision_follows"] += [(decision, name) for name in sorted(leans)]
        earlier.append(decision)
    return rows


def write(homes: int, target: Path) -> tuple[dict[str, int], str]:
    """Write every table to a fresh folder, then put it in place in one move."""
    if target.exists() and not (target / MARK).exists():
        raise SystemExit(f"{target} holds files this command didn't make. Move them first.")
    extra, counts, digest = make(homes), {}, hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(prefix="records-", dir=target.parent))
    for source in sorted(SOURCE.glob("*.csv")):
        with source.open(encoding="utf-8", newline="") as handle:
            table = list(csv.reader(handle))
        table += extra.get(source.stem, [])
        with (fresh / source.name).open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle, lineterminator="\n").writerows(table)
        digest.update(source.name.encode() + (fresh / source.name).read_bytes())
        counts[source.stem] = len(table) - 1
    (fresh / MARK).write_text("Made by scripts/records_bulk.py. Safe to make again.\n")
    if target.exists():
        shutil.rmtree(target)
    fresh.replace(target)
    return counts, digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the full records room from a seed.")
    parser.add_argument("--homes", type=int, default=HOMES)
    homes = parser.parse_args(argv).homes
    counts, digest = write(homes, TARGET)
    for name in sorted(counts):
        print(f"  {name:<22} {counts[name]:>9,}")
    print(f"{sum(counts.values()):,} rows in {TARGET.relative_to(PROJECT_ROOT).as_posix()}/")
    if homes == HOMES and digest != EXPECTED:
        print("These files are not the ones everyone else gets.", file=sys.stderr)
        print("Was a file in fixtures/claims_set/records/ changed?", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
