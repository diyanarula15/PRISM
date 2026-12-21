"""Demo tours around real heritage sites. Only the site metadata comes from the dataset."""

from datetime import date

from app.lib.money import CURRENCY
from app.lib.time import date_range

from app.prism.heritage import DESTINATION, offer_id as site_offer_id

_SUPPLIERS = (
    ("a", "Wayleaf Routes", "Self-guided audio route"),
    ("b", "Atlas Echo", "Audio walk and digital map"),
    ("c", "Horizon Hosts", "Guided tour with transfers"),
)
OFFERS_PER_SITE = len(_SUPPLIERS)
_DATES = date_range(date(2027, 4, 1), 30)
_LANGUAGES = ("arabic", "spanish", "french", "german", "hindi", "italian", "japanese", "mandarin", "portuguese")


def _quotes(seed: int, price: int) -> list[dict]:
    """Each supplier has its own closures. The same inputs always replay the same calendar."""
    quotes = []
    for day in _DATES:
        phase = seed + day.day
        spots = 0 if phase % 17 == 0 else 1 + phase * 7 % 20
        rate = price + (price // 10 if day.weekday() >= 5 else 0)
        quotes.append({
            "applicable_date": day.isoformat(), "available_spots": spots,
            "availability_status": "sold_out" if not spots else "limited" if spots <= 3 else "available",
            "pricing_unit": "per_person", "currency": CURRENCY, "base_amount": rate,
            "mandatory_taxes": 0, "mandatory_fees": 0, "total_payable_amount": rate,
            "quoted_at": "2027-04-01T00:00:00Z",
        })
    return quotes


def offers_for_site(site: dict) -> list[dict]:
    """Two equivalent audio routes and one guided option, priced separately from admission."""
    seed = int(site["id"])
    category = site["category"].lower()
    countries = ", ".join(site["countries"])
    audio_price = 300 + seed % 12 * 50
    audio_minutes = 60 + seed % 4 * 30
    offers = []
    for index, (code, supplier, title) in enumerate(_SUPPLIERS):
        guided = code == "c"
        lunch = guided and seed % 2 == 0
        refundable = code != "a"
        price = audio_price + (1800 + seed % 10 * 150 if guided else index * 100)
        duration = audio_minutes + (120 if guided else 0)
        offer_id = site_offer_id(site["id"], code)
        offers.append({
            "id": offer_id, "supplier_product_id": offer_id, "supplier": supplier,
            "destination": DESTINATION, "attraction": site["name"],
            "name": f"{site['name']} · {title}",
            "description": f"{countries} · {site['category']} site · Inscribed {site['year']}",
            "lat": site["lat"], "lng": site["lng"],
            "interests": {"natural": ["nature"], "mixed": ["nature", "culture"],
                          "cultural": ["culture", "history"]}[category],
            "access": "Guided tour" if guided else "Audio route",
            "guide": guided, "transfers": guided, "meal": "Lunch" if lunch else None,
            "guide_languages": ["english", _LANGUAGES[seed % len(_LANGUAGES)]] if guided else [],
            "equipment": [], "included_attractions": [site["name"]],
            "duration_minutes": duration, "start_minute": 540, "end_minute": 540 + duration,
            "variant_meta": {
                "experience_category": category,
                "guide_type": "group_guide" if guided else "self_guided",
                "inclusions_detail": [
                    {"inclusion_type": "admission", "status": "excluded"},
                    {"inclusion_type": "guide", "status": "included" if guided else "excluded"},
                    {"inclusion_type": "hotel_pickup", "status": "included" if guided else "excluded"},
                    {"inclusion_type": "lunch", "status": "included" if lunch else "excluded"},
                ],
            },
            "available": True, "refundable": refundable,
            "cancellation": "Free cancellation until 24 hours before the tour" if refundable else "Non-refundable",
            "fee_basis": "per_person", "currency": CURRENCY, "base_price": price,
            "taxes": 0, "mandatory_fees": 0, "valid_from": _DATES[0].isoformat(),
            "valid_until": _DATES[-1].isoformat(), "dated_quotes": _quotes(seed + index * 5, price),
        })
    return offers
