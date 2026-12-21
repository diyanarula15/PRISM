#!/usr/bin/env python3
"""Give a fresh checkout PRISM inventory for every advertised destination.

`backend/app.db` is not committed, and the app's startup only loads the small Bali sample fixture. This
seeds the deterministic `full` dataset once, when the database holds nothing beyond that fixture. The World Heritage collection is additive on existing databases.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.db import create_tables, db_path  # noqa: E402
from app.prism.generator import run_seed_pipeline  # noqa: E402
from app.services.prism_ingestion import ensure_heritage_catalogue  # noqa: E402
from app.services.supplier_tours import DEFAULT_ARCHIVE, ensure_supplier_data  # noqa: E402

FIXTURE_ONLY = {"Bali"}


def destinations() -> set[str]:
    with sqlite3.connect(db_path()) as conn:
        return {row[0] for row in conn.execute("SELECT DISTINCT destination FROM prism_canonical_properties")}


def main() -> int:
    create_tables()
    found = destinations()
    if found <= FIXTURE_ONLY:
        print("Loading sample PRISM inventory for 6 destinations ...", flush=True)
        run_seed_pipeline(profile="full", seed=42, reference_date="2027-04-01", clean_prism_first=False, verbose=False)
        print(f"PRISM inventory ready: {', '.join(sorted(destinations()))}.", flush=True)
    print("Checking offline World Heritage tours (first import can take a minute) ...", flush=True)
    count = ensure_heritage_catalogue()
    if count:
        print(f"Added {count:,} sample supplier listings for World Heritage sites.", flush=True)
    if DEFAULT_ARCHIVE.is_file():
        ensure_supplier_data()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
