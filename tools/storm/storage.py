# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Local storage for storm photos: originals for the adjuster, masked copies for agents.

Two folders, kept apart on purpose:

  fixtures/claims_set/photos/   the originals, exactly as the customer sent them.
                                Read-only here. Only the adjuster's view opens them.
  .local/storm/masked/          masked copies with no metadata, written by mask_photos.py,
                                plus agent_inputs.json, the SHA-256 of every copy.

Two functions keep them apart:

  agent_photo(photo)     for anything that feeds a model. Returns a masked copy's bytes only
                         when the file sits in the masked folder AND its SHA-256 is listed in
                         agent_inputs.json. An original, a renamed original, a file edited
                         after masking, or a path that climbs out of the folder is refused.
  adjuster_photo(photo)  for the adjuster's view. Returns the original's path.

It also opens the storm tools' own SQLite file (open_storm_db, default
.local/storm/storm.sqlite), which the job runner and the adjuster report share. That file is
apart from the app's database, and open_storm_db refuses a file that holds the app's tables.

Nothing here sends, uploads or copies a file anywhere. Everything stays on this machine.
This file uses only the Python standard library, so your app can import it as is:

    import sys; sys.path.insert(0, "tools/storm")
    from storage import agent_photo, adjuster_photo

Command line:
    uv run --script tools/storm/storage.py list
    uv run --script tools/storm/storage.py check .local/storm/masked/STORM-91-P01.jpg
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ORIGINALS_DIR = REPO_ROOT / "fixtures" / "claims_set" / "photos"
STORM_DIR = REPO_ROOT / ".local" / "storm"
MASKED_DIR = STORM_DIR / "masked"
AGENT_INPUTS_NAME = "agent_inputs.json"
PHOTO_SUFFIXES = (".jpg", ".jpeg", ".png")

MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


class NotAllowedForAgent(PermissionError):
    """Raised when something that is not a listed masked copy is offered to an agent."""


@dataclass(frozen=True)
class AgentPhoto:
    """A masked copy that passed the check. `data` is exactly the bytes that were hashed."""

    photo_id: str
    path: Path
    sha256: str
    media_type: str
    data: bytes


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def load_agent_inputs(masked_dir: Path = MASKED_DIR) -> dict[str, str]:
    """Photo id -> SHA-256 of its masked copy. Empty if mask_photos.py has not run."""
    listing = Path(masked_dir) / AGENT_INPUTS_NAME
    if not listing.exists():
        return {}
    data = json.loads(listing.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{listing} should be an object of photo id to SHA-256")
    return {str(k): str(v) for k, v in data.items()}


def allowed_for_agent(
    path: Path | str,
    agent_inputs: dict[str, str] | None = None,
    masked_dir: Path = MASKED_DIR,
) -> bool:
    """True only for a file inside the masked folder whose SHA-256 is listed for its photo id."""
    try:
        _check_agent_file(Path(path), agent_inputs, Path(masked_dir))
    except (NotAllowedForAgent, FileNotFoundError):
        return False
    return True


def _check_agent_file(
    path: Path, agent_inputs: dict[str, str] | None, masked_dir: Path
) -> tuple[str, bytes]:
    masked_root = masked_dir.resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(masked_root):
        raise NotAllowedForAgent(f"{path} is not in the masked folder {masked_dir}")
    if path.is_symlink() or resolved.suffix.lower() not in PHOTO_SUFFIXES:
        raise NotAllowedForAgent(f"{path} is not a masked photo")
    listed = load_agent_inputs(masked_dir) if agent_inputs is None else agent_inputs
    data = resolved.read_bytes()
    digest = sha256_bytes(data)
    expected = listed.get(resolved.stem)
    if expected is None:
        raise NotAllowedForAgent(f"{resolved.stem} is not listed in {AGENT_INPUTS_NAME}")
    if digest != expected:
        raise NotAllowedForAgent(
            f"{path} does not match its listed SHA-256 (changed after masking, or not masked)"
        )
    return digest, data


def agent_photo(photo: str | Path, masked_dir: Path = MASKED_DIR) -> AgentPhoto:
    """The only way a photo should reach a model: a listed masked copy, or an error.

    `photo` is a photo id such as "STORM-91-P01" or a path to a file in the masked folder.
    Use the returned `data` (for example, base64 it for the model call) rather than opening
    the path again, so the bytes you send are the bytes that were checked.
    """
    masked_dir = Path(masked_dir)
    path = _resolve_agent_path(photo, masked_dir)
    digest, data = _check_agent_file(path, None, masked_dir)
    resolved = path.resolve()
    return AgentPhoto(
        photo_id=resolved.stem,
        path=resolved,
        sha256=digest,
        media_type=MEDIA_TYPES[resolved.suffix.lower()],
        data=data,
    )


def _resolve_agent_path(photo: str | Path, masked_dir: Path) -> Path:
    text = str(photo)
    looks_like_id = os.sep not in text and "/" not in text and not Path(text).suffix
    if looks_like_id:
        return masked_dir / f"{text}.jpg"
    return Path(photo)


def agent_photos(masked_dir: Path = MASKED_DIR) -> list[str]:
    """Photo ids whose masked copy is listed and still matches its SHA-256."""
    masked_dir = Path(masked_dir)
    listed = load_agent_inputs(masked_dir)
    ok = []
    for photo_id in sorted(listed):
        if allowed_for_agent(masked_dir / f"{photo_id}.jpg", listed, masked_dir):
            ok.append(photo_id)
    return ok


def adjuster_photo(photo_id: str, originals_dir: Path = ORIGINALS_DIR) -> Path:
    """The original photo, for the adjuster's view only. Never pass this to a model."""
    if not photo_id or "/" in photo_id or "\\" in photo_id or photo_id.startswith("."):
        raise ValueError(f"not a photo id: {photo_id!r}")
    originals_dir = Path(originals_dir)
    for suffix in PHOTO_SUFFIXES:
        candidate = originals_dir / f"{photo_id}{suffix}"
        if candidate.is_file():
            resolved = candidate.resolve()
            if not resolved.is_relative_to(originals_dir.resolve()):
                raise ValueError(f"{photo_id} points outside {originals_dir}")
            return resolved
    raise FileNotFoundError(f"no original for {photo_id} in {originals_dir}")


STORM_DB = STORM_DIR / "storm.sqlite"


class NotTheStormDatabase(RuntimeError):
    """Raised when a path points at the app's own database instead of the storm tools' file."""


def open_storm_db(path: Path | str = STORM_DB) -> sqlite3.Connection:
    """Open the storm tools' own SQLite file (default .local/storm/storm.sqlite).

    The job runner, send_once and the adjuster report keep their tables here, apart from the
    app's database. This refuses a file that holds the app's tables, so a wrong path can never
    write into (or reset) the app's data. Nothing in the storm tools deletes app rows.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "app_meta" in tables or "claims" in tables:
        conn.close()
        raise NotTheStormDatabase(
            f"{path} holds the app's tables. The storm tools keep their own file; "
            f"use the default {STORM_DB.relative_to(REPO_ROOT)}"
        )
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    return conn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--masked", type=Path, default=MASKED_DIR, help="masked copies folder")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="photo ids an agent may read")
    check = sub.add_parser("check", help="say whether a file may reach an agent")
    check.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    if args.command == "list":
        ids = agent_photos(args.masked)
        print(json.dumps({"agent_may_read": ids, "count": len(ids)}, indent=1))
        return 0
    try:
        _check_agent_file(args.path, None, args.masked)
    except (NotAllowedForAgent, FileNotFoundError) as exc:
        print(f"REFUSED {args.path}: {exc}")
        return 1
    print(f"ALLOWED {args.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
