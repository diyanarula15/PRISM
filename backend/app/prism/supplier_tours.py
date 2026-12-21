"""Build comparable tour families without inventing admission, capacity or itinerary constraints."""
from __future__ import annotations

from decimal import Decimal
import json
import re
import tarfile

from app.lib.catalog_identity import canonical_hash
from app.prism.normalize import fold_text, is_whole
from app.prism.policies import CURRENCY_SPECS
from app.prism.sightseeing_parser import parse_sightseeing_text
from app.prism.supplier_facts import facts

VERSION = 3
CITIES = {"Dubai": "United Arab Emirates", "Paris": "France", "Orlando": "United States"}
DATES = ("2026-10-30", "2026-11-06", "2026-11-30", "2027-01-30")
SUPPLIERS = ("SupplierA", "SupplierB")
# A family is for browsing related products, never evidence of equivalent admission.
_LANDMARKS = {
    "Dubai": {
        "Burj Khalifa": r"burj khalifa", "Desert safari": r"desert safari|red dunes safari",
        "Dubai Frame": r"dubai frame", "Miracle Garden": r"miracle garden",
        "Museum of the Future": r"museum of the future", "Global Village": r"global village",
        "Dubai Aquarium": r"dubai aquarium|underwater zoo", "Dubai Marina cruise": r"(?:dubai )?marina .*cruise",
        "Dubai Fountain": r"dubai fountain", "Atlantis Aquaventure": r"aquaventure",
        "Dubai helicopter flights": r"helicopter", "Dhow cruise": r"dhow cruise",
        "Dubai city tours": r"dubai city tour", "Abu Dhabi day trips": r"abu dhabi",
    },
    "Paris": {
        "Eiffel Tower": r"eiffel", "Louvre Museum": r"louvre", "Seine cruise": r"seine",
        "Palace of Versailles": r"versailles", "Montmartre": r"montmartre",
        "Musée d’Orsay": r"orsay", "Arc de Triomphe": r"arc de triomphe",
        "Notre-Dame": r"notre dame", "Sainte-Chapelle": r"sainte chapelle",
        "Disneyland Paris": r"disneyland", "Paris Catacombs": r"catacombs",
        "Moulin Rouge": r"moulin rouge", "Giverny": r"giverny", "Loire Valley": r"loire valley",
    },
    "Orlando": {
        "Kennedy Space Center": r"kennedy space|ksc", "Universal Orlando": r"universal orlando|universal studios",
        "Walt Disney World": r"disney world|walt disney", "Silver Springs": r"silver springs",
        "SEA LIFE Orlando": r"sea life|sealife", "SeaWorld Orlando": r"sea ?world",
        "Madame Tussauds": r"madame tussauds", "Orlando airboat tours": r"airboat|air boat",
        "The Orlando Eye": r"orlando eye|wheel at icon park", "LEGOLAND Florida": r"legoland",
        "Discovery Cove": r"discovery cove", "Wekiwa Springs": r"wekiwa springs",
    },
}
_ANCHORS = {city: [(name, re.compile(r"\b(?:" + regex + r")\b")) for name, regex in names.items()]
            for city, names in _LANDMARKS.items()}


def family(city, title):
    text = fold_text(title)
    labels = [label for label, pattern in _ANCHORS[city] if pattern.search(text)]
    if not labels:
        return title, 100
    return " + ".join(labels), list(_LANDMARKS[city]).index(labels[0]) if len(labels) == 1 else 50


def price(row):
    """Keep the original supplier precision, including three-decimal EUR quotes."""
    currency = row["Currency"]
    amount = Decimal(str(row["LowestPrice"]))
    if currency not in ("USD", "EUR") or not amount.is_finite() or amount <= 0:
        raise ValueError("Invalid starting price")
    thousandths = int(amount * 1000)
    if amount * 1000 != thousandths or not is_whole(thousandths):
        raise ValueError("Unexpected supplier price precision")
    # Rates are fixed sample INR per source unit, in millionths.
    micros = CURRENCY_SPECS[currency]["rate_micros"]
    return str(amount), currency, (thousandths * micros + 500_000_000) // 1_000_000_000


def read_archive(path):
    """Read only the expected regular JSON members. No archive paths are extracted."""
    seen = set()
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            parts = member.name.split("/")
            if len(parts) != 5 or parts[0] != "hackathon_data" or parts[-1] not in ("meta.json", "response.json"):
                continue
            _, city, supplier, day, filename = parts
            if (not member.isfile() or member.size > 16_000_000 or member.name in seen or city not in CITIES
                    or supplier not in SUPPLIERS or day not in DATES):
                raise ValueError(f"Invalid supplier file {member.name}")
            seen.add(member.name)
        for city in CITIES:
            for supplier in SUPPLIERS:
                for day in DATES:
                    prefix = f"hackathon_data/{city}/{supplier}/{day}/"
                    meta, response = (json.load(archive.extractfile(prefix + file)) for file in ("meta.json", "response.json"))
                    rows = response["SightseeingSearchResults"]
                    if (response.get("Error") or meta["status"] != "ok" or meta["product_count"] != len(rows)
                            or (meta["city"], meta["supplier"], meta["date"]) != (city, supplier, day)):
                        raise ValueError(f"Invalid response metadata at {prefix}")
                    for row in rows:
                        if row["CityName"] != city or row["Date"] != day:
                            raise ValueError(f"Unexpected city or date at {prefix}")
                        yield city, supplier, row


def product(city, supplier, row):
    title = row["SightseeingName"].strip()
    label, priority = family(city, title)
    fields = facts(row)
    parsed = parse_sightseeing_text(title)
    detail = {k: fields.pop(k) for k in ("description", "summary", "highlights", "inclusions", "exclusions", "images")}
    return {
        **fields, "city": city, "supplier": supplier, "code": row["SightseeingCode"], "name": title,
        "group_id": "tour-" + canonical_hash([city, fold_text(label)])[:20], "group": label, "priority": priority,
        "refundable": row.get("IsRefundable"), "best_seller": row.get("isBestSeller"),
        "certified": row.get("isCertified"), "image": next(iter(detail["images"]), None),
        "access_tier": parsed.access_tier, "group_mode": parsed.group_mode,
    }, detail
