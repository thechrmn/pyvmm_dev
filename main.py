"""main.py - videos (.avi/.mp4/.mov, files or folders) -> one JSON file per video.

    python main.py VIDEOS... [-o OUT_DIR] [--schema bestmeta_schema.json]

OUT_DIR/<video file name>.json, e.g. trial_1.mp4 -> trial_1.mp4.json (the extension is kept, so trial_1.mp4
and trial_1.avi do not overwrite each other). Subfolders of an input folder are mirrored in OUT_DIR.
"""
import argparse
import json
import sys
from pathlib import Path

import read_1
import read_2

VIDEO_EXTENSIONS = (".avi", ".mp4", ".mov")


def find_videos(inputs: list[str]) -> list[tuple[Path, Path]]:
    """(video, output path relative to OUT_DIR). Folders are searched recursively, extensions case-insensitively."""
    found = []
    for item in map(Path, inputs):
        files = sorted(item.rglob("*")) if item.is_dir() else [item]
        for f in files:
            if f.suffix.lower() in VIDEO_EXTENSIONS and not f.is_dir():
                rel = f.relative_to(item) if item.is_dir() else Path(f.name)
                found.append((f, rel.with_name(rel.name + ".json")))
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("-o", "--out", default="metadata", help="output folder (default: metadata)")
    parser.add_argument("--schema", default=Path(__file__).with_name("bestmeta_schema.json"))
    args = parser.parse_args()

    videos = find_videos(args.inputs)
    targets = [str(rel).lower() for _, rel in videos]  # Windows file names are case-insensitive
    clashes = sorted({t for t in targets if targets.count(t) > 1})
    if clashes:
        sys.exit(f"two inputs would write the same output file: {clashes} - run them separately")

    validator = read_2.load_validator(args.schema)
    out_dir = Path(args.out)
    with read_1.exiftool_session() as et:
        for video, rel in videos:
            meta, library_errors = read_1.extract(str(video), et)
            schema_errors = read_2.check(meta, validator)
            record = {"file": str(video), "hardware_and_acquisition": meta,
                      "library_errors": library_errors, "schema_errors": schema_errors}
            target = out_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"{len(library_errors)} library / {len(schema_errors)} schema errors  {target}")

    print(f"wrote {len(videos)} JSON files to {out_dir}")


if __name__ == "__main__":
    main()
