#!/usr/bin/env python3
"""Give a fresh checkout PRISM inventory for every advertised destination.

`backend/app.db` is not committed, and the app's startup only loads the small Bali sample fixture. This
seeds the deterministic `full` dataset once, when the database holds nothing beyond that fixture. A database
that already has another destination is left alone, so re-running never discards existing data.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.db import create_tables, db_path  # noqa: E402
from app.prism.generator import run_seed_pipeline  # noqa: E402

FIXTURE_ONLY = {"Bali"}


def destinations() -> set[str]:
    with sqlite3.connect(db_path()) as conn:
        return {row[0] for row in conn.execute("SELECT DISTINCT destination FROM prism_canonical_properties")}


def main() -> int:
    create_tables()
    found = destinations()
    if not found <= FIXTURE_ONLY:
        return 0
    print("First run: loading sample PRISM inventory for 6 destinations (about 10 seconds) ...", flush=True)
    run_seed_pipeline(profile="full", seed=42, reference_date="2027-04-01", clean_prism_first=True, verbose=False)
    print(f"PRISM inventory ready: {', '.join(sorted(destinations()))}.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
