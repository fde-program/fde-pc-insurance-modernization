from app.config import Settings
from app.seed import seed_database

if __name__ == "__main__":
    settings = Settings.from_env()
    # A reset recreates the world: stale schema generations in the local file are
    # not preserved, and the dispatch ledger restarts with the seeded history.
    settings.database_path.unlink(missing_ok=True)
    settings.outbox_ledger_path.unlink(missing_ok=True)
    seed_database(settings.database_path, force=True, book=settings.claims_book)
    print(f"Reset local database at {settings.database_path}")
