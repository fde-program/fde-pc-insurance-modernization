from __future__ import annotations

import json

import pytest

pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

from scripts.mask_photos import GPS_TAG, allowed_for_agent, mask_all  # noqa: E402


def test_masked_copies_hide_the_box_and_carry_nothing_else(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    image = Image.new("RGB", (400, 300), (120, 140, 160))
    ImageDraw.Draw(image).rectangle([300, 200, 380, 250], fill=(250, 250, 250))
    exif = Image.Exif()
    exif[306] = "2026:10:27 09:14:00"
    exif[GPS_TAG] = {1: "N", 2: (44.0, 3.0, 0.0)}
    image.save(photos / "listed.jpg", exif=exif)
    Image.new("RGB", (200, 200)).save(photos / "unlisted.jpg")
    masks = tmp_path / "masks.json"
    masks.write_text(json.dumps({"listed": [[300, 200, 380, 250]]}), encoding="utf-8")

    report = mask_all(photos, masks, tmp_path / "masked")

    assert report["facts"]["listed"] == {"taken": "2026:10:27 09:14:00", "has_position": True}
    assert report["refused"] == ["unlisted.jpg"]
    with Image.open(tmp_path / "masked" / "listed.jpg") as copy:
        assert len(copy.getexif()) == 0
        assert max(copy.getpixel((340, 225))) < 30
        assert copy.getpixel((50, 50))[2] > 120
    assert not allowed_for_agent(photos / "listed.jpg", report["agent_inputs"])
    assert allowed_for_agent(tmp_path / "masked" / "listed.jpg", report["agent_inputs"])
