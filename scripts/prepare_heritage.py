"""Reproduce the offline site facts from the pinned public Kaggle archive."""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ARCHIVE_SHA256 = "de598e5b42eef0ad0e39d171fb9f13ed1e92930b5ef03ac02eb71a3b1d3e28b9"
OUTPUT = Path(__file__).resolve().parents[1] / "data" / "heritage" / "sites.json"


def extract(archive: Path):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Expected version 1 of the Kaggle archive. Review changes before updating the snapshot.")
    sites = {}
    with zipfile.ZipFile(archive) as z, z.open("unesco_world_heritage_sites.csv") as stream:
        for row in csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig")):
            key = row["id_no"]
            name = " ".join(html.unescape(re.sub("<[^>]+>", "", row["name_en"])).split())
            if not row["latitude"] or not row["longitude"]:
                print(f"Skipping {key} without coordinates: {name}")
                continue
            lat, lng = float(row["latitude"]), float(row["longitude"])
            countries = [c.strip() for c in row["countries_en"].split(",")]
            if (not name or not key.isdigit() or key in sites or not all(countries)
                    or not (-90 <= lat <= 90 and -180 <= lng <= 180)
                    or row["category"] not in {"Natural", "Cultural", "Mixed"}):
                raise ValueError(f"Invalid site {key}")
            sites[key] = dict(id=key, name=name, countries=countries, lat=lat, lng=lng,
                              year=int(row["date_inscribed"]), category=row["category"])
    return [sites[key] for key in sorted(sites, key=int)]


if __name__ == "__main__":
    records = extract(Path(sys.argv[1]))
    OUTPUT.write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n]\n", encoding="utf-8")
    print(f"{len(records)} sites, {len({c for r in records for c in r['countries']})} country labels")
