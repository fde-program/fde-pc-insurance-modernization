# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow==13.0.0"]
#
# [tool.uv]
# exclude-newer = "2026-12-22T00:00:00Z"
# ///
"""Mask storm photos before any agent sees them.

Run it (defaults shown):

    uv run --script tools/storm/mask_photos.py \\
        --photos fixtures/claims_set/photos \\
        --masks  fixtures/claims_set/photos/masks.json \\
        --out    .local/storm/masked \\
        --facts  .local/storm/photo_facts.json

What it does:
  1. Reads each photo's date taken and GPS position from its EXIF, plus the SHA-256 of the
     original, into photo_facts.json. That file is for your plain-code checks (taken before
     the loss, taken far from the property, the same file on two claims). It is never an
     agent input.
  2. Writes a masked copy of each photo: every box listed for it in masks.json is filled
     solid black, and the copy is saved with no metadata at all (no EXIF, no GPS, no camera
     serial, no comments, no color profile).
  3. Refuses a photo that has no entry in masks.json. An empty list is fine: it means a
     person checked the photo and found nothing to hide. A missing entry means nobody did.
  4. Writes agent_inputs.json next to the masked copies: the SHA-256 of each one. The loader
     in storage.py lets an agent read a file only if its hash is on that list.

masks.json: {"STORM-01-P01": [[x0, y0, x1, y1], ...], "STORM-01-P02": [], ...}
A box may also be {"box": [x0, y0, x1, y1], "why": "card"}. Coordinates are pixels in the
photo as a viewer shows it (after the camera's rotation flag is applied), left/top inclusive.

What it does NOT do: find faces, plates, cards or mail by itself. A person lists the boxes.
See tools/storm/README.md for what a real deployment needs.

Exit code is 1 if any photo was refused, so a script or CI step can stop on it.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from PIL import ExifTags, Image, ImageDraw, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import (  # noqa: E402
    AGENT_INPUTS_NAME,
    MASKED_DIR,
    ORIGINALS_DIR,
    PHOTO_SUFFIXES,
    STORM_DIR,
    sha256_bytes,
    sha256_file,
)
from storage import allowed_for_agent as _allowed_for_agent  # noqa: E402

GPS_TAG = 0x8825  # 34853, the GPS IFD
EXIF_IFD = 0x8769  # 34665, where cameras put DateTimeOriginal
DATE_TIME = 0x0132  # 306, IFD0 "DateTime" (last changed)
DATE_TIME_ORIGINAL = 0x9003  # 36867
DEFAULT_MASKS = ORIGINALS_DIR / "masks.json"
DEFAULT_FACTS = STORM_DIR / "photo_facts.json"
JPEG_QUALITY = 88


class MaskError(ValueError):
    """A masks.json entry that cannot be applied safely."""


def _to_float(value) -> float:
    try:
        return float(value)
    except TypeError:
        num, den = value
        return float(num) / float(den)


def _dms_to_decimal(dms, ref) -> float | None:
    try:
        degrees, minutes, seconds = (_to_float(v) for v in dms)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    value = degrees + minutes / 60 + seconds / 3600
    if str(ref).upper() in ("S", "W"):
        value = -value
    return round(value, 6)


def _iso(stamp: str | None) -> str | None:
    if not stamp:
        return None
    try:
        return datetime.strptime(str(stamp).strip(), "%Y:%m:%d %H:%M:%S").isoformat()
    except ValueError:
        return None


def read_facts(img: Image.Image, original_bytes: bytes) -> dict:
    """Date taken, GPS and file hash, read before anything is stripped."""
    exif = img.getexif()
    exif_ifd = exif.get_ifd(EXIF_IFD) if EXIF_IFD in exif else {}
    gps_ifd = exif.get_ifd(GPS_TAG) if GPS_TAG in exif else {}
    taken = exif_ifd.get(DATE_TIME_ORIGINAL) or exif.get(DATE_TIME_ORIGINAL)
    changed = exif.get(DATE_TIME)
    gps_names = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
    lat = lon = None
    if "GPSLatitude" in gps_names and "GPSLongitude" in gps_names:
        lat = _dms_to_decimal(gps_names["GPSLatitude"], gps_names.get("GPSLatitudeRef", "N"))
        lon = _dms_to_decimal(gps_names["GPSLongitude"], gps_names.get("GPSLongitudeRef", "E"))
    return {
        "taken": str(taken) if taken else None,
        "taken_iso": _iso(taken),
        "last_changed": str(changed) if changed else None,
        "has_gps": bool(gps_ifd),
        "gps": {"lat": lat, "lon": lon} if lat is not None and lon is not None else None,
        "original_sha256": sha256_bytes(original_bytes),
        "width": img.width,
        "height": img.height,
    }


def _boxes(entry, photo_id: str, size: tuple[int, int]) -> list[tuple[int, int, int, int]]:
    if not isinstance(entry, list):
        raise MaskError(f"{photo_id}: masks entry must be a list of boxes")
    width, height = size
    boxes = []
    for item in entry:
        box = item.get("box") if isinstance(item, dict) else item
        if not (isinstance(box, list | tuple) and len(box) == 4):
            raise MaskError(f"{photo_id}: a box must be [x0, y0, x1, y1], got {item!r}")
        try:
            x0, y0, x1, y1 = (int(round(float(v))) for v in box)
        except (TypeError, ValueError) as exc:
            raise MaskError(f"{photo_id}: box values must be numbers, got {box!r}") from exc
        if x1 <= x0 or y1 <= y0:
            raise MaskError(f"{photo_id}: box {box!r} has no area")
        if x1 <= 0 or y1 <= 0 or x0 >= width or y0 >= height:
            raise MaskError(f"{photo_id}: box {box!r} is outside the {width}x{height} photo")
        boxes.append((max(0, x0), max(0, y0), min(width, x1), min(height, y1)))
    return boxes


def mask_one(src: Path, boxes_entry, dest: Path, max_side: int | None = None) -> dict:
    """Mask one photo. Returns its facts. Writes dest with no metadata."""
    original_bytes = src.read_bytes()
    with Image.open(src) as opened:
        opened.load()
        facts = read_facts(opened, original_bytes)
        upright = ImageOps.exif_transpose(opened)
    boxes = _boxes(boxes_entry, src.stem, upright.size)
    clean = Image.new("RGB", upright.size)  # a fresh image carries no metadata
    clean.paste(upright.convert("RGB"))
    draw = ImageDraw.Draw(clean)
    for x0, y0, x1, y1 in boxes:
        draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=(0, 0, 0))
    if max_side and max(clean.size) > max_side:
        clean.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)  # after masking
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    # No exif=, icc_profile= or comment= arguments: nothing but pixels is written.
    clean.save(tmp, "JPEG", quality=JPEG_QUALITY, optimize=True)
    tmp.replace(dest)
    facts["boxes_masked"] = len(boxes)
    return facts


def mask_all(
    photos_dir: Path = ORIGINALS_DIR,
    masks_file: Path = DEFAULT_MASKS,
    out_dir: Path = MASKED_DIR,
    facts_file: Path = DEFAULT_FACTS,
    max_side: int | None = None,
) -> dict:
    """Mask every photo in photos_dir. Returns {"facts", "agent_inputs", "refused"}."""
    photos_dir, out_dir, facts_file = Path(photos_dir), Path(out_dir), Path(facts_file)
    if out_dir.resolve() == photos_dir.resolve() or out_dir.resolve().is_relative_to(
        photos_dir.resolve()
    ):
        raise MaskError("the masked folder must be outside the originals folder")
    masks = json.loads(Path(masks_file).read_text(encoding="utf-8"))
    if not isinstance(masks, dict):
        raise MaskError(f"{masks_file} must be an object of photo id to a list of boxes")
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict = {"facts": {}, "agent_inputs": {}, "refused": {}}
    photos = sorted(p for p in photos_dir.iterdir() if p.suffix.lower() in PHOTO_SUFFIXES)
    for src in photos:
        photo_id = src.stem
        if photo_id not in masks:
            report["refused"][src.name] = "no masks.json entry: nobody has checked this photo"
            continue
        dest = out_dir / f"{photo_id}.jpg"
        try:
            facts = mask_one(src, masks[photo_id], dest, max_side=max_side)
        except (MaskError, OSError) as exc:
            report["refused"][src.name] = str(exc)
            if dest.exists():
                dest.unlink()  # never leave a half-checked copy behind
            continue
        report["facts"][photo_id] = facts
        report["agent_inputs"][photo_id] = sha256_file(dest)
    facts_file.parent.mkdir(parents=True, exist_ok=True)
    facts_file.write_text(json.dumps(report["facts"], indent=1, sort_keys=True), encoding="utf-8")
    (out_dir / AGENT_INPUTS_NAME).write_text(
        json.dumps(report["agent_inputs"], indent=1, sort_keys=True), encoding="utf-8"
    )
    return report


def allowed_for_agent(
    path: Path | str, agent_inputs: dict | None = None, masked_dir: Path = MASKED_DIR
) -> bool:
    """True only for a masked copy listed in agent_inputs.json (same check as storage.py)."""
    return _allowed_for_agent(path, agent_inputs, masked_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mask storm photos before any agent sees them.")
    parser.add_argument("--photos", type=Path, default=ORIGINALS_DIR, help="originals folder")
    parser.add_argument("--masks", type=Path, default=None, help="masks.json (default: in photos)")
    parser.add_argument("--out", type=Path, default=MASKED_DIR, help="masked copies folder")
    parser.add_argument("--facts", type=Path, default=DEFAULT_FACTS, help="photo_facts.json")
    parser.add_argument(
        "--max-side",
        type=int,
        default=None,
        help="shrink the masked copy so its long side is at most this many pixels",
    )
    args = parser.parse_args(argv)
    masks = args.masks or (args.photos / "masks.json")
    if not args.photos.is_dir():
        print(f"No photos folder at {args.photos}. The storm photos are not in the repo yet.")
        return 2
    if not masks.is_file():
        print(f"No masks file at {masks}. Every photo needs an entry before it can be masked.")
        return 2
    report = mask_all(args.photos, masks, args.out, args.facts, args.max_side)
    print(
        json.dumps(
            {
                "masked": len(report["agent_inputs"]),
                "refused": report["refused"],
                "masked_folder": str(args.out),
                "facts_file": str(args.facts),
            },
            indent=1,
        )
    )
    return 1 if report["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
