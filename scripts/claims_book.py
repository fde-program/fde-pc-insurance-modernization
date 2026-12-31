"""The claims book: 400 open claims and 1,600 decided ones, with the policies behind them.

    uv run python -m scripts.claims_book load      # add it to a database you already work in
    uv run python -m scripts.claims_book folder    # write every policy document to .local
    uv run python -m scripts.claims_book policy JVM-HO-83011 2024-01-05

A new database has the book already, so `load` is only for one you made before it was here. It
keeps a copy of your database first, only adds, and undoes itself if a row you had would change.
"""

from __future__ import annotations

import argparse

from app.claims_book import BookClash, add_book, policy_document, write_documents
from app.config import PROJECT_ROOT, Settings
from app.db import connect, transaction
from scripts.claims_set import Stop, back_up, fingerprint, ready_database

FOLDER = PROJECT_ROOT / ".local" / "policy_folder"


def load(settings: Settings) -> dict[str, int]:
    path = ready_database(settings)
    backup = back_up(path)
    with transaction(path) as connection:
        before = fingerprint(connection)
        try:
            added = add_book(connection)
        except BookClash as clash:
            raise Stop(str(clash)) from None
        if fingerprint(connection, before) != before:
            raise Stop("A row you already had would have changed, so the load was undone.")
    if not any(added.values()):
        backup.unlink()
        print("Already loaded. Nothing was added.")
        return added
    print(f"Copy of your database, from just before: {backup}")
    for table, count in added.items():
        print(f"  {table:<20} {count} added")
    print("Rows you already had: unchanged.")
    return added


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("load")
    commands.add_parser("folder")
    one = commands.add_parser("policy")
    one.add_argument("policy_number")
    one.add_argument("on", nargs="?", help="a day, like 2026-10-12. Today's term when left out")
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.command == "load":
        load(settings)
    elif args.command == "folder":
        print(f"{write_documents(FOLDER)} policy documents in {FOLDER}")
    else:
        day = args.on
        if day is None:
            with connect(ready_database(settings)) as connection:
                row = connection.execute(
                    "SELECT effective_date FROM policies WHERE policy_number = ?",
                    (args.policy_number,),
                ).fetchone()
            day = row["effective_date"] if row else ""
        document = policy_document(args.policy_number, day)
        if document is None:
            raise SystemExit("The claims book has no document for that policy on that day.")
        print(document, end="")


if __name__ == "__main__":
    main()
