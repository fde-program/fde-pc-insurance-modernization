"""Shared helpers for the storm tools' tests. Everything lives in pytest's tmp_path."""

import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

GPS_IFD = 0x8825
EXIF_IFD = 0x8769


def make_photo(
    path: Path,
    size=(400, 300),
    color=(120, 140, 160),
    card=None,
    taken="2026:10:27 09:14:00",
    gps=(44.0, 3.0, 30.0),
    orientation=None,
    comment=None,
) -> Path:
    """A made-up storm photo: flat color, an optional white "card", EXIF date and GPS."""
    img = Image.new("RGB", size, color)
    if card:
        ImageDraw.Draw(img).rectangle(card, fill=(250, 250, 250))
    exif = Image.Exif()
    exif[0x0132] = "2026:10:30 08:00:00"  # DateTime (IFD0)
    exif[0x010F] = "MadeUpCam"  # Make
    exif[0x0131] = "MadeUpCam firmware 1.0 serial 12345"  # Software
    if orientation:
        exif[0x0112] = orientation
    if taken:
        exif.get_ifd(EXIF_IFD)[0x9003] = taken  # DateTimeOriginal
    if gps:
        exif.get_ifd(GPS_IFD).update({1: "N", 2: gps, 3: "W", 4: (70.0, 15.0, 0.0)})
    kwargs = {"exif": exif}
    if comment:
        kwargs["comment"] = comment
    img.save(path, "JPEG", quality=95, **kwargs)
    return path


@pytest.fixture
def photo_env(tmp_path):
    """originals/, masks.json, masked/ and facts path in a temporary folder."""
    originals = tmp_path / "photos"
    originals.mkdir()
    env = {
        "root": tmp_path,
        "originals": originals,
        "masks": tmp_path / "masks.json",
        "masked": tmp_path / "local" / "masked",
        "facts": tmp_path / "local" / "photo_facts.json",
        "db": tmp_path / "local" / "storm.sqlite",
    }

    def write_masks(data: dict) -> None:
        env["masks"].write_text(json.dumps(data))

    env["write_masks"] = write_masks
    return env


@pytest.fixture
def masked_env(photo_env):
    """Two photos masked and listed: STORM-91-P01 (one box) and STORM-91-P02 (checked, empty)."""
    from mask_photos import mask_all

    make_photo(photo_env["originals"] / "STORM-91-P01.jpg", card=(300, 200, 380, 250))
    make_photo(photo_env["originals"] / "STORM-91-P02.jpg", color=(90, 60, 40))
    photo_env["write_masks"]({"STORM-91-P01": [[300, 200, 380, 250]], "STORM-91-P02": []})
    photo_env["report"] = mask_all(
        photo_env["originals"], photo_env["masks"], photo_env["masked"], photo_env["facts"]
    )
    return photo_env
