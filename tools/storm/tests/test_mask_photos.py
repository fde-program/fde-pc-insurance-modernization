"""Masking: metadata gone, boxes black, refusal without a masks entry, the agent check."""

import hashlib
import json
import shutil
import subprocess
import sys

import pytest
from conftest import TOOLS, make_photo
from mask_photos import MaskError, allowed_for_agent, mask_all
from PIL import Image


def test_facts_are_read_before_stripping(masked_env):
    facts = masked_env["report"]["facts"]["STORM-91-P01"]
    assert facts["taken"] == "2026:10:27 09:14:00"
    assert facts["taken_iso"] == "2026-10-27T09:14:00"
    assert facts["has_gps"] is True
    assert facts["gps"] == {"lat": 44.058333, "lon": -70.25}
    original = (masked_env["originals"] / "STORM-91-P01.jpg").read_bytes()
    assert facts["original_sha256"] == hashlib.sha256(original).hexdigest()
    on_disk = json.loads(masked_env["facts"].read_text())
    assert on_disk["STORM-91-P01"]["gps"]["lat"] == 44.058333


def test_photo_facts_file_is_not_in_the_masked_folder(masked_env):
    assert not (masked_env["masked"] / "photo_facts.json").exists()
    assert not masked_env["facts"].resolve().is_relative_to(masked_env["masked"].resolve())


def test_masked_copy_has_no_metadata_at_all(photo_env):
    make_photo(photo_env["originals"] / "STORM-92-P01.jpg", comment=b"taken by serial 12345")
    photo_env["write_masks"]({"STORM-92-P01": []})
    mask_all(photo_env["originals"], photo_env["masks"], photo_env["masked"], photo_env["facts"])
    original = (photo_env["originals"] / "STORM-92-P01.jpg").read_bytes()
    assert b"Exif" in original and b"serial 12345" in original  # the test image really has it
    data = (photo_env["masked"] / "STORM-92-P01.jpg").read_bytes()
    for marker in (b"Exif", b"serial 12345", b"MadeUpCam", b"ICC_PROFILE", b"http://ns.adobe.com"):
        assert marker not in data, marker
    with Image.open(photo_env["masked"] / "STORM-92-P01.jpg") as masked:
        assert len(masked.getexif()) == 0
        assert not {"exif", "icc_profile", "comment", "xmp"} & set(masked.info)


def test_listed_boxes_are_black_and_the_rest_is_kept(masked_env):
    with Image.open(masked_env["masked"] / "STORM-91-P01.jpg") as masked:
        for point in ((300, 200), (340, 225), (379, 249)):
            assert max(masked.getpixel(point)) < 30, point
        assert masked.getpixel((50, 50))[2] > 120
        assert masked.getpixel((385, 225))[2] > 120  # just outside the box


def test_photo_with_no_masks_entry_is_refused(photo_env):
    make_photo(photo_env["originals"] / "STORM-93-P01.jpg")
    make_photo(photo_env["originals"] / "STORM-93-P02.jpg")
    photo_env["write_masks"]({"STORM-93-P01": []})
    report = mask_all(
        photo_env["originals"], photo_env["masks"], photo_env["masked"], photo_env["facts"]
    )
    assert list(report["refused"]) == ["STORM-93-P02.jpg"]
    assert "STORM-93-P02" not in report["agent_inputs"]
    assert not (photo_env["masked"] / "STORM-93-P02.jpg").exists()
    listed = json.loads((photo_env["masked"] / "agent_inputs.json").read_text())
    assert list(listed) == ["STORM-93-P01"]


def test_empty_list_means_checked_nothing_to_hide(masked_env):
    assert "STORM-91-P02" in masked_env["report"]["agent_inputs"]
    assert masked_env["report"]["facts"]["STORM-91-P02"]["boxes_masked"] == 0


@pytest.mark.parametrize("box", [[10, 10, 5, 50], [500, 500, 600, 600], ["a", 1, 2, 3], [1, 2, 3]])
def test_a_bad_box_refuses_the_photo(photo_env, box):
    make_photo(photo_env["originals"] / "STORM-94-P01.jpg")
    photo_env["write_masks"]({"STORM-94-P01": [box]})
    report = mask_all(
        photo_env["originals"], photo_env["masks"], photo_env["masked"], photo_env["facts"]
    )
    assert "STORM-94-P01.jpg" in report["refused"]
    assert not (photo_env["masked"] / "STORM-94-P01.jpg").exists()


def test_box_with_a_reason_and_rotation_flag(photo_env):
    # Orientation 6 = the viewer turns it 90 degrees: a 400x300 file shows as 300x400.
    make_photo(photo_env["originals"] / "STORM-95-P01.jpg", orientation=6)
    photo_env["write_masks"]({"STORM-95-P01": [{"box": [0, 0, 100, 100], "why": "card"}]})
    mask_all(photo_env["originals"], photo_env["masks"], photo_env["masked"], photo_env["facts"])
    with Image.open(photo_env["masked"] / "STORM-95-P01.jpg") as masked:
        assert masked.size == (300, 400)
        assert max(masked.getpixel((50, 50))) < 30


def test_masked_folder_inside_originals_is_refused(photo_env):
    photo_env["write_masks"]({})
    with pytest.raises(MaskError):
        mask_all(
            photo_env["originals"],
            photo_env["masks"],
            photo_env["originals"] / "masked",
            photo_env["facts"],
        )


def test_agent_check_takes_masked_copies_only(masked_env):
    masked, inputs = masked_env["masked"], masked_env["report"]["agent_inputs"]
    assert allowed_for_agent(masked / "STORM-91-P01.jpg", inputs, masked)
    assert not allowed_for_agent(masked_env["originals"] / "STORM-91-P01.jpg", inputs, masked)
    # An original copied into the masked folder under its own name still fails: wrong hash.
    sneaky = masked / "STORM-91-P02.jpg"
    shutil.copy(masked_env["originals"] / "STORM-91-P02.jpg", sneaky)
    assert not allowed_for_agent(sneaky, inputs, masked)


def test_command_line_exit_code_and_summary(photo_env):
    make_photo(photo_env["originals"] / "STORM-96-P01.jpg")
    make_photo(photo_env["originals"] / "STORM-96-P02.jpg")
    photo_env["write_masks"]({"STORM-96-P01": []})
    result = subprocess.run(  # noqa: S603
        [
            sys.executable,
            str(TOOLS / "mask_photos.py"),
            "--photos",
            str(photo_env["originals"]),
            "--masks",
            str(photo_env["masks"]),
            "--out",
            str(photo_env["masked"]),
            "--facts",
            str(photo_env["facts"]),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    summary = json.loads(result.stdout)
    assert summary["masked"] == 1 and list(summary["refused"]) == ["STORM-96-P02.jpg"]


def test_max_side_shrinks_after_masking(photo_env):
    make_photo(
        photo_env["originals"] / "STORM-97-P01.jpg", size=(2000, 1000), card=(1800, 800, 1990, 990)
    )
    photo_env["write_masks"]({"STORM-97-P01": [[1800, 800, 1990, 990]]})
    mask_all(
        photo_env["originals"],
        photo_env["masks"],
        photo_env["masked"],
        photo_env["facts"],
        max_side=1000,
    )
    with Image.open(photo_env["masked"] / "STORM-97-P01.jpg") as masked:
        assert masked.size == (1000, 500)
        assert max(masked.getpixel((945, 445))) < 40
