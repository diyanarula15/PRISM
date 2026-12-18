"""Independent Adversarial Entity-Resolution Evaluation Suite (Part D — Sections 11 & 12).

Independently authored benchmark dataset (>=220 realistic adversarial cases + transitive cluster
tests) that NEVER uses supplier_feeds.py transformation functions and keeps ground-truth labels
strictly isolated from matching inputs.

Reports independently:
  - Candidate-generation recall (via actual blocking keys before scoring)
  - Confirmed-match precision, recall, F1, FP, FN
  - Uncertain decision rate & automatic decision coverage
  - Ambiguous/uncertain capture rate (explicitly accounting for uncertain examples)
  - Cluster-level precision & anti-transitive false-merge checks
  - Full 5-class multiclass experience metrics (macro-F1, per-class P/R/F1, confusion matrix)
  - Separate dev vs strict held_out subset scores & evaluation runtime (ms)
"""

from __future__ import annotations

from collections import Counter, defaultdict
import time
from typing import Any

from app.prism.matching import (
    ALGORITHM_VERSION,
    cluster_hotels_with_diagnostics,
    evaluate_experience_pair,
    evaluate_hotel_pair,
    evaluate_room_pair,
    generate_experience_candidate_pairs,
    generate_hotel_candidate_pairs,
)


def _h(
    oid: str,
    name: str,
    *,
    supplier: str = "SupA",
    prop_id: str | None = None,
    dest: str = "Bali",
    country: str = "ID",
    neighborhood: str | None = None,
    address: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    aliases: list[str] | None = None,
    property_type: str | None = None,
    room: dict | None = None,
    canonical_id: str | None = None,
    meal: str | None = "Room only",
    cancellation: str | None = "Free cancellation up to 48h",
    refundable: bool | None = True,
    payment: str | None = "Pay now",
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "id": oid,
        "supplier": supplier,
        "supplier_property_id": prop_id or f"P-{oid}",
        "name": name,
        "aliases": aliases or [],
        "destination": dest,
        "city": dest,
        "country_code": country,
        "neighborhood": neighborhood,
        "address": address,
        "lat": lat,
        "lng": lng,
        "property_type": property_type,
        "room": room or {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 32},
        "meal": meal,
        "cancellation": cancellation,
        "refundable": refundable,
        "payment": payment,
    }
    if canonical_id is not None:
        rec["canonical_id"] = canonical_id
    return rec


def _e(
    oid: str,
    name: str,
    attraction: str,
    *,
    supplier: str = "ExpA",
    dest: str = "Bali",
    lat: float | None = -8.518,
    lng: float | None = 115.258,
    duration: int | None = 120,
    access: str | None = "Standard entry",
    guide: bool | None = True,
    transfers: bool | None = True,
    transfers_status: str | None = None,
    group_mode: str | None = None,
    meal: str | None = None,
    equipment: list[str] | None = None,
    included_attractions: list[str] | None = None,
    interests: list[str] | None = None,
    cancellation: str | None = "Free cancellation 24h",
    refundable: bool | None = True,
    payment: str | None = "Pay now",
    total_price: int | None = 1500,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "id": oid,
        "supplier": supplier,
        "supplier_product_id": f"EP-{oid}",
        "name": name,
        "attraction": attraction,
        "destination": dest,
        "city": dest,
        "lat": lat,
        "lng": lng,
        "duration_minutes": duration,
        "access": access,
        "guide": guide,
        "transfers": transfers,
        "meal": meal,
        "equipment": [] if equipment is None else equipment,
        "included_attractions": included_attractions if included_attractions is not None else [attraction],
        "interests": interests or ["culture"],
        "cancellation": cancellation,
        "refundable": refundable,
        "payment": payment,
        "total_price": total_price,
        "start_minute": 540,
        "end_minute": 1020,
    }
    if transfers_status is not None:
        rec["transfers_status"] = transfers_status
    if group_mode is not None:
        rec["group_mode"] = group_mode
    return rec


def build_adversarial_suite() -> dict[str, Any]:
    """Return 236 independently authored adversarial pairs + 8 transitive cluster cases (dev & held_out)."""
    hotel_cases: list[dict[str, Any]] = []
    room_cases: list[dict[str, Any]] = []
    experience_cases: list[dict[str, Any]] = []
    cluster_cases: list[dict[str, Any]] = []

    def add_h(cid: str, cat: str, split: str, expected: str, a: dict, b: dict, note: str = "") -> None:
        hotel_cases.append({
            "case_id": cid, "entity_type": "hotel", "category": cat, "split": split,
            "expected": expected, "left": a, "right": b, "note": note,
        })

    def add_r(cid: str, cat: str, split: str, expected: str, a: dict, b: dict, note: str = "") -> None:
        room_cases.append({
            "case_id": cid, "entity_type": "room", "category": cat, "split": split,
            "expected": expected, "left": a, "right": b, "note": note,
        })

    def add_e(cid: str, cat: str, split: str, expected: str, a: dict, b: dict, note: str = "") -> None:
        experience_cases.append({
            "case_id": cid, "entity_type": "experience", "category": cat, "split": split,
            "expected": expected, "left": a, "right": b, "note": note,
        })

    # =====================================================================
    # 1. HOTEL ADVERSARIAL CASES (92 pairs: dev & held_out)
    # =====================================================================

    # 1A. Multilingual & transliterated names (12 cases)
    ml_pairs = [
        ("ml-01", "dev", "Hôtel Le Méridien Bangkok", "Hotel Le Meridien Bangkok", "Bangkok", "TH", "40 Surawong Rd", "40 Surawong Road", 13.7292, 100.5305, 13.7294, 100.5306, "merge"),
        ("ml-02", "dev", "Ryokan Kyōto Gion Sō", "Ryokan Kyoto Gion So", "Kyoto", "JP", "12 Hanamikoji Dori", "12 Hanamikoji Dori", 35.0036, 135.7751, 35.0037, 135.7752, "merge"),
        ("ml-03", "dev", "Villa Sawah Indah Ubud", "Ubud Villa Sawah Indah", "Bali", "ID", "Jl. Monkey Forest No. 18", "18 Jalan Monkey Forest", -8.5150, 115.2610, -8.5152, 115.2612, "merge"),
        ("ml-04", "dev", "Haveli Chhatri Mahal", "Chhatri Mahal Haveli", "Jaipur", "IN", "24 Mirza Ismail Marg", "24 Mirza Ismail Marg", 26.9154, 75.8051, 26.9155, 75.8052, "merge"),
        ("ml-05", "dev", "Al-Qasr Creek Residence", "Al Qasr Creek Residence", "Dubai", "AE", "7 Al Seef St", "7 Al Seef Street", 25.2632, 55.3075, 25.2634, 55.3076, "merge"),
        ("ml-06", "dev", "Café & Boutique Résidence Tiong Bahru", "Cafe Boutique Residence Tiong Bahru", "Singapore", "SG", "55 Seng Poh Rd", "55 Seng Poh Road", 1.2845, 103.8331, 1.2846, 103.8332, "merge"),
        ("ml-07", "held_out", "Riyadh-Style Dar Al Nūr Suites", "Riyadh Style Dar Al Nur Suites", "Dubai", "AE", "88 Jumeirah Beach Rd", "88 Jumeirah Beach Road", 25.2110, 55.2520, 25.2112, 55.2521, "merge"),
        ("ml-08", "held_out", "Machiya Kamo-gawa Inn", "Machiya Kamogawa Inn", "Kyoto", "JP", "31 Kiyamachi Dori", "31 Kiyamachi Dori", 35.0072, 135.7708, 35.0073, 135.7709, "merge"),
        ("ml-09", "held_out", "Baan Chao Phrayā Heritage", "Baan Chao Phraya Heritage", "Bangkok", "TH", "19 Charoen Krung Rd", "19 Charoen Krung Road", 13.7240, 100.5142, 13.7241, 100.5143, "merge"),
        ("ml-10", "held_out", "Pondok Tirta Gangga Retreat", "Tirta Gangga Retreat Pondok", "Bali", "ID", "Jl. Raya Pengosekan No. 9", "9 Jalan Raya Pengosekan", -8.5220, 115.2660, -8.5221, 115.2661, "merge"),
        ("ml-11", "held_out", "Suryagarh Heritage Kothi", "Suryagarh Kothi Heritage", "Jaipur", "IN", "105 Tonk Rd", "105 Tonk Road", 26.8750, 75.7980, 26.8751, 75.7981, "merge"),
        ("ml-12", "held_out", "Péranakan Shophouse Hotel", "Peranakan Shophouse Hotel", "Singapore", "SG", "44 Joo Chiat Rd", "44 Joo Chiat Road", 1.3125, 103.9021, 1.3126, 103.9022, "merge"),
    ]
    for cid, split, na, nb, dest, cc, aa, ab, la, ga, lb, gb, exp in ml_pairs:
        add_h(cid, "multilingual_transliteration", split, exp,
              _h(f"{cid}-a", na, supplier="AlphaBed", dest=dest, country=cc, address=aa, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="BetaStay", dest=dest, country=cc, address=ab, lat=lb, lng=gb))

    # 1B. Abbreviations & hospitality shorthand (12 cases)
    ab_pairs = [
        ("ab-01", "dev", "Ubud Canopy Btq Htl", "Ubud Canopy Boutique Hotel", "Bali", "ID", "15 Jalan Hanoman", "15 Jl Hanoman", -8.5130, 115.2640),
        ("ab-02", "dev", "Marina Bay Intl Twrs", "Marina Bay International Towers", "Singapore", "SG", "10 Bayfront Ave", "10 Bayfront Avenue", 1.2834, 103.8607),
        ("ab-03", "dev", "Seminyak Sunset Bch Rsrt", "Seminyak Sunset Beach Resort", "Bali", "ID", "77 Jl Kayu Aya", "77 Jalan Kayu Aya", -8.6851, 115.1562),
        ("ab-04", "dev", "Sukhumvit Exec Stes", "Sukhumvit Executive Suites", "Bangkok", "TH", "22 Soi 11", "22 Soi 11", 13.7435, 100.5559),
        ("ab-05", "dev", "Gion Bamboo Gdns Inn", "Gion Bamboo Gardens Inn", "Kyoto", "JP", "8 Shinbashi Dori", "8 Shinbashi Dori", 35.0052, 135.7740),
        ("ab-06", "dev", "Creekside Plz Svcd Apts", "Creekside Plaza Serviced Apartments", "Dubai", "AE", "63 Baniyas Rd", "63 Baniyas Road", 25.2644, 55.3112),
        ("ab-07", "held_out", "Pink City Ctr Heritage Htl", "Pink City Center Heritage Hotel", "Jaipur", "IN", "14 Sansar Chandra Rd", "14 Sansar Chandra Road", 26.9201, 75.8020),
        ("ab-08", "held_out", "Arashiyama River Vlg Res", "Arashiyama River Village Resort", "Kyoto", "JP", "5 Sagatenryuji Rd", "5 Sagatenryuji Road", 35.0138, 135.6761),
        ("ab-09", "held_out", "Orchard Rd Mnsn Stes", "Orchard Road Mansion Suites", "Singapore", "SG", "120 Orchard Rd", "120 Orchard Road", 1.3048, 103.8318),
        ("ab-10", "held_out", "Jumeirah Palm Bch Btq", "Jumeirah Palm Beach Boutique", "Dubai", "AE", "33 Crescent Rd", "33 Crescent Road", 25.1304, 55.1171),
        ("ab-11", "held_out", "Silom Parkview Intl Htl", "Silom Parkview International Hotel", "Bangkok", "TH", "91 Silom Rd", "91 Silom Road", 13.7265, 100.5342),
        ("ab-12", "held_out", "Nusa Dua Coral Gdn Rsrt", "Nusa Dua Coral Garden Resort", "Bali", "ID", "3 Jalan Pratama", "3 Jl Pratama", -8.7985, 115.2248),
    ]
    for cid, split, na, nb, dest, cc, aa, ab, la, ga in ab_pairs:
        add_h(cid, "abbreviations", split, "merge",
              _h(f"{cid}-a", na, supplier="GammaGDS", dest=dest, country=cc, address=aa, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="DeltaDirect", dest=dest, country=cc, address=ab, lat=la + 0.0003, lng=ga + 0.0003))

    # 1C. Similar names in different neighborhoods (14 hard-negative cases)
    nb_negs = [
        ("nb-01", "dev", "Lotus Sanctuary Hotel", "Lotus Sanctuary Hotel", "Bali", "ID", "Ubud", "Seminyak", "14 Jalan Raya Ubud", "14 Jalan Petitenget", -8.5069, 115.2625, -8.6788, 115.1546),
        ("nb-02", "dev", "Saffron Courtyard Haveli", "Saffron Courtyard Haveli", "Jaipur", "IN", "Johari Bazaar", "Amer Road", "21 Johari Rd", "21 Amer Rd", 26.9195, 75.8267, 26.9532, 75.8412),
        ("nb-03", "dev", "Cedar Machiya Stay", "Cedar Machiya Stay", "Kyoto", "JP", "Gion", "Arashiyama", "9 Gion Rd", "9 Saga Rd", 35.0037, 135.7785, 35.0152, 135.6775),
        ("nb-04", "dev", "Chao Phraya Lantern Inn", "Chao Phraya Lantern Inn", "Bangkok", "TH", "Riverside", "Ari", "50 River St", "50 Phahonyothin Rd", 13.7212, 100.5130, 13.7796, 100.5447),
        ("nb-05", "dev", "Emerald Bay Boutique", "Emerald Bay Boutique", "Singapore", "SG", "Marina Bay", "Sentosa", "8 Marina Blvd", "8 Siloso Rd", 1.2816, 103.8545, 1.2554, 103.8124),
        ("nb-06", "dev", "Golden Dune Suites", "Golden Dune Suites", "Dubai", "AE", "Deira", "Dubai Marina", "16 Al Rigga Rd", "16 Marina Walk", 25.2640, 55.3238, 25.0805, 55.1403),
        ("nb-07", "dev", "Teak Courtyard Villa", "Teak Courtyard Villa", "Bali", "ID", "Sanur", "Canggu", "32 Jalan Tamblingan", "32 Jalan Batu Bolong", -8.6948, 115.2627, -8.6542, 115.1319),
        ("nb-08", "held_out", "Marigold Heritage Inn", "Marigold Heritage Inn", "Jaipur", "IN", "C-Scheme", "Bani Park", "12 Prithviraj Rd", "12 Station Rd", 26.9052, 75.8041, 26.9278, 75.7921),
        ("nb-09", "held_out", "Katsura Maple Inn", "Katsura Maple Inn", "Kyoto", "JP", "Higashiyama", "Karasuma", "41 Yasaka Rd", "41 Shijo Rd", 34.9985, 135.7795, 35.0037, 135.7595),
        ("nb-10", "held_out", "Orchid Pavilion Hotel", "Orchid Pavilion Hotel", "Singapore", "SG", "Orchard", "Katong", "19 Scotts Rd", "19 East Coast Rd", 1.3075, 103.8328, 1.3051, 103.9041),
        ("nb-11", "held_out", "Siam Silk Boutique", "Siam Silk Boutique", "Bangkok", "TH", "Silom", "Thonglor", "28 Convent Rd", "28 Thonglor Soi 10", 13.7269, 100.5356, 13.7336, 100.5834),
        ("nb-12", "held_out", "Oasis Pearl Residence", "Oasis Pearl Residence", "Dubai", "AE", "Downtown", "JBR", "42 Boulevard Plaza", "42 The Walk", 25.1972, 55.2744, 25.0785, 55.1342),
        ("nb-13", "held_out", "Frangipani Breeze Inn", "Frangipani Breeze Inn", "Bali", "ID", "Uluwatu", "Ubud", "6 Jalan Labuansait", "6 Jalan Suweta", -8.8149, 115.1072, -8.4981, 115.2654),
        ("nb-14", "held_out", "Banyan Treehouse Lodge", "Banyan Treehouse Lodge", "Bali", "ID", "Nusa Dua", "Kuta", "11 Jalan Mengiat", "11 Jalan Legian", -8.8005, 115.2301, -8.7185, 115.1725),
    ]
    for cid, split, na, nb, dest, cc, nba, nbb, aa, ab, la, ga, lb, gb in nb_negs:
        add_h(cid, "similar_name_different_neighborhood", split, "separate",
              _h(f"{cid}-a", na, supplier="AlphaBed", dest=dest, country=cc, neighborhood=nba, address=aa, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="BetaStay", dest=dest, country=cc, neighborhood=nbb, address=ab, lat=lb, lng=gb))

    # 1D. Same-brand properties in the same city (12 hard-negative cases)
    brand_negs = [
        ("br-01", "dev", "Novotel Bangkok Silom", "Novotel Bangkok Sukhumvit 20", "Bangkok", "TH", "Silom", "Sukhumvit", "320 Silom Rd", "19 Sukhumvit 20", 13.7224, 100.5204, 13.7346, 100.5625),
        ("br-02", "dev", "Four Seasons Resort Bali at Sayan", "Four Seasons Resort Bali at Jimbaran Bay", "Bali", "ID", "Ubud", "Jimbaran", "1 Sayan Rd", "1 Jimbaran Bay", -8.5005, 115.2421, -8.7815, 115.1618),
        ("br-03", "dev", "Taj Rambagh Palace", "Taj Jai Mahal Palace", "Jaipur", "IN", "Rambagh", "Civil Lines", "1 Bhawani Singh Rd", "1 Jacob Rd", 26.8982, 75.8081, 26.9128, 75.7867),
        ("br-04", "dev", "Park Hyatt Dubai Creek", "Grand Hyatt Dubai", "Dubai", "AE", "Creek", "Oud Metha", "1 Creek Club St", "1 Riyadh St", 25.2435, 55.3324, 25.2285, 55.3274),
        ("br-05", "dev", "Shangri-La Singapore Orchard", "Shangri-La Rasa Sentosa Singapore", "Singapore", "SG", "Orchard", "Sentosa", "22 Orange Grove Rd", "101 Siloso Rd", 1.3114, 103.8266, 1.2581, 103.8102),
        ("br-06", "dev", "Hyatt Regency Kyoto", "Park Hyatt Kyoto", "Kyoto", "JP", "Higashiyama South", "Ninenzaka", "644 Sanjusangendo", "360 Kodaiji Masuyacho", 34.9888, 135.7728, 34.9988, 135.7805),
        ("br-07", "held_out", "Marriott Executive Apartments Sukhumvit 24", "Marriott Executive Apartments Sathorn Vista", "Bangkok", "TH", "Sukhumvit", "Sathorn", "15 Sukhumvit 24", "1 Sathorn Soi 3", 13.7289, 100.5678, 13.7248, 100.5382),
        ("br-08", "held_out", "Hilton Garden Inn Bali Ngurah Rai", "Hilton Bali Resort Nusa Dua", "Bali", "ID", "Tuban", "Nusa Dua", "1 Jalan Airport Ngurah Rai", "1 Jalan Raya Nusa Dua Selatan", -8.7467, 115.1743, -8.8268, 115.2194),
        ("br-09", "held_out", "Rove Downtown Dubai", "Rove Dubai Marina", "Dubai", "AE", "Downtown", "Dubai Marina", "312 Happiness St", "12 Al Seba St", 25.2007, 55.2804, 25.0725, 55.1328),
        ("br-10", "held_out", "Ibis Styles Singapore Albert", "Ibis Styles Singapore MacPherson", "Singapore", "SG", "Bugis", "MacPherson", "175 Albert St", "401 MacPherson Rd", 1.3016, 103.8531, 1.3318, 103.8842),
        ("br-11", "held_out", "Daiwa Roynet Hotel Kyoto Ekimae", "Daiwa Roynet Hotel Kyoto Shijo Karasuma", "Kyoto", "JP", "Kyoto Station", "Karasuma", "707 Higashishiokojicho", "678 Omandokorocho", 34.9874, 135.7605, 35.0021, 135.7592),
        ("br-12", "held_out", "ITC Rajputana Jaipur", "ITC WelcomHeritage Sirsi Haveli Jaipur", "Jaipur", "IN", "Gopalbari", "Sirsi", "1 Palace Rd", "18 Sirsi Rd", 26.9182, 75.7924, 26.9199, 75.7145),
    ]
    for cid, split, na, nb, dest, cc, nba, nbb, aa, ab, la, ga, lb, gb in brand_negs:
        add_h(cid, "same_brand_same_city", split, "separate",
              _h(f"{cid}-a", na, supplier="AlphaBed", dest=dest, country=cc, neighborhood=nba, address=aa, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="BetaStay", dest=dest, country=cc, neighborhood=nbb, address=ab, lat=lb, lng=gb))

    # 1E. Missing coordinates (10 cases: 5 merge via exact street address, 5 uncertain when address missing too!)
    for idx in range(5):
        split = "dev" if idx < 3 else "held_out"
        add_h(f"mc-m-{idx+1}", "missing_coordinates", split, "merge",
              _h(f"mc-m-{idx+1}-a", f"Surya Haven Hotel {idx+1}", supplier="SupA", dest="Bali", address=f"{10+idx} Jalan Monkey Forest", lat=None, lng=None),
              _h(f"mc-m-{idx+1}-b", f"Surya Haven Htl {idx+1}", supplier="SupB", dest="Bali", address=f"{10+idx} Jl. Monkey Forest", lat=None, lng=None))
    for idx in range(5):
        split = "dev" if idx < 3 else "held_out"
        add_h(f"mc-u-{idx+1}", "missing_coordinates_uncertain", split, "uncertain",
              _h(f"mc-u-{idx+1}-a", f"Moonlight Courtyard Boutique {idx+1}", supplier="SupA", dest="Kyoto", address=None, lat=None, lng=None),
              _h(f"mc-u-{idx+1}-b", f"Moonlight Courtyard Boutique {idx+1}", supplier="SupB", dest="Kyoto", address=None, lat=None, lng=None))

    # 1F. Incorrect / distant coordinates (10 cases: pins > 2km apart block merge!)
    for idx in range(10):
        split = "dev" if idx < 5 else "held_out"
        add_h(f"ic-{idx+1}", "incorrect_coordinates", split, "separate",
              _h(f"ic-{idx+1}-a", f"Banyan Crest Hotel {idx+1}", supplier="SupA", dest="Bangkok", address=f"{20+idx} Sukhumvit Rd", lat=13.7367, lng=100.5612),
              _h(f"ic-{idx+1}-b", f"Banyan Crest Hotel {idx+1}", supplier="SupB", dest="Bangkok", address=f"{20+idx} Sukhumvit Rd", lat=13.7867, lng=100.5112))

    # 1G. Conflicting street numbers (10 cases)
    for idx in range(10):
        split = "dev" if idx < 5 else "held_out"
        add_h(f"sn-{idx+1}", "conflicting_street_numbers", split, "separate",
              _h(f"sn-{idx+1}-a", f"Amber Arch Heritage {idx+1}", supplier="SupA", dest="Jaipur", address=f"{12+idx} Mirza Ismail Rd", lat=26.9150, lng=75.8050),
              _h(f"sn-{idx+1}-b", f"Amber Arch Heritage {idx+1}", supplier="SupB", dest="Jaipur", address=f"{82+idx} Mirza Ismail Rd", lat=26.9154, lng=75.8054))

    # 1H. Hotel names containing nearby landmarks (6 cases: 3 merge corroborated, 3 distinct hard negatives)
    lm_cases = [
        ("lm-01", "dev", "merge", "Ubud Teak Sanctuary near Monkey Forest", "Ubud Teak Sanctuary", "22 Jalan Monkey Forest", "22 Jalan Monkey Forest", -8.5170, 115.2600, -8.5171, 115.2601),
        ("lm-02", "dev", "merge", "Higashiyama Cedar Inn by Kiyomizu Temple", "Higashiyama Cedar Inn", "14 Matsubara Dori", "14 Matsubara Dori", 34.9965, 135.7810, 34.9966, 135.7811),
        ("lm-03", "held_out", "merge", "Sanur Coral Resort near Sindhu Beach", "Sanur Coral Resort", "9 Jalan Pantai Sindhu", "9 Jalan Pantai Sindhu", -8.6860, 115.2630, -8.6861, 115.2631),
        ("lm-04", "dev", "separate", "Palm Villa near Tanah Lot", "Sunset Suites near Tanah Lot", "5 Jalan Tanah Lot", "88 Jalan Tanah Lot", -8.6210, 115.0868, -8.6285, 115.0952),
        ("lm-05", "dev", "separate", "Bayfront Stay by Marina Bay", "Harbour Inn by Marina Bay", "3 Collyer Quay", "75 Raffles Quay", 1.2840, 103.8520, 1.2775, 103.8495),
        ("lm-06", "held_out", "separate", "Fort View Haveli opposite Amber Fort", "Hilltop Palace opposite Amber Fort", "2 Devisinghpura Rd", "64 Devisinghpura Rd", 26.9855, 75.8513, 26.9920, 75.8580),
    ]
    for cid, split, exp, na, nb, aa, ab, la, ga, lb, gb in lm_cases:
        add_h(cid, "hotel_names_with_landmarks", split, exp,
              _h(f"{cid}-a", na, supplier="SupA", dest="Bali" if la < 0 else "Kyoto" if la > 30 else "Jaipur" if la > 20 else "Singapore", address=aa, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="SupB", dest="Bali" if la < 0 else "Kyoto" if la > 30 else "Jaipur" if la > 20 else "Singapore", address=ab, lat=lb, lng=gb))

    # 1I. Rebranded properties (6 cases: exact same street address & rooftop pin <50m, different names -> UNCERTAIN!)
    rebrands = [
        ("rb-01", "dev", "Old Banyan House Ubud", "Surya Canopy Retreat Ubud", "Bali", "17 Jalan Raya Sanggingan", -8.4970, 115.2520),
        ("rb-02", "dev", "Siam Vintage Suites", "Chao Phraya Modernist Hotel", "Bangkok", "44 Charoen Krung Rd", 13.7235, 100.5150),
        ("rb-03", "dev", "Kamo Imperial Lodge", "Kyoto Zen Pavilion", "Kyoto", "29 Kawaramachi Dori", 35.0040, 135.7685),
        ("rb-04", "held_out", "Rajasthani Royal Inn", "Pink Sandstone Manor", "Jaipur", "56 Civil Lines Rd", 26.9080, 75.7840),
        ("rb-05", "held_out", "Marina Heritage House", "Straits Contemporary Hotel", "Singapore", "18 Ann Siang Rd", 1.2809, 103.8462),
        ("rb-06", "held_out", "Al Fahidi Windtower Hotel", "Creek Horizon Boutique", "Dubai", "11 Al Fahidi St", 25.2634, 55.2998),
    ]
    for cid, split, na, nb, dest, addr, la, ga in rebrands:
        add_h(cid, "rebranded_properties", split, "uncertain",
              _h(f"{cid}-a", na, supplier="SupA", dest=dest, address=addr, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="SupB", dest=dest, address=addr, lat=la + 0.0001, lng=ga + 0.0001))

    # 1I-bis. Brutal real-world noisy true matches & ambiguous cases (12 cases — genuine stress test!)
    brutal_hotels = [
        # Marketing-stuffed subtitle + same address/pin (true match)
        ("bh-01", "dev", "merge", "The Heritage Haveli — A Luxury Collection Retreat", "Heritage Haveli", "Jaipur", "IN", "22 Amer Rd", "22 Amer Road", 26.9510, 75.8390, 26.9512, 75.8391),
        # Phonetic spelling + 280m GPS jitter without numbered street (hard true match -> conservative abstain/FN expected!)
        ("bh-02", "dev", "merge", "Wat Pho Riverside Courtyard", "Wat Po Riverside Courtyard", "Bangkok", "TH", "Maharaj Road", "Maha Rat Rd", 13.7465, 100.4927, 13.7490, 100.4932),
        # Multi-word marketing ornament + same address/pin
        ("bh-03", "held_out", "merge", "Sanur Coral Pavilion & Beachfront Wellness Club", "Sanur Coral Pavilion", "Bali", "ID", "15 Jalan Danau Tamblingan", "15 Jl Danau Tamblingan", -8.6930, 115.2620, -8.6931, 115.2621),
        # Phonetic transliteration in Kyoto + 220m pin drift without street number
        ("bh-04", "held_out", "merge", "Kiyomizu Ryokan Shimizu", "Kiyomizu Ryokan Simizu", "Kyoto", "JP", "Higashiyama Ward", "Higashiyama-ku", 34.9950, 135.7830, 34.9970, 135.7830),
        # Missing address, 310m pin drift, exact same name (genuinely uncertain!)
        ("bh-05", "dev", "uncertain", "Seminyak Palm Terrace Hotel", "Seminyak Palm Terrace Hotel", "Bali", "ID", None, None, -8.6850, 115.1560, -8.6878, 115.1562),
        ("bh-06", "held_out", "uncertain", "Marina Creek Plaza Hotel", "Marina Creek Plaza Hotel", "Dubai", "AE", None, "Dubai Creek", 25.2520, 55.3180, 25.2550, 55.3185),
        # Same name, partial missing coords on one side + unnumbered address
        ("bh-07", "dev", "uncertain", "Orchard Emerald Suites", "Orchard Emerald Suites", "Singapore", "SG", "Orchard Road", "Orchard Road", 1.3048, 103.8318, None, None),
        ("bh-08", "held_out", "uncertain", "Hawa Mahal Courtyard Stay", "Hawa Mahal Courtyard Stay", "Jaipur", "IN", "Badi Chaupar", None, 26.9239, 75.8267, None, None),
        # Shortened local transliteration + exact pin/address
        ("bh-09", "dev", "merge", "Baan Suan Sukhumvit Boutique", "Ban Suan Sukhumvit Boutique", "Bangkok", "TH", "88 Sukhumvit Soi 31", "88 Sukhumvit Soi 31", 13.7385, 100.5670, 13.7386, 100.5671),
        ("bh-10", "held_out", "merge", "Dar Al-Maha Creek Hotel", "Dar Al Maha Creek Hotel", "Dubai", "AE", "14 Al Rigga St", "14 Al Rigga Street", 25.2645, 55.3230, 25.2646, 55.3231),
        # Ambiguous conflicting neighborhood with missing coords
        ("bh-11", "dev", "separate", "Ubud Lotus Haven", "Ubud Lotus Haven", "Bali", "ID", "12 Jalan Monkey Forest", "55 Jalan Raya Sayan", None, None, None, None),
        ("bh-12", "held_out", "separate", "Gion Sakura Residence", "Gion Sakura Residence", "Kyoto", "JP", "3 Hanamikoji Dori", "49 Shijo Dori", None, None, None, None),
    ]
    for cid, split, exp, na, nb, dest, cc, aa, ab, la, ga, lb, gb in brutal_hotels:
        add_h(cid, "brutal_real_world_noise", split, exp,
              _h(f"{cid}-a", na, supplier="SupA", dest=dest, country=cc, address=aa, lat=la, lng=ga),
              _h(f"{cid}-b", nb, supplier="SupB", dest=dest, country=cc, address=ab, lat=lb, lng=gb))

    # 1J. Weakly connected transitive cluster scenarios (8 cluster cases: A~B, B~C, A conflicts with C!)
    for idx in range(8):
        split = "dev" if idx < 4 else "held_out"
        lat0, lng0 = -8.5100 - idx * 0.01, 115.2600
        a = _h(f"tr-{idx+1}-a", f"Canopy Terrace Hotel {idx+1}", supplier="SupA", prop_id=f"SA-{idx}", dest="Bali", address=f"{10+idx} Jalan Raya Ubud", lat=lat0, lng=lng0)
        b = _h(f"tr-{idx+1}-b", f"Canopy Terrace Hotel {idx+1}", supplier="SupB", prop_id=f"SB-{idx}", dest="Bali", address=None, lat=lat0 + 0.0008, lng=lng0)
        # C shares name with B and is 90m from B, but has conflicting street number & same supplier different ID vs A (or >500m from A)!
        c = _h(
            f"tr-{idx+1}-c",
            f"Canopy Terrace Hotel {idx+1}",
            supplier="SupA" if idx % 2 == 0 else "SupC",
            prop_id=f"SA-OTHER-{idx}" if idx % 2 == 0 else f"SC-{idx}",
            dest="Bali",
            address=f"{99+idx} Jalan Raya Ubud",
            lat=lat0 + 0.0016 if idx % 2 == 0 else lat0 + 0.0065,
            lng=lng0,
        )
        cluster_cases.append({
            "case_id": f"tr-{idx+1}",
            "split": split,
            "offers": [a, b, c],
            "forbidden_same_cluster": (a["id"], c["id"]),
            "note": "A and C conflict on supplier property ID / street number / geo span; B bridges names.",
        })

    # =====================================================================
    # 2. ROOM ADVERSARIAL CASES (64 pairs: dev & held_out)
    # =====================================================================

    def _same_hotel_pair(cid: str, r1: dict, r2: dict, **kw1):
        kw2 = kw1.pop("right_kw", {})
        return (
            _h(f"{cid}-a", "Anchor Hotel", canonical_id="hotel-anchor", supplier="SupA", room=r1, **kw1),
            _h(f"{cid}-b", "Anchor Hotel", canonical_id="hotel-anchor", supplier="SupB", room=r2, **kw2),
        )

    # 2A. Word-order / abbreviation equivalent rooms (14 cases)
    eq_rooms = [
        ("rm-eq-01", "dev", {"name": "Deluxe King", "category": "Deluxe King", "bed": "1 king", "occupancy": 2, "size_sqm": 34}, {"name": "King Deluxe", "category": "King Deluxe", "bed": "King bed", "occupancy": 2, "size_sqm": 35}),
        ("rm-eq-02", "dev", {"name": "Dlx King Room", "category": "Dlx", "bed": "1 king bed", "occupancy": 2, "size_sqm": 32}, {"name": "Deluxe King Guestroom", "category": "Deluxe", "bed": "One King", "occupancy": 2, "size_sqm": 33}),
        ("rm-eq-03", "dev", {"name": "Superior Twin", "category": "Superior", "bed": "2 twin beds", "occupancy": 2, "size_sqm": 28}, {"name": "Twin Superior Room", "category": "Sup Twin", "bed": "Two singles", "occupancy": 2, "size_sqm": 29}),
        ("rm-eq-04", "dev", {"name": "Standard Queen", "category": "Std", "bed": "1 queen", "occupancy": 2, "size_sqm": 24}, {"name": "Classic Queen Room", "category": "Classic", "bed": "Queen size bed", "occupancy": 2, "size_sqm": 25}),
        ("rm-eq-05", "dev", {"name": "Junior Suite King", "category": "Jr Suite", "bed": "1 king", "occupancy": 2, "size_sqm": 48}, {"name": "King Junior Ste", "category": "Junior Ste", "bed": "King", "occupancy": 2, "size_sqm": 50}),
        ("rm-eq-06", "dev", {"name": "Family Suite", "category": "Family Suite", "bed": "1 king and 2 twins", "occupancy": 4, "size_sqm": 62}, {"name": "Family Suite 4 Pax", "category": "Family Suite", "bed": "one king and two single beds", "occupancy": 4, "size_sqm": 65}),
        ("rm-eq-07", "dev", {"name": "Executive Double", "category": "Exec", "bed": "1 double", "occupancy": 2, "size_sqm": 36}, {"name": "Double Executive Room", "category": "Executive", "bed": "Double bed", "occupancy": 2, "size_sqm": 36}),
        ("rm-eq-08", "held_out", {"name": "Premier King", "category": "Prem", "bed": "1 king", "occupancy": 2, "size_sqm": 40}, {"name": "King Premier", "category": "Premier", "bed": "1 King Size", "occupancy": 2, "size_sqm": 42}),
        ("rm-eq-09", "held_out", {"name": "Deluxe Twin", "category": "Deluxe Twin", "bed": "2 twins", "occupancy": 2, "size_sqm": 32}, {"name": "Twin Deluxe", "category": "Twin Deluxe", "bed": "2 single beds", "occupancy": 2, "size_sqm": 33}),
        ("rm-eq-10", "held_out", {"name": "Villa King Pool", "category": "Pool Villa", "bed": "1 king", "occupancy": 2, "size_sqm": 75}, {"name": "King Pool Villa", "category": "Pool Villa", "bed": "King", "occupancy": 2, "size_sqm": 78}),
        ("rm-eq-11", "held_out", {"name": "Superior Double", "category": "Sup", "bed": "1 double", "occupancy": 2, "size_sqm": 26}, {"name": "Double Superior", "category": "Superior", "bed": "One double bed", "occupancy": 2, "size_sqm": 27}),
        ("rm-eq-12", "held_out", {"name": "Deluxe Queen", "category": "Dlx", "bed": "1 queen", "occupancy": 2, "size_sqm": 30}, {"name": "Queen Deluxe", "category": "Deluxe", "bed": "Queen", "occupancy": 2, "size_sqm": 31}),
        ("rm-eq-13", "held_out", {"name": "Standard Twin", "category": "Standard", "bed": "2 singles", "occupancy": 2, "size_sqm": 22}, {"name": "Twin Classic Room", "category": "Classic", "bed": "Two twins", "occupancy": 2, "size_sqm": 23}),
        ("rm-eq-14", "held_out", {"name": "Suite King", "category": "Ste", "bed": "1 king", "occupancy": 2, "size_sqm": 55}, {"name": "King Suite", "category": "Suite", "bed": "King bed", "occupancy": 2, "size_sqm": 58}),
    ]
    for cid, split, r1, r2 in eq_rooms:
        a, b = _same_hotel_pair(cid, r1, r2)
        add_r(cid, "room_equivalent", split, "equivalent", a, b)

    # 2B. Different bed types (12 separate cases)
    bed_negs = [
        ("rm-bed-01", "dev", "Deluxe King", "Deluxe", "1 king", "Deluxe Twin", "Deluxe", "2 twins"),
        ("rm-bed-02", "dev", "Superior Queen", "Superior", "1 queen", "Superior Twin", "Superior", "2 singles"),
        ("rm-bed-03", "dev", "Standard Double", "Standard", "1 double", "Standard Twin", "Standard", "2 twins"),
        ("rm-bed-04", "dev", "Executive King", "Executive", "1 king", "Executive Queen", "Executive", "1 queen"),
        ("rm-bed-05", "dev", "Junior Suite King", "Junior Suite", "1 king", "Junior Suite Twin", "Junior Suite", "2 twins"),
        ("rm-bed-06", "dev", "Premier King", "Premier", "1 king", "Premier Double", "Premier", "1 double"),
        ("rm-bed-07", "held_out", "Deluxe King", "Deluxe", "1 king", "Deluxe Double", "Deluxe", "1 double"),
        ("rm-bed-08", "held_out", "Deluxe Twin", "Deluxe", "2 twins", "Deluxe Queen", "Deluxe", "1 queen"),
        ("rm-bed-09", "held_out", "Pool Villa King", "Pool Villa", "1 king", "Pool Villa Twin", "Pool Villa", "2 twins"),
        ("rm-bed-10", "held_out", "Classic Queen", "Standard", "1 queen", "Classic Twin", "Standard", "2 singles"),
        ("rm-bed-11", "held_out", "Suite King", "Suite", "1 king", "Suite 2 Queens", "Suite", "2 queens"),
        ("rm-bed-12", "held_out", "Studio King", "Studio", "1 king", "Studio Twin", "Studio", "2 twins"),
    ]
    for cid, split, n1, c1, b1, n2, c2, b2 in bed_negs:
        a, b = _same_hotel_pair(cid, {"name": n1, "category": c1, "bed": b1, "occupancy": 2, "size_sqm": 32}, {"name": n2, "category": c2, "bed": b2, "occupancy": 2, "size_sqm": 32})
        add_r(cid, "different_bed_types", split, "separate", a, b)

    # 2C. Different categories (10 separate cases: Standard vs Superior, Family Suite vs Standard Double, etc.)
    cat_negs = [
        ("rm-cat-01", "dev", "Standard Room", "Standard", "1 king", 2, 24, "Superior Room", "Superior", "1 king", 2, 26),
        ("rm-cat-02", "dev", "Family Suite", "Family Suite", "1 king", 4, 60, "Standard Double Room", "Standard", "1 double", 2, 24),
        ("rm-cat-03", "dev", "Superior King", "Superior", "1 king", 2, 28, "Deluxe King", "Deluxe", "1 king", 2, 32),
        ("rm-cat-04", "dev", "Deluxe King", "Deluxe", "1 king", 2, 34, "Executive Suite", "Executive Suite", "1 king", 2, 54),
        ("rm-cat-05", "dev", "Standard Twin", "Standard", "2 twins", 2, 22, "Premier Twin", "Premier", "2 twins", 2, 34),
        ("rm-cat-06", "held_out", "Classic King", "Classic", "1 king", 2, 24, "Deluxe King", "Deluxe", "1 king", 2, 32),
        ("rm-cat-07", "held_out", "Junior Suite", "Junior Suite", "1 king", 2, 46, "Presidential Suite", "Presidential Suite", "1 king", 2, 110),
        ("rm-cat-08", "held_out", "Deluxe King", "Deluxe", "1 king", 2, 34, "Pool Villa", "Pool Villa", "1 king", 2, 72),
        ("rm-cat-09", "held_out", "Superior Twin", "Superior", "2 twins", 2, 28, "Family Suite", "Family Suite", "2 twins", 4, 58),
        ("rm-cat-10", "held_out", "Standard Queen", "Standard", "1 queen", 2, 22, "Club Queen", "Club", "1 queen", 2, 30),
    ]
    for cid, split, n1, c1, b1, o1, s1, n2, c2, b2, o2, s2 in cat_negs:
        a, b = _same_hotel_pair(cid, {"name": n1, "category": c1, "bed": b1, "occupancy": o1, "size_sqm": s1}, {"name": n2, "category": c2, "bed": b2, "occupancy": o2, "size_sqm": s2})
        add_r(cid, "different_room_categories", split, "separate", a, b)

    # 2D. Different occupancy or room size (>20% gap) (10 separate cases)
    for idx in range(10):
        split = "dev" if idx < 5 else "held_out"
        if idx % 2 == 0:
            r1 = {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 34}
            r2 = {"name": "Deluxe King Family", "category": "Deluxe", "bed": "1 king", "occupancy": 4, "size_sqm": 36}
        else:
            r1 = {"name": "Deluxe King Compact", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 24}
            r2 = {"name": "Deluxe King Grand", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 42}
        a, b = _same_hotel_pair(f"rm-occ-{idx+1}", r1, r2)
        add_r(f"rm-occ-{idx+1}", "different_occupancy_or_size", split, "separate", a, b)

    # 2E. Missing room attributes -> UNCERTAIN (10 cases)
    for idx in range(10):
        split = "dev" if idx < 5 else "held_out"
        if idx < 5:
            r1 = {"name": "Deluxe Room", "category": "Deluxe", "bed": None, "occupancy": 2, "size_sqm": 32}
            r2 = {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 32}
        else:
            r1 = {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": None, "size_sqm": 32}
            r2 = {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 32}
        a, b = _same_hotel_pair(f"rm-unc-{idx+1}", r1, r2)
        add_r(f"rm-unc-{idx+1}", "missing_room_attributes", split, "uncertain", a, b)

    # 2F. Same room type with different commercial terms -> EQUIVALENT room group (4 cases)
    for idx, (m1, m2, c1, c2, rf1, rf2) in enumerate([
        ("Room only", "Breakfast included", "Free cancellation 48h", "Free cancellation 48h", True, True),
        ("Breakfast included", "Breakfast included", "Non-refundable", "Free cancellation 72h", False, True),
        ("Room only", "Half board", "Non-refundable", "Free cancellation 24h", False, True),
        ("Breakfast included", "Room only", "Free cancellation 48h", "Partial penalty", True, False),
    ]):
        split = "dev" if idx < 2 else "held_out"
        r = {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 34}
        a, b = _same_hotel_pair(f"rm-com-{idx+1}", r, dict(r), meal=m1, cancellation=c1, refundable=rf1, right_kw={"meal": m2, "cancellation": c2, "refundable": rf2})
        add_r(f"rm-com-{idx+1}", "different_commercial_terms", split, "equivalent", a, b)

    # 2G. Identical room labels under different hotels -> SEPARATE (4 cases)
    for idx in range(4):
        split = "dev" if idx < 2 else "held_out"
        r = {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 34}
        a = _h(f"rm-xp-{idx+1}-a", f"Hotel North {idx+1}", canonical_id=f"hotel-north-{idx+1}", supplier="SupA", room=r)
        b = _h(f"rm-xp-{idx+1}-b", f"Hotel South {idx+1}", canonical_id=f"hotel-south-{idx+1}", supplier="SupB", room=dict(r))
        add_r(f"rm-xp-{idx+1}", "cross_property_rooms", split, "separate", a, b)

    # 2H. Hard marketing-heavy / Run-of-House rooms (6 cases — honest stress test!)
    hard_rooms = [
        ("rm-hd-01", "dev", "equivalent", {"name": "Horizon Club King — City View", "category": "Horizon Club", "bed": "1 king", "occupancy": 2, "size_sqm": 40}, {"name": "Club King Room", "category": "Club", "bed": "1 king", "occupancy": 2, "size_sqm": 42}),
        ("rm-hd-02", "dev", "uncertain", {"name": "Run of House Room", "category": None, "bed": None, "occupancy": 2, "size_sqm": None}, {"name": "Deluxe King Room", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 32}),
        ("rm-hd-03", "dev", "uncertain", {"name": "Guest Room", "category": None, "bed": None, "occupancy": 2, "size_sqm": None}, {"name": "Guest Room King", "category": "Standard", "bed": "1 king", "occupancy": 2, "size_sqm": 25}),
        ("rm-hd-04", "held_out", "equivalent", {"name": "Executive Lagoon King Room", "category": "Executive Lagoon", "bed": "1 king", "occupancy": 2, "size_sqm": 44}, {"name": "Executive King", "category": "Executive", "bed": "1 king", "occupancy": 2, "size_sqm": 45}),
        ("rm-hd-05", "held_out", "uncertain", {"name": "Deluxe Room Garden Wing", "category": "Deluxe", "bed": None, "occupancy": None, "size_sqm": 34}, {"name": "Deluxe King", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 34}),
        ("rm-hd-06", "held_out", "separate", {"name": "Deluxe King Balcony", "category": "Deluxe", "bed": "1 king", "occupancy": 2, "size_sqm": 34}, {"name": "Deluxe Twin Balcony", "category": "Deluxe", "bed": "2 twins", "occupancy": 2, "size_sqm": 34}),
    ]
    for cid, split, exp, r1, r2 in hard_rooms:
        a, b = _same_hotel_pair(cid, r1, r2)
        add_r(cid, "hard_room_marketing_labels", split, exp, a, b)

    # =====================================================================
    # 3. EXPERIENCE ADVERSARIAL CASES (72 pairs across all 5 classes!)
    # =====================================================================

    # 3A. Exact equivalent variants (14 cases — including commercial-only differences!)
    eq_exps = [
        ("ex-eq-01", "dev", "Tanah Lot Temple", "Tanah Lot Entry Ticket", "Tanah Lot Temple Admission", "Bali", "Standard entry", True, False, 120, None),
        ("ex-eq-02", "dev", "Grand Palace Bangkok", "Grand Palace Guided Tour", "Royal Grand Palace Walk with Guide", "Bangkok", "Standard entry", True, True, 180, None),
        ("ex-eq-03", "dev", "Gardens by the Bay", "Cloud Forest & Flower Dome Pass", "Gardens by the Bay Conservatory Entry", "Singapore", "Standard entry", False, False, 150, None),
        ("ex-eq-04", "dev", "Burj Khalifa", "At The Top 124/125 Entry", "Burj Khalifa Level 124+125 Ticket", "Dubai", "Standard entry", False, False, 90, None),
        ("ex-eq-05", "dev", "Fushimi Inari Shrine", "Fushimi Inari Morning Guided Walk", "Fushimi Inari Shrine Guided Tour", "Kyoto", "Standard entry", True, False, 120, None),
        ("ex-eq-06", "dev", "Amber Fort", "Amber Fort Heritage Tour + Pickup", "Amer Fort Guided Tour with Hotel Transfer", "Jaipur", "Standard entry", True, True, 180, None),
        ("ex-eq-07", "dev", "Uluwatu Temple", "Uluwatu Kecak Sunset Entry", "Uluwatu Temple & Kecak Ticket", "Bali", "Reserved seating", False, False, 120, None),
        ("ex-eq-08", "held_out", "Wat Arun", "Wat Arun Guided Visit", "Temple of Dawn Guided Entry", "Bangkok", "Standard entry", True, False, 90, None),
        ("ex-eq-09", "held_out", "Kiyomizu-dera", "Kiyomizu Temple Cultural Walk", "Kiyomizu-dera Guided Walk", "Kyoto", "Standard entry", True, False, 120, None),
        ("ex-eq-10", "held_out", "Hawa Mahal", "Hawa Mahal Skip-the-Line Entry", "Palace of Winds Fast-Track Ticket", "Jaipur", "Skip-the-line", False, False, 60, None),
        ("ex-eq-11", "held_out", "Dubai Desert Reserve", "Desert Safari with BBQ Dinner", "Evening Desert Conservation & BBQ", "Dubai", "Guided convoy", True, True, 300, "BBQ dinner"),
        ("ex-eq-12", "held_out", "Sentosa Cable Car", "Sentosa Sky Pass", "Mount Faber Cable Car Pass", "Singapore", "Standard entry", False, False, 90, None),
        ("ex-eq-13", "held_out", "Tegallalang Rice Terrace", "Tegallalang Guided Walk", "Rice Terrace Cultural Stroll", "Bali", "Standard entry", True, True, 150, None),
        ("ex-eq-14", "held_out", "Chinatown Food Trail", "Bangkok Yaowarat Evening Food Walk", "Yaowarat Street Food Guided Tour", "Bangkok", "Tasting pass", True, False, 150, "Street tastings"),
    ]
    for cid, split, attr, n1, n2, dest, acc, gd, tr, dur, meal in eq_exps:
        add_e(cid, "experience_equivalent", split, "equivalent",
              _e(f"{cid}-a", n1, attr, supplier="ExpA", dest=dest, access=acc, guide=gd, transfers=tr, duration=dur, meal=meal, cancellation="Non-refundable", refundable=False, total_price=1400),
              _e(f"{cid}-b", n2, attr, supplier="ExpB", dest=dest, access=acc, guide=gd, transfers=tr, duration=dur, meal=meal, cancellation="Free cancellation 24h", refundable=True, total_price=1650))

    # 3B. Same attraction, different inclusions (18 cases: access, private vs group, optional vs included transfers, guide, duration, meal)
    diff_inc = [
        ("ex-di-01", "dev", "Tanah Lot Temple", dict(access="Standard entry", guide=False, transfers=False, duration=90), dict(access="VIP terrace", guide=False, transfers=False, duration=90), "admission_type"),
        ("ex-di-02", "dev", "Amber Fort", dict(guide=True, group_mode="group", transfers=True, duration=180), dict(guide=True, group_mode="private", transfers=True, duration=180), "private_vs_group"),
        ("ex-di-03", "dev", "Uluwatu Temple", dict(transfers=True, transfers_status="included", guide=True, duration=180), dict(transfers=False, transfers_status="optional_paid", guide=True, duration=180), "optional_vs_included_transfer"),
        ("ex-di-04", "dev", "Grand Palace Bangkok", dict(guide=False, transfers=False, duration=120), dict(guide=True, transfers=True, duration=180), "guide_transfer_duration"),
        ("ex-di-05", "dev", "Burj Khalifa", dict(access="Level 124/125", duration=90, guide=False, transfers=False), dict(access="SKY Level 148 Lounge", duration=120, guide=False, transfers=False), "admission_tier"),
        ("ex-di-06", "dev", "Fushimi Inari Shrine", dict(guide=True, group_mode="group", transfers=False, duration=120), dict(guide=True, group_mode="private", transfers=False, duration=120), "private_vs_group"),
        ("ex-di-07", "dev", "Gardens by the Bay", dict(access="Standard entry", guide=False, transfers=False, duration=120), dict(access="Skip-the-line + OCBC Skyway", guide=False, transfers=False, duration=120), "admission_type"),
        ("ex-di-08", "dev", "Ubud Cycling Trail", dict(equipment=["bike", "helmet"], meal=None, transfers=True, duration=180), dict(equipment=["bike", "helmet"], meal="Organic lunch", transfers=True, duration=180), "meal_difference"),
        ("ex-di-09", "dev", "Dubai Marina Cruise", dict(meal=None, transfers=False, guide=False, duration=90), dict(meal="Buffet dinner", transfers=True, guide=False, duration=120), "meal_transfer_duration"),
        ("ex-di-10", "held_out", "Kiyomizu-dera", dict(guide=False, transfers=False, duration=90), dict(guide=True, transfers=True, duration=150), "guide_transfer_duration"),
        ("ex-di-11", "held_out", "City Palace Jaipur", dict(access="Standard entry", guide=False, transfers=False, duration=90), dict(access="Royal Rooms Private Access", guide=True, transfers=False, duration=120), "admission_guide"),
        ("ex-di-12", "held_out", "Wat Pho", dict(guide=True, group_mode="group", transfers=False, duration=90), dict(guide=True, group_mode="private", transfers=False, duration=90), "private_vs_group"),
        ("ex-di-13", "held_out", "Nusa Penida Snorkel", dict(transfers=True, transfers_status="included", equipment=["snorkel"], duration=360), dict(transfers=False, transfers_status="optional_paid", equipment=["snorkel"], duration=360), "optional_vs_included_transfer"),
        ("ex-di-14", "held_out", "Arashiyama Bamboo Grove", dict(duration=90, guide=True, transfers=False), dict(duration=210, guide=True, transfers=False), "duration_difference"),
        ("ex-di-15", "held_out", "Singapore Night Safari", dict(access="Tram entry", transfers=False, guide=False, duration=150), dict(access="VIP Buggy + Priority", transfers=True, guide=True, duration=180), "vip_vs_standard"),
        ("ex-di-16", "held_out", "Al Marmoom Stargazing", dict(meal=None, equipment=["telescope"], transfers=True, duration=150), dict(meal="Bedouin dinner", equipment=["telescope"], transfers=True, duration=150), "meal_difference"),
        ("ex-di-17", "held_out", "Johari Bazaar Craft Walk", dict(group_mode="group", guide=True, transfers=False, duration=120), dict(group_mode="private", guide=True, transfers=False, duration=120), "private_vs_group"),
        ("ex-di-18", "held_out", "Chao Phraya Dinner Cruise", dict(transfers=True, transfers_status="included", meal="Thai buffet", duration=120), dict(transfers=False, transfers_status="excluded", meal="Thai buffet", duration=120), "transfer_difference"),
    ]
    for cid, split, attr, kw1, kw2, subcat in diff_inc:
        add_e(cid, f"experience_{subcat}", split, "different_inclusions",
              _e(f"{cid}-a", f"{attr} Option A", attr, supplier="ExpA", **kw1),
              _e(f"{cid}-b", f"{attr} Option B", attr, supplier="ExpB", **kw2))

    # 3C. Related experiences (12 cases: multi-attraction bundle vs single ticket)
    rel_exps = [
        ("ex-rel-01", "dev", "Uluwatu Temple", ["Uluwatu Temple"], "South Bali Temples Day Tour", ["Uluwatu Temple", "GWK Park", "Jimbaran Beach"]),
        ("ex-rel-02", "dev", "Grand Palace Bangkok", ["Grand Palace Bangkok"], "Bangkok Three Temples Combo", ["Grand Palace Bangkok", "Wat Pho", "Wat Arun"]),
        ("ex-rel-03", "dev", "Amber Fort", ["Amber Fort"], "Jaipur Royal Forts Full-Day Pass", ["Amber Fort", "Jaigarh Fort", "Nahargarh Fort"]),
        ("ex-rel-04", "dev", "Fushimi Inari Shrine", ["Fushimi Inari Shrine"], "Kyoto Highlights Full Day", ["Fushimi Inari Shrine", "Kiyomizu-dera", "Kinkaku-ji"]),
        ("ex-rel-05", "dev", "Gardens by the Bay", ["Gardens by the Bay"], "Marina Bay Combo Pass", ["Gardens by the Bay", "ArtScience Museum"]),
        ("ex-rel-06", "dev", "Burj Khalifa", ["Burj Khalifa"], "Downtown Dubai Combo", ["Burj Khalifa", "Dubai Aquarium"]),
        ("ex-rel-07", "held_out", "Tanah Lot Temple", ["Tanah Lot Temple"], "West Bali UNESCO Heritage Bundle", ["Tanah Lot Temple", "Taman Ayun", "Jatiluwih"]),
        ("ex-rel-08", "held_out", "Wat Arun", ["Wat Arun"], "Chao Phraya River & Temples Pass", ["Wat Arun", "Wat Pho"]),
        ("ex-rel-09", "held_out", "Hawa Mahal", ["Hawa Mahal"], "Pink City Architectural Combo", ["Hawa Mahal", "Jantar Mantar", "City Palace"]),
        ("ex-rel-10", "held_out", "Arashiyama Bamboo Grove", ["Arashiyama Bamboo Grove"], "West Kyoto Scenic Day Bundle", ["Arashiyama Bamboo Grove", "Tenryu-ji", "Togetsukyo"]),
        ("ex-rel-11", "held_out", "Sentosa Cable Car", ["Sentosa Cable Car"], "Sentosa Island Fun Pass", ["Sentosa Cable Car", "S.E.A. Aquarium"]),
        ("ex-rel-12", "held_out", "Al Fahidi Historic District", ["Al Fahidi Historic District"], "Old Dubai Creek & Souks Bundle", ["Al Fahidi Historic District", "Gold Souk", "Spice Souk"]),
    ]
    for cid, split, a1, cov1, a2, cov2 in rel_exps:
        add_e(cid, "experience_bundles", split, "related",
              _e(f"{cid}-a", f"{a1} Ticket", a1, included_attractions=cov1),
              _e(f"{cid}-b", a2, a2, included_attractions=cov2))

    # 3D. Different experiences with misleadingly similar titles (16 hard negatives!)
    diff_exps = [
        ("ex-df-01", "dev", "Bali", "Tanah Lot Sunset Temple Tour", "Tanah Lot Temple", -8.6211, 115.0868, "Uluwatu Sunset Temple Tour", "Uluwatu Temple", -8.8291, 115.0849),
        ("ex-df-02", "dev", "Bangkok", "Wat Arun Sunset Boat Tour", "Wat Arun", 13.7437, 100.4889, "Wat Saket Sunset Temple Tour", "Wat Saket", 13.7539, 100.5066),
        ("ex-df-03", "dev", "Kyoto", "Kiyomizu-dera Morning Shrine Walk", "Kiyomizu-dera", 34.9949, 135.7850, "Fushimi Inari Morning Shrine Walk", "Fushimi Inari Shrine", 34.9671, 135.7727),
        ("ex-df-04", "dev", "Jaipur", "Amber Fort Sunset Heritage Tour", "Amber Fort", 26.9855, 75.8513, "Nahargarh Fort Sunset Heritage Tour", "Nahargarh Fort", 26.9373, 75.8155),
        ("ex-df-05", "dev", "Singapore", "Chinatown Heritage Food Walk", "Chinatown Singapore", 1.2836, 103.8440, "Little India Heritage Food Walk", "Little India Singapore", 1.3066, 103.8518),
        ("ex-df-06", "dev", "Dubai", "Palm Jumeirah Yacht Sunset Cruise", "Palm Jumeirah", 25.1124, 55.1390, "Dubai Creek Dhow Sunset Cruise", "Dubai Creek", 25.2632, 55.3075),
        ("ex-df-07", "dev", "Bali", "Ubud Rice Terrace Walk", "Tegallalang Rice Terrace", -8.4312, 115.2793, "Jatiluwih Rice Terrace Walk", "Jatiluwih Rice Terrace", -8.3688, 115.1322),
        ("ex-df-08", "dev", "Bangkok", "Chatuchak Weekend Market Walk", "Chatuchak Market", 13.7999, 100.5509, "Damnoen Saduak Floating Market", "Damnoen Saduak", 13.5194, 99.9592),
        ("ex-df-09", "held_out", "Kyoto", "Kinkaku-ji Golden Pavilion Tour", "Kinkaku-ji", 35.0394, 135.7292, "Ginkaku-ji Silver Pavilion Tour", "Ginkaku-ji", 35.0270, 135.7982),
        ("ex-df-10", "held_out", "Jaipur", "Jaigarh Fort Guided Tour", "Jaigarh Fort", 26.9851, 75.8456, "Albert Hall Museum Guided Tour", "Albert Hall Museum", 26.9116, 75.8194),
        ("ex-df-11", "held_out", "Singapore", "Botanic Gardens Orchid Walk", "Singapore Botanic Gardens", 1.3138, 103.8159, "MacRitchie Treetop Walk", "MacRitchie Reservoir", 1.3448, 103.8224),
        ("ex-df-12", "held_out", "Dubai", "Museum of the Future Entry", "Museum of the Future", 25.2192, 55.2819, "Dubai Frame Observatory Entry", "Dubai Frame", 25.2355, 55.3003),
        ("ex-df-13", "held_out", "Bali", "Tirta Empul Purification Visit", "Tirta Empul", -8.4157, 115.3153, "Besakih Mother Temple Visit", "Besakih Temple", -8.3743, 115.4509),
        ("ex-df-14", "held_out", "Bangkok", "Jim Thompson House Tour", "Jim Thompson House", 13.7492, 100.5283, "Bangkok National Museum Tour", "Bangkok National Museum", 13.7576, 100.4923),
        ("ex-df-15", "held_out", "Kyoto", "Nishiki Market Food Stroll", "Nishiki Market", 35.0050, 135.7649, "Philosopher's Path Cultural Stroll", "Philosopher's Path", 35.0268, 135.7955),
        ("ex-df-16", "held_out", "Bali", "Sanur Sunrise Kayak", "Sanur Beach", -8.6948, 115.2627, "Canggu Sunset Surf Lesson", "Batu Bolong Beach", -8.6594, 115.1301),
    ]
    for cid, split, dest, n1, a1, la1, ga1, n2, a2, la2, ga2 in diff_exps:
        add_e(cid, "different_attractions_similar_names", split, "different",
              _e(f"{cid}-a", n1, a1, dest=dest, lat=la1, lng=ga1),
              _e(f"{cid}-b", n2, a2, dest=dest, lat=la2, lng=ga2))

    # 3E. Uncertain / incomplete experience entitlements (12 cases -> insufficient_evidence!)
    for idx in range(12):
        split = "dev" if idx < 6 else "held_out"
        attr = f"Heritage Cultural Pavilion {idx+1}"
        if idx % 3 == 0:
            # Missing duration
            a = _e(f"ex-un-{idx+1}-a", f"{attr} Tour", attr, duration=None)
            b = _e(f"ex-un-{idx+1}-b", f"{attr} Tour", attr, duration=120)
        elif idx % 3 == 1:
            # Missing transfers inclusion
            a = _e(f"ex-un-{idx+1}-a", f"{attr} Guided Pass", attr, transfers=None)
            b = _e(f"ex-un-{idx+1}-b", f"{attr} Guided Pass", attr, transfers=True)
        else:
            # Missing coordinates
            a = _e(f"ex-un-{idx+1}-a", f"{attr} Admission", attr, lat=None, lng=None)
            b = _e(f"ex-un-{idx+1}-b", f"{attr} Admission", attr, lat=None, lng=None)
        add_e(f"ex-un-{idx+1}", "missing_entitlements_uncertain", split, "insufficient_evidence", a, b)

    # 3F. Hard cross-supplier attraction alias & access synonym cases (6 brutal real-world cases!)
    hard_exps = [
        # Different attraction alias names for same temple at identical coordinates (exposes real string-only limit!)
        ("ex-hd-01", "dev", "equivalent",
         _e("ex-hd-01-a", "Wat Arun Guided Entry", "Wat Arun", dest="Bangkok", lat=13.7437, lng=100.4889, duration=90, access="Standard entry", guide=True, transfers=False),
         _e("ex-hd-01-b", "Temple of Dawn Guided Visit", "Temple of Dawn", dest="Bangkok", lat=13.7438, lng=100.4890, duration=90, access="Standard entry", guide=True, transfers=False)),
        # Skip-the-line vs Fast-Track wording synonym
        ("ex-hd-02", "dev", "equivalent",
         _e("ex-hd-02-a", "Hawa Mahal Skip-the-Line", "Hawa Mahal", dest="Jaipur", lat=26.9239, lng=75.8267, duration=60, access="Skip-the-line", guide=False, transfers=False),
         _e("ex-hd-02-b", "Hawa Mahal Fast-Track", "Hawa Mahal", dest="Jaipur", lat=26.9240, lng=75.8268, duration=60, access="Fast-Track entry", guide=False, transfers=False)),
        # Same attraction alias in Jaipur ("Amer Fort" vs "Amber Fort")
        ("ex-hd-03", "held_out", "equivalent",
         _e("ex-hd-03-a", "Amber Fort Tour", "Amber Fort", dest="Jaipur", lat=26.9855, lng=75.8513, duration=150, access="Standard entry", guide=True, transfers=True),
         _e("ex-hd-03-b", "Amer Fort Guided Tour", "Amer Fort", dest="Jaipur", lat=26.9856, lng=75.8514, duration=150, access="Standard entry", guide=True, transfers=True)),
        # Missing guide flag on one listing -> insufficient_evidence
        ("ex-hd-04", "held_out", "insufficient_evidence",
         _e("ex-hd-04-a", "Kiyomizu-dera Visit", "Kiyomizu-dera", dest="Kyoto", lat=34.9949, lng=135.7850, duration=120, access="Standard entry", guide=None, transfers=False),
         _e("ex-hd-04-b", "Kiyomizu-dera Guided Visit", "Kiyomizu-dera", dest="Kyoto", lat=34.9950, lng=135.7851, duration=120, access="Standard entry", guide=True, transfers=False)),
        # Different temples with nearly identical sunset tour title in Bali (same interest, 22 km apart -> different!)
        ("ex-hd-05", "dev", "different",
         _e("ex-hd-05-a", "Sacred Cliff Sunset Temple Tour", "Uluwatu Temple", dest="Bali", lat=-8.8291, lng=115.0849, duration=180, access="Standard entry", guide=True, transfers=True),
         _e("ex-hd-05-b", "Sacred Sea Sunset Temple Tour", "Tanah Lot Temple", dest="Bali", lat=-8.6211, lng=115.0868, duration=180, access="Standard entry", guide=True, transfers=True)),
        # Same attraction, one missing access type -> insufficient_evidence
        ("ex-hd-06", "held_out", "insufficient_evidence",
         _e("ex-hd-06-a", "Burj Khalifa Ticket", "Burj Khalifa", dest="Dubai", lat=25.1972, lng=55.2744, duration=90, access=None, guide=False, transfers=False),
         _e("ex-hd-06-b", "Burj Khalifa Level 124 Entry", "Burj Khalifa", dest="Dubai", lat=25.1972, lng=55.2744, duration=90, access="Level 124", guide=False, transfers=False)),
    ]
    for cid, split, exp, ea, eb in hard_exps:
        add_e(cid, "hard_experience_aliases_and_unknowns", split, exp, ea, eb)

    return {
        "suite_version": "prism-adversarial-v1",
        "hotel_cases": hotel_cases,
        "room_cases": room_cases,
        "experience_cases": experience_cases,
        "cluster_cases": cluster_cases,
    }


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    prec = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    rec = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    f1 = round(2 * prec * rec / (prec + rec), 4) if (prec + rec) else 0.0
    return {"precision": prec, "recall": rec, "f1": f1}


def evaluate_adversarial_suite(*, split_filter: str | None = None) -> dict[str, Any]:
    """Run the full independent adversarial suite and compute all Section 12 metrics."""
    started = time.perf_counter()
    suite = build_adversarial_suite()

    h_cases = [c for c in suite["hotel_cases"] if not split_filter or c["split"] == split_filter]
    r_cases = [c for c in suite["room_cases"] if not split_filter or c["split"] == split_filter]
    e_cases = [c for c in suite["experience_cases"] if not split_filter or c["split"] == split_filter]
    cl_cases = [c for c in suite["cluster_cases"] if not split_filter or c["split"] == split_filter]

    # --- 1. Hotel evaluation (including candidate-generation recall, confirmed precision, uncertain rate) ---
    h_all_offers = [o for c in h_cases for o in (c["left"], c["right"])]
    h_cand_pairs = generate_hotel_candidate_pairs(h_all_offers)
    h_pos_total = h_cand_hit = 0
    h_tp = h_fp = h_fn = h_tn = 0
    h_uncertain_pred = 0
    h_uncertain_gt_total = h_uncertain_gt_captured = 0
    h_by_split: dict[str, Counter] = defaultdict(Counter)
    h_by_cat: dict[str, Counter] = defaultdict(Counter)

    for c in h_cases:
        lid, rid = sorted((c["left"]["id"], c["right"]["id"]))
        exp = c["expected"]
        in_cands = (lid, rid) in h_cand_pairs
        if exp == "merge":
            h_pos_total += 1
            if in_cands:
                h_cand_hit += 1

        ev = evaluate_hotel_pair(c["left"], c["right"])
        pred = ev["classification"]  # merge | uncertain | separate
        if pred == "uncertain":
            h_uncertain_pred += 1

        sp, cat = c["split"], c["category"]
        if exp == "uncertain":
            h_uncertain_gt_total += 1
            if pred == "uncertain":
                h_uncertain_gt_captured += 1
                h_by_split[sp]["unc_ok"] += 1
                h_by_cat[cat]["unc_ok"] += 1
            elif pred == "merge":
                # Auto-merging an uncertain pair is a false positive!
                h_fp += 1
                h_by_split[sp]["fp"] += 1
                h_by_cat[cat]["fp"] += 1
        elif exp == "merge":
            if pred == "merge":
                h_tp += 1
                h_by_split[sp]["tp"] += 1
                h_by_cat[cat]["tp"] += 1
            else:
                h_fn += 1
                h_by_split[sp]["fn"] += 1
                h_by_cat[cat]["fn"] += 1
        else:  # separate
            if pred == "merge":
                h_fp += 1
                h_by_split[sp]["fp"] += 1
                h_by_cat[cat]["fp"] += 1
            else:
                h_tn += 1
                h_by_split[sp]["tn"] += 1
                h_by_cat[cat]["tn"] += 1

    # --- 2. Transitive cluster-level consistency metrics ---
    pure_clusters = 0
    total_clusters = 0
    transitive_false_merges = 0
    transitive_conflicts_blocked = 0
    for cl in cl_cases:
        groups, diags = cluster_hotels_with_diagnostics(cl["offers"])
        total_clusters += len(groups)
        fa, fc = cl["forbidden_same_cluster"]
        if any("TRANSITIVE_CLUSTER_CONFLICT" in d.get("reason_codes", []) for d in diags):
            transitive_conflicts_blocked += 1
        contaminated = False
        for g in groups:
            ids = {o["id"] for o in g}
            if fa in ids and fc in ids:
                transitive_false_merges += 1
                contaminated = True
            else:
                pure_clusters += 1

    # --- 3. Room evaluation ---
    r_tp = r_fp = r_fn = r_tn = 0
    r_uncertain_pred = 0
    r_uncertain_gt_total = r_uncertain_gt_captured = 0
    for c in r_cases:
        exp = c["expected"]
        ev = evaluate_room_pair(c["left"], c["right"])
        pred = ev["classification"]  # equivalent | uncertain | separate
        if pred == "uncertain":
            r_uncertain_pred += 1
        if exp == "uncertain":
            r_uncertain_gt_total += 1
            if pred == "uncertain":
                r_uncertain_gt_captured += 1
            elif pred == "equivalent":
                r_fp += 1
        elif exp == "equivalent":
            if pred == "equivalent":
                r_tp += 1
            else:
                r_fn += 1
        else:
            if pred == "equivalent":
                r_fp += 1
            else:
                r_tn += 1

    # --- 4. Experience multiclass evaluation (all 5 classes!) ---
    exp_classes = ["equivalent", "different_inclusions", "related", "different", "insufficient_evidence"]
    e_all_offers = [o for c in e_cases for o in (c["left"], c["right"])]
    e_cand_pairs = generate_experience_candidate_pairs(e_all_offers)
    e_pos_total = e_cand_hit = 0
    confusion: dict[str, dict[str, int]] = {ec: {pc: 0 for pc in exp_classes} for ec in exp_classes}
    e_uncertain_pred = 0

    for c in e_cases:
        lid, rid = sorted((c["left"]["id"], c["right"]["id"]))
        exp = c["expected"]
        if exp in ("equivalent", "different_inclusions", "related"):
            e_pos_total += 1
            if (lid, rid) in e_cand_pairs:
                e_cand_hit += 1
        ev = evaluate_experience_pair(c["left"], c["right"])
        pred = ev["classification"]
        if pred not in exp_classes:
            pred = "insufficient_evidence"
        if pred == "insufficient_evidence":
            e_uncertain_pred += 1
        confusion[exp][pred] += 1

    per_class: dict[str, dict[str, Any]] = {}
    for cls in exp_classes:
        c_tp = confusion[cls][cls]
        c_fp = sum(confusion[other][cls] for other in exp_classes if other != cls)
        c_fn = sum(confusion[cls][other] for other in exp_classes if other != cls)
        support = sum(confusion[cls].values())
        per_class[cls] = {"support": support, "tp": c_tp, "fp": c_fp, "fn": c_fn, **_prf(c_tp, c_fp, c_fn)}
    macro_f1 = round(sum(per_class[c]["f1"] for c in exp_classes) / len(exp_classes), 4)
    exp_correct = sum(confusion[c][c] for c in exp_classes)
    exp_accuracy = round(exp_correct / len(e_cases), 4) if e_cases else 1.0

    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)
    total_pairs = len(h_cases) + len(r_cases) + len(e_cases)
    total_uncertain_pred = h_uncertain_pred + r_uncertain_pred + e_uncertain_pred

    return {
        "suite_version": suite["suite_version"],
        "algorithm_version": ALGORITHM_VERSION,
        "split_filter": split_filter or "all",
        "total_pair_examples": total_pairs,
        "total_cluster_scenarios": len(cl_cases),
        "runtime_ms": runtime_ms,
        "overall_uncertain_decision_rate": round(total_uncertain_pred / total_pairs, 4) if total_pairs else 0.0,
        "overall_automatic_decision_coverage": round(1.0 - (total_uncertain_pred / total_pairs), 4) if total_pairs else 1.0,
        "hotels": {
            "total": len(h_cases),
            "candidate_generation_recall": round(h_cand_hit / h_pos_total, 4) if h_pos_total else 1.0,
            "tp": h_tp, "fp": h_fp, "fn": h_fn, "tn": h_tn,
            **_prf(h_tp, h_fp, h_fn),
            "uncertain_decision_rate": round(h_uncertain_pred / len(h_cases), 4) if h_cases else 0.0,
            "automatic_decision_coverage": round(1.0 - h_uncertain_pred / len(h_cases), 4) if h_cases else 1.0,
            "uncertain_gt_total": h_uncertain_gt_total,
            "uncertain_gt_captured": h_uncertain_gt_captured,
            "by_split": {k: dict(v) for k, v in sorted(h_by_split.items())},
        },
        "hotel_clusters": {
            "scenarios": len(cl_cases),
            "total_clusters_produced": total_clusters,
            "pure_clusters": pure_clusters,
            "cluster_precision": round(pure_clusters / total_clusters, 4) if total_clusters else 1.0,
            "transitive_false_merges": transitive_false_merges,
            "transitive_conflicts_blocked": transitive_conflicts_blocked,
        },
        "rooms": {
            "total": len(r_cases),
            "tp": r_tp, "fp": r_fp, "fn": r_fn, "tn": r_tn,
            **_prf(r_tp, r_fp, r_fn),
            "uncertain_decision_rate": round(r_uncertain_pred / len(r_cases), 4) if r_cases else 0.0,
            "automatic_decision_coverage": round(1.0 - r_uncertain_pred / len(r_cases), 4) if r_cases else 1.0,
            "uncertain_gt_total": r_uncertain_gt_total,
            "uncertain_gt_captured": r_uncertain_gt_captured,
        },
        "experiences": {
            "total": len(e_cases),
            "candidate_generation_recall": round(e_cand_hit / e_pos_total, 4) if e_pos_total else 1.0,
            "multiclass_accuracy": exp_accuracy,
            "macro_f1": macro_f1,
            "uncertain_decision_rate": round(e_uncertain_pred / len(e_cases), 4) if e_cases else 0.0,
            "automatic_decision_coverage": round(1.0 - e_uncertain_pred / len(e_cases), 4) if e_cases else 1.0,
            "per_class": per_class,
            "confusion_matrix": confusion,
        },
        "note": (
            "Independent adversarial suite authored without supplier_feeds.py transformations. "
            "Uncertain/ambiguous examples are explicitly evaluated rather than excluded."
        ),
    }
