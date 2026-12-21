"""Pinned site facts shared by the offline importer and the sightseeing filters."""
from collections import defaultdict
from functools import lru_cache
import json

from app.config import ROOT

DESTINATION = "World Heritage"
PROFILE = "heritage-v1"
SUPPLIER_CODES = ("a", "b", "c")


def offer_id(site_id, code):
    return f"wh-{site_id}-{code}"


@lru_cache(maxsize=1)
def catalogue():
    sites = json.loads((ROOT / "data" / "heritage" / "sites.json").read_text(encoding="utf-8"))
    by_country = defaultdict(list)
    by_offer = {}
    for site in sites:
        for code in SUPPLIER_CODES:
            key = offer_id(site["id"], code)
            by_offer[key] = site
            for country in site["countries"]:
                by_country[country].append(key)
    return sites, dict(by_country), by_offer
