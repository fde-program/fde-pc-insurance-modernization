"""Storage keeps originals away from agents, and the storm file away from the app's database."""

import os
import shutil
import sqlite3

import pytest
from storage import (
    NotAllowedForAgent,
    NotTheStormDatabase,
    adjuster_photo,
    agent_photo,
    agent_photos,
    allowed_for_agent,
    open_storm_db,
    sha256_bytes,
)


def test_agent_gets_the_masked_bytes_it_was_checked_on(masked_env):
    photo = agent_photo("STORM-01-P01", masked_env["masked"])
    assert photo.media_type == "image/jpeg"
    assert sha256_bytes(photo.data) == masked_env["report"]["agent_inputs"]["STORM-01-P01"]
    by_path = agent_photo(masked_env["masked"] / "STORM-01-P01.jpg", masked_env["masked"])
    assert by_path.data == photo.data


def test_agent_never_gets_an_original(masked_env):
    with pytest.raises(NotAllowedForAgent):
        agent_photo(masked_env["originals"] / "STORM-01-P01.jpg", masked_env["masked"])


def test_path_that_climbs_out_is_refused(masked_env):
    climb = masked_env["masked"] / ".." / ".." / "photos" / "STORM-01-P01.jpg"
    assert climb.exists()
    with pytest.raises(NotAllowedForAgent):
        agent_photo(climb, masked_env["masked"])


def test_symlink_to_an_original_is_refused(masked_env):
    link = masked_env["masked"] / "STORM-09-P01.jpg"
    os.symlink(masked_env["originals"] / "STORM-01-P01.jpg", link)
    with pytest.raises(NotAllowedForAgent):
        agent_photo(link, masked_env["masked"])


def test_unlisted_or_changed_copy_is_refused(masked_env):
    masked = masked_env["masked"]
    shutil.copy(masked / "STORM-01-P01.jpg", masked / "STORM-08-P01.jpg")  # not listed
    with pytest.raises(NotAllowedForAgent):
        agent_photo("STORM-08-P01", masked)
    with open(masked / "STORM-01-P02.jpg", "ab") as handle:  # edited after masking
        handle.write(b"\x00")
    with pytest.raises(NotAllowedForAgent):
        agent_photo("STORM-01-P02", masked)
    assert agent_photos(masked) == ["STORM-01-P01"]


def test_listing_file_itself_is_not_an_agent_input(masked_env):
    assert not allowed_for_agent(
        masked_env["masked"] / "agent_inputs.json", masked_dir=masked_env["masked"]
    )


def test_adjuster_view_gets_the_original(masked_env):
    path = adjuster_photo("STORM-01-P01", masked_env["originals"])
    assert path == (masked_env["originals"] / "STORM-01-P01.jpg").resolve()
    for bad in ("../STORM-01-P01", "a/b", ".hidden", ""):
        with pytest.raises(ValueError):
            adjuster_photo(bad, masked_env["originals"])
    with pytest.raises(FileNotFoundError):
        adjuster_photo("STORM-99-P99", masked_env["originals"])


def test_storm_file_refuses_the_apps_database(tmp_path):
    app_db = tmp_path / "loss-desk.db"
    conn = sqlite3.connect(app_db)
    conn.execute("CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE claims (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO claims VALUES (1)")
    conn.commit()
    conn.close()
    with pytest.raises(NotTheStormDatabase):
        open_storm_db(app_db)
    conn = sqlite3.connect(app_db)
    assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 1  # untouched
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"app_meta", "claims"}
    conn.close()
