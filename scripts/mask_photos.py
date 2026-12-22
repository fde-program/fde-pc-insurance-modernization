"""Black out private details in photos and strip their metadata, before any model sees them.

    uv add pillow      # once
    uv run python -m scripts.mask_photos PHOTOS_FOLDER MASKS_JSON OUT_FOLDER

- Every box listed for a photo in the masks file is filled solid, and the copy is saved with no
  metadata at all: no date, no position, no camera serial number.
- A photo that isn't in the masks file is refused, even if there is nothing to hide. A person has to
  say "checked, nothing to hide" with an empty list before a photo can reach an agent.
- `photo_facts.json` keeps each photo's date and whether it carried a position, for plain checks.
- `agent_inputs.json` lists the fingerprint of every masked copy. Accept only those in your agent's
  loader and an original can't slip through by mistake.

It doesn't find faces, plates or cards by itself: the boxes were placed by hand. A real system needs
a detector and a person's check, and would still miss text at an angle or in a reflection.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from PIL import ExifTags, Image, ImageDraw

GPS_TAG = 34853


def facts(image: Image.Image) -> dict:
    exif = image.getexif()
    names = {ExifTags.TAGS.get(tag, tag): value for tag, value in exif.items()}
    taken = exif.get_ifd(ExifTags.IFD.Exif).get(ExifTags.Base.DateTimeOriginal)
    taken = taken or names.get("DateTimeOriginal") or names.get("DateTime")
    return {"taken": taken, "has_position": GPS_TAG in exif}


def mask_all(source: Path, masks_file: Path, out: Path) -> dict:
    masks = json.loads(masks_file.read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"facts": {}, "agent_inputs": {}, "refused": []}
    for path in sorted([*source.glob("*.jpg"), *source.glob("*.png")]):
        if path.stem not in masks:
            report["refused"].append(path.name)
            continue
        with Image.open(path) as image:
            report["facts"][path.stem] = facts(image)
            clean = Image.new("RGB", image.size)  # a fresh image carries no metadata
            clean.paste(image.convert("RGB"))
        draw = ImageDraw.Draw(clean)
        for box in masks[path.stem]:  # left, top, right, bottom, in pixels
            draw.rectangle(box, fill=(0, 0, 0))
        copy = out / f"{path.stem}.jpg"
        clean.save(copy, "JPEG", quality=88)
        report["agent_inputs"][path.stem] = hashlib.sha256(copy.read_bytes()).hexdigest()
    for name in ("facts", "agent_inputs"):
        file = out / ("photo_facts.json" if name == "facts" else f"{name}.json")
        file.write_text(json.dumps(report[name], indent=1) + "\n", encoding="utf-8")
    return report


def allowed_for_agent(path: Path, agent_inputs: dict) -> bool:
    return hashlib.sha256(path.read_bytes()).hexdigest() in agent_inputs.values()


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    result = mask_all(*(Path(value) for value in sys.argv[1:]))
    print(f"{len(result['agent_inputs'])} masked. Refused: {result['refused'] or 'none'}.")
