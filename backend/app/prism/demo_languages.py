"""Synthetic supplier declarations shared by new feeds and pre-language Dubai seeds."""

from __future__ import annotations


# Each menu belongs to a supplier offer. A Spanish guide from one supplier
# does not make every ticket to that same attraction available in Spanish.
_DUBAI_GUIDES = {
    "Burj Khalifa At The Top Observatory": 84,
    "Dubai Fountain Boardwalk & Lake Ride": 85,
    "Museum of the Future Innovation Hall": 87,
    "Al Fahidi Wind-Tower Heritage Walk": 89,
    "Dubai Creek Abra Crossing & Spice Souk": 90,
    "Old Dubai Emirati Street Food Walk": 92,
    "Dubai Marina Twilight Yacht Cruise": 94,
    "Jumeirah Mosque Cultural Understanding": 102,
    "Red Dunes Conservation Desert Safari": 109,
    "Al Marmoom Stargazing & Bedouin Dinner": 111,
}
_SUPPLIERS = {
    # Offer prefix, product prefix and guide language codes.
    "Kaleido Experiences": ("ka", "KL", ("en", "ar")),
    "Nomad Local Direct": ("no", "NMX", ("en", "es")),
    "Meridian Rooms & Tours": ("me", "MRX", ("en", "ar", "es")),
}


def demo_guide_languages(supplier: str, attraction: str) -> list[str]:
    if attraction in _DUBAI_GUIDES and supplier in _SUPPLIERS:
        return list(_SUPPLIERS[supplier][2])
    return ["en"]


def legacy_dubai_languages(offer: dict) -> list[str]:
    """Read only the explicitly catalogued products in the older synthetic full seed."""
    if offer.get("destination") != "Dubai" or offer.get("guide") is not True:
        return []
    supplier, attraction = offer.get("supplier"), offer.get("attraction")
    index = _DUBAI_GUIDES.get(attraction)
    if index is None or supplier not in _SUPPLIERS:
        return []
    prefix, product, codes = _SUPPLIERS[supplier]
    if (offer.get("id") != f"{prefix}-dub-e{index:03d}-v1"
            or offer.get("supplier_product_id") != f"{product}-DUB-{index:03d}-V1"):
        return []
    return list(codes)
