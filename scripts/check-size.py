#!/usr/bin/env python3
"""Report how close the registry is to outgrowing one JSON file.

    python3 scripts/check-size.py

Each number is printed against the trigger in docs/SCALING.md that says what to do about
it. Reaching a trigger is a reason to plan, not a broken build, so it warns and still
exits 0. It exits 1 only when a file it measures is missing or unreadable.

Reads only. Standard library only.
"""
import gzip
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRIES = "data/entries.json"
DATASET = "api/_lib/dataset.js"

KB, MB = 1000, 1000 * 1000

# Change one of these, change the stage table in docs/SCALING.md.
DOWNLOAD_TRIGGER = 800 * KB   # stage 1: what every home page visit fetches, compressed
RESPONSE_TRIGGER = 3 * MB     # stage 2: Vercel refuses a function response over 4.5 MB
SOURCE_TRIGGER = 10 * MB      # stage 3: the file people edit, diff and merge


def read(path):
    with open(os.path.join(ROOT, path), "rb") as f:
        return f.read()


def dataset_rows(src):
    """The ENTRIES array out of dataset.js, which build-site.py writes as plain JSON."""
    start, end = "export const ENTRIES = Object.freeze(", ".map(Object.freeze));"
    i = src.index(start) + len(start)
    return json.loads(src[i:src.index(end, i)])


def show(n):
    return f"{n / MB:.1f} MB" if n >= MB else f"{n / KB:.0f} KB"


def main():
    try:
        raw = read(ENTRIES)
        count = len(json.loads(raw))
        rows = dataset_rows(read(DATASET).decode("utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"check-size: could not measure the registry: {e}")

    # Compact, because that is how api/_lib/http.js serialises a response.
    response = len(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    checks = [
        (1, f"{ENTRIES}, compressed download", len(gzip.compress(raw, 9)), DOWNLOAD_TRIGGER),
        (2, "/api/dataset, full response", response, RESPONSE_TRIGGER),
        (3, f"{ENTRIES}, on disk", len(raw), SOURCE_TRIGGER),
    ]

    print(f"Registry size: {count} entries.")
    for _, what, size, trigger in checks:
        print(f"  {what}: {show(size)} of {show(trigger)} ({size * 100 // trigger}%)")

    # The ::warning:: form is what puts the line on the pull request's checks page.
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "WARNING: "
    for stage, what, size, trigger in checks:
        if size >= trigger:
            print(f"{prefix}{what} has reached {show(size)} (trigger: {show(trigger)}). "
                  f"See stage {stage} in docs/SCALING.md.")


if __name__ == "__main__":
    main()
