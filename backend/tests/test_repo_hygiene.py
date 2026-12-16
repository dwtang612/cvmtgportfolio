"""Guards against iCloud Drive leftovers in the source tree.

Until 2026-12-16 this repo lived under ~/Documents, which iCloud syncs. When git rewrote a
file (branch switch, pull), iCloud kept the old copy as "name 2.py", and pytest ran those
copies as extra tests, and coverage counted them, without any error. The repo now lives
outside iCloud; this test stays so that any sync service doing the same fails loudly.
"""

from __future__ import annotations

from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOTS = [BACKEND / "app", BACKEND / "tests", BACKEND.parent / "scripts"]


def test_no_icloud_duplicate_files():
    dupes = sorted(
        str(p.relative_to(BACKEND.parent))
        for root in ROOTS
        for p in root.rglob("* [0-9].*")
        if "__pycache__" not in p.parts
    )
    assert not dupes, (
        "iCloud duplicate files found; compare each with its original "
        "(git hash-object), then delete: " + ", ".join(dupes)
    )
