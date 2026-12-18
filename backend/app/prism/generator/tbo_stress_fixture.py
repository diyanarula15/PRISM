"""Deterministic 70-supplier hotel/room GDS chaos + 150-variant Burj Khalifa stress fixture.

Directly models TBO's finale problem statement:
1. 70 distinct OTA/GDS/bedbank suppliers naming the same Dubai & Bali properties with
   abbreviations, jittered GPS, and messy GDS room strings ('STANDARD', 'STNDRD', 'STD',
   'STNDRD-DBL-RO-NRF', 'DLX-KNG-SV-BB', 'SUP-2TWN-HB-NS', 'ROH-DBL-RO', etc.), plus
   deliberate sister-property lookalike traps and 5% malformed records for #01 quarantine.
2. 150 unstructured free-text Burj Khalifa sightseeing listings across 40+ suppliers varying
   deck tiers (124/125, 148 SKY, 152-154 Lounge), prime vs non-prime slots, hotel pickup vs
   negated "without transfers", dinner/lunch/high tea, light & sound / fountain shows, and
   combo attractions (Dubai Aquarium) — with isolated ground-truth variant labels so exact
   precision & zero cross-inclusion false merges can be proven programmatically.
"""

from __future__ import annotations

import random
from typing import Any

SEVENTY_SUPPLIERS: tuple[str, ...] = (
    "Hotelbeds", "WebBeds", "Expedia Rapid", "Agoda Wholesale", "DOTW",
    "RezLive", "RateHawk", "Bonotel", "Miki Travel", "Travco",
    "DidaTravel", "GoGlobal", "Restel", "Jumbo Tours", "Tourico",
    "GTA Wholesale", "JacTravel", "RTS Travel", "TBO Direct", "Bedsonline",
    "Sunhotels", "RoomsXML", "Stuba", "Methabook", "Yalago",
    "HPro Travel", "W2M Bedbank", "Smyrooms", "HyperGuest", "DerbySoft",
    "SiteMinder Direct", "Roibos", "Nuitee", "CuddlyNest Pro", "Trip.com B2B",
    "Fliggy Wholesale", "Rakuten Travel X", "Jalan B2B", "MakeMyTrip B2B", "Cleartrip Wholesale",
    "Yatra Partner", "EaseMyTrip B2B", "Despegar Supply", "Omnibees", "HCN Direct",
    "Sabre GDS", "Amadeus Content", "Travelport GDS", "Priceline Partner", "Booking Connectivity",
    "Hostelworld Supply", "Klook Partner", "GetYourGuide B2B", "Viator Supply", "Tiqets Partner",
    "Headout Supply", "Musement B2B", "Rayna Tours", "Arabian Adventures", "Desert Gate",
    "Orient Tours", "Alpha Destination", "SNTTA Emirates", "Dnata Attractions", "Big Bus Supply",
    "Gray Line UAE", "Travco Experiences", "Bali Discovery", "Panorama Destination", "Kura-Kura Direct",
)

# Canonical Dubai & Bali anchor hotels + deliberate lookalike traps (>700 m away or different street/brand)
_HOTEL_BLUEPRINTS: tuple[dict[str, Any], ...] = (
    {
        "truth_id": "canon-dxb-jwmarquis",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.1856,
        "lng": 55.2582,
        "address_variants": (
            "Sheikh Zayed Road 68, Business Bay, Dubai",
            "68 Sheikh Zayed Rd, Business Bay",
            "Sheikh Zayed Road No. 68, Dubai",
        ),
        "name_variants": (
            "JW Marriott Marquis Hotel Dubai",
            "J.W. Marriott Marquis Htl Dubai",
            "JW MARRIOTT MARQUIS DUBAI",
            "JW Marriott Marquis Twr Dubai",
        ),
        "stars": 5,
    },
    {
        "truth_id": "canon-dxb-jwmarina-TRAP",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.0764,
        "lng": 55.1404,  # ~16.8 km away -> MUST NEVER MERGE with JW Marriott Marquis!
        "address_variants": (
            "66 Al Marsa Street, Dubai Marina, Dubai",
            "66 Al Marsa St, Marina",
        ),
        "name_variants": (
            "JW Marriott Hotel Marina Dubai",
            "J.W. Marriott Marina Htl Dubai",
        ),
        "stars": 5,
    },
    {
        "truth_id": "canon-dxb-address-dt",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.1945,
        "lng": 55.2788,
        "address_variants": (
            "Sheikh Mohammed Bin Rashid Blvd 14, Downtown Dubai",
            "14 Sheikh Mohammed Bin Rashid Boulevard, Downtown",
        ),
        "name_variants": (
            "Address Downtown Dubai",
            "The Address Downtown Htl",
            "Address Dwtwn Hotel Dubai",
        ),
        "stars": 5,
    },
    {
        "truth_id": "canon-dxb-address-blvd-TRAP",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.2008,
        "lng": 55.2762,  # ~750 m away + different street number -> MUST NEVER MERGE!
        "address_variants": (
            "Sheikh Mohammed Bin Rashid Blvd 88, Downtown Dubai",
            "88 Sheikh Mohammed Bin Rashid Bvd",
        ),
        "name_variants": (
            "Address Boulevard Dubai",
            "Address Blvd Htl Dubai",
        ),
        "stars": 5,
    },
    {
        "truth_id": "canon-dxb-rove-dt",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.1994,
        "lng": 55.2825,
        "address_variants": (
            "312 Al Mustaqbal Street, Zabeel 2, Dubai",
            "Al Mustaqbal St 312, Downtown Dubai",
        ),
        "name_variants": (
            "Rove Downtown Dubai",
            "Rove Downtown Htl",
            "ROVE DWTWN DUBAI",
        ),
        "stars": 3,
    },
    {
        "truth_id": "canon-dxb-atlantis-palm",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.1304,
        "lng": 55.1171,
        "address_variants": (
            "Crescent Road 1, Palm Jumeirah, Dubai",
            "1 Crescent Rd, The Palm",
        ),
        "name_variants": (
            "Atlantis The Palm Dubai",
            "Atlantis The Palm Rsrt Dubai",
            "ATLANTIS THE PALM HOTEL",
        ),
        "stars": 5,
    },
    {
        "truth_id": "canon-dxb-sofitel-dt",
        "city": "Dubai",
        "country": "AE",
        "lat": 25.1997,
        "lng": 55.2684,
        "address_variants": (
            "Sheikh Zayed Road 22, Downtown Dubai",
            "22 Sheikh Zayed Rd, Downtown",
        ),
        "name_variants": (
            "Sofitel Dubai Downtown",
            "Sofitel Dwtwn Htl Dubai",
        ),
        "stars": 5,
    },
    {
        "truth_id": "canon-bali-ubud-lotus",
        "city": "Bali",
        "country": "ID",
        "lat": -8.5065,
        "lng": 115.2621,
        "address_variants": (
            "Jalan Raya Ubud 18, Ubud, Bali",
            "Jl. Raya Ubud No. 18, Bali",
        ),
        "name_variants": (
            "Ubud Lotus Heritage Resort",
            "Ubud Lotus Heritage Rsrt",
            "Ubud Lotus Btq Htl",
        ),
        "stars": 4,
    },
)

# Messy GDS room profiles across the 70 suppliers (exact Pankaj examples included!)
_ROOM_TRUTH_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "room_truth": "standard|double",
        "raw_labels": (
            "STANDARD DBL ROOM",
            "STNDRD-DBL-RO-NRF",
            "STD-DBL-BB-NS",
            "STD DBL W/BKFT",
            "Classic Double Room Only",
            "STNDRD DOUBLE FREE-CXL",
            "STND-1DBL-RO",
        ),
        "occupancy": 2,
        "size_sqm": 32,
        "base_inr": 11500,
    },
    {
        "room_truth": "deluxe|king|sea_view",
        "raw_labels": (
            "DLX-KNG-SV-BB",
            "Deluxe King Sea View w/ Breakfast",
            "DLUX 1KNG SEA VW RO NRF",
            "Deluxe King Room Sea View Non-Smoking",
        ),
        "occupancy": 2,
        "size_sqm": 42,
        "base_inr": 16800,
    },
    {
        "room_truth": "superior|two twin|city_view",
        "raw_labels": (
            "SUP-2TWN-CV-HB-NS",
            "Superior 2 Twin Beds City View Half Board",
            "SUPR TWIN CTY VW BB",
            "Superior Twin Room City View",
        ),
        "occupancy": 2,
        "size_sqm": 36,
        "base_inr": 13900,
    },
    {
        "room_truth": "executive|king|landmark_view",
        "raw_labels": (
            "EXEC-KNG-BV-AI",
            "Executive King Burj View All Inclusive",
            "EXCTV 1KNG BURJ VW BB",
        ),
        "occupancy": 2,
        "size_sqm": 52,
        "base_inr": 24500,
    },
    {
        "room_truth": "run_of_house|double",
        "raw_labels": (
            "ROH-DBL-RO-NRF",
            "Run of House Double Room Only",
        ),
        "occupancy": 2,
        "size_sqm": None,
        "base_inr": 9800,
    },
)

# 12 distinct Burj Khalifa sightseeing inclusion buckets (150 total messy free-text variants across 40+ suppliers!)
_BURJ_VARIANT_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "variant_bucket": "bk_124_125_nonprime_ticket_only",
        "titles": (
            "Burj Khalifa At The Top 124 & 125 Non-Prime Ticket Only (Without Hotel Pickup)",
            "At The Top Burj Khalifa L124/125 Off-Peak Admission Only - No Transfers",
            "Burj Khalifa Observation Deck Level 124/125 Regular Hours Direct Entry Only (No Meals)",
        ),
        "desc": "Direct entry to levels 124 and 125 during non-prime hours. Meeting point only; no hotel pickup and no meals included.",
        "base_inr": 3900,
        "duration_min": 90,
    },
    {
        "variant_bucket": "bk_124_125_prime_sunset_ticket_only",
        "titles": (
            "Burj Khalifa At The Top 124/125 Prime Sunset Hours Ticket Only (No Transfers)",
            "At The Top - Burj Khalifa Level 124 & 125 Golden Hour Peak Slot Admission Only",
            "Burj Khalifa Observation Deck L124/125 Sunset Prime Slot - Meeting Point Only",
        ),
        "desc": "Prime sunset observation entry to levels 124/125. Entry only, without transfers and without meals.",
        "base_inr": 5900,
        "duration_min": 90,
    },
    {
        "variant_bucket": "bk_124_125_nonprime_shared_pickup",
        "titles": (
            "Burj Khalifa At The Top 124/125 Non-Prime w/ Shared Hotel Pickup & Drop-Off",
            "At The Top Burj Khalifa L124+125 Off-Peak + Round-Trip Hotel Transfers (No Meals)",
            "Burj Khalifa Observation Deck 124/125 Regular Hours with Hotel Pickup (Meals Not Included)",
        ),
        "desc": "Non-prime admission to levels 124 & 125 with shared round-trip hotel pickup. No meals included.",
        "base_inr": 5400,
        "duration_min": 180,
    },
    {
        "variant_bucket": "bk_124_125_nonprime_dinner_no_transfer",
        "titles": (
            "Burj Khalifa At The Top 124/125 Non-Prime + 3-Course Dinner at Burj Club (No Transfers)",
            "At The Top Burj Khalifa L124/125 Off-Peak with Buffet Dinner - Meeting Point Only",
            "Burj Khalifa 124 & 125 Regular Hours + Armani Dinner (Without Hotel Pickup)",
        ),
        "desc": "Levels 124/125 non-prime observation deck plus dinner. Self-transfer to Dubai Mall.",
        "base_inr": 8600,
        "duration_min": 180,
    },
    {
        "variant_bucket": "bk_124_125_nonprime_pickup_dinner_fountain_light_sound",
        "titles": (
            "Burj Khalifa At The Top 124/125 Non-Prime + Dubai Fountain Light & Sound Show + Hotel Pickup & Buffet Dinner",
            "At The Top Burj Khalifa L124/125 Off-Peak w/ Shared Hotel Pickup, Buffet Dinner & Light and Sound Show",
            "Burj Khalifa Observation Deck 124 & 125 Regular Hours + Fountain Show, Light & Sound Show, Dinner & Transfers",
        ),
        "desc": "Includes level 124/125 non-prime access, shared hotel pickup and drop-off, buffet dinner, Dubai Fountain show and LED light and sound show.",
        "base_inr": 11200,
        "duration_min": 240,
    },
    {
        "variant_bucket": "bk_124_125_prime_pickup_dinner_light_sound",
        "titles": (
            "Burj Khalifa At The Top 124/125 Prime Sunset + Buffet Dinner, Hotel Pickup & Light and Sound Show",
            "At The Top Burj Khalifa L124/125 Sunset Peak Hours w/ Hotel Transfers, Dinner & Dubai Fountain Light & Sound Show",
        ),
        "desc": "Prime sunset levels 124/125 with shared hotel pickup, buffet dinner, Dubai Fountain and light & sound show.",
        "base_inr": 13400,
        "duration_min": 240,
    },
    {
        "variant_bucket": "bk_124_125_nonprime_fountain_lake_ride",
        "titles": (
            "Burj Khalifa At The Top 124/125 Non-Prime + Dubai Fountain Lake Ride (Without Transfers)",
            "At The Top Burj Khalifa L124/125 Off-Peak & Traditional Abra Lake Ride - No Hotel Pickup",
        ),
        "desc": "Levels 124/125 non-prime ticket bundled with Dubai Fountain abra lake ride. No transfers, no meals.",
        "base_inr": 5600,
        "duration_min": 150,
    },
    {
        "variant_bucket": "bk_148_sky_prime_private_transfer",
        "titles": (
            "Burj Khalifa At The Top SKY Level 148 + 124/125 Prime Sunset w/ Private Hotel Transfer",
            "Burj Khalifa SKY L148+124/125 Golden Hour VIP + Private Car Transfer & Refreshments",
        ),
        "desc": "Priority SKY Level 148 & 124/125 prime sunset entry with refreshments and private hotel pickup.",
        "base_inr": 17900,
        "duration_min": 180,
    },
    {
        "variant_bucket": "bk_148_sky_nonprime_no_transfer",
        "titles": (
            "Burj Khalifa SKY Level 148 + 124/125 Non-Prime Entry (Without Hotel Pickup)",
            "At The Top SKY Burj Khalifa L148 Off-Peak VIP Access - Self-Transfer Only",
        ),
        "desc": "Level 148 SKY plus 124/125 non-prime access with refreshments. Meeting point only, no transfers.",
        "base_inr": 12400,
        "duration_min": 120,
    },
    {
        "variant_bucket": "bk_152_154_lounge_high_tea",
        "titles": (
            "The Lounge Burj Khalifa Levels 152-154 High Tea & Canapes (Without Transfers)",
            "Burj Khalifa Lounge L152/153/154 Afternoon Tea Experience - Meeting Point Only",
        ),
        "desc": "Access to The Lounge on levels 152, 153 and 154 with high tea and canapes. No transfers.",
        "base_inr": 19500,
        "duration_min": 120,
    },
    {
        "variant_bucket": "bk_124_125_nonprime_aquarium_combo",
        "titles": (
            "Burj Khalifa At The Top 124/125 Non-Prime + Dubai Aquarium & Underwater Zoo Combo (No Transfers)",
            "At The Top Burj Khalifa L124/125 Off-Peak & Dubai Aquarium Combo - Self-Transfer",
        ),
        "desc": "Combo ticket covering Burj Khalifa levels 124/125 non-prime and Dubai Aquarium & Underwater Zoo. Without transfers and without meals.",
        "base_inr": 7200,
        "duration_min": 210,
    },
    {
        "variant_bucket": "bk_124_125_nonprime_skyviews_combo_pickup",
        "titles": (
            "Burj Khalifa At The Top 124/125 Non-Prime + Sky Views Observatory Combo w/ Shared Hotel Pickup",
            "At The Top Burj Khalifa L124/125 Off-Peak & Sky Views Glass Slide Combo + Hotel Transfers",
        ),
        "desc": "Burj Khalifa levels 124/125 non-prime plus Sky Views Observatory combo with shared hotel pickup. No meals.",
        "base_inr": 9400,
        "duration_min": 240,
    },
)


def build_tbo_stress_payload(
    *,
    seed: int = 2026,
    hotel_suppliers: int = 70,
    burj_variants: int = 150,
    include_malformed: bool = True,
) -> dict[str, Any]:
    """Generate a TBO-Staging-shaped payload with 70 hotel suppliers, 150 Burj Khalifa variants & quarantine traps.

    Returns:
      - `payload`: TboStagingAdapter-ready `{"HotelResult": [...], "SightseeingResult": [...], ...}`
      - `ground_truth`: isolated truth mappings (never persisted to operational tables!)
      - `summary`: counts of suppliers, hotels, rooms, Burj variants, lookalike traps, and malformed rows
    """
    rng = random.Random(seed)
    suppliers = list(SEVENTY_SUPPLIERS[: max(1, min(len(SEVENTY_SUPPLIERS), int(hotel_suppliers)))])

    hotel_results: list[dict[str, Any]] = []
    hotel_truth_by_offer: dict[str, dict[str, str]] = {}
    room_offer_counter = 0

    # Distribute all 70 suppliers across canonical Dubai & Bali properties + lookalike traps
    for s_idx, sup_name in enumerate(suppliers):
        # Every supplier lists the primary JW Marriott Marquis + 2 rotated properties (including traps)
        assigned_props = [
            _HOTEL_BLUEPRINTS[0],
            _HOTEL_BLUEPRINTS[(s_idx % (len(_HOTEL_BLUEPRINTS) - 1)) + 1],
        ]
        for p_idx, bp in enumerate(assigned_props):
            # Realistic GPS jitter <= 90 m (stays well inside 500 m physical hotel threshold)
            jitter_lat = rng.uniform(-0.00055, 0.00055)
            jitter_lng = rng.uniform(-0.00055, 0.00055)
            h_code = f"TBO-S{s_idx + 1:02d}-P{p_idx + 1}-{bp['truth_id'][-6:]}"
            h_name = bp["name_variants"][(s_idx + p_idx) % len(bp["name_variants"])]
            h_addr = bp["address_variants"][(s_idx + p_idx) % len(bp["address_variants"])]

            # Each supplier offers 2 messy GDS room types for this hotel
            chosen_rooms = [
                _ROOM_TRUTH_PROFILES[0],  # Always include STANDARD / STNDRD / STD chaos!
                _ROOM_TRUTH_PROFILES[(s_idx % (len(_ROOM_TRUTH_PROFILES) - 1)) + 1],
            ]
            rooms_out: list[dict[str, Any]] = []
            for r_idx, rp in enumerate(chosen_rooms):
                room_offer_counter += 1
                offer_id = f"tbo70-h-{s_idx + 1:02d}-{p_idx}-{r_idx}-{room_offer_counter:04d}"
                raw_label = rp["raw_labels"][(s_idx + r_idx) % len(rp["raw_labels"])]
                price_jitter = rng.randint(-900, 1400)
                total_fare = max(3500, rp["base_inr"] + price_jitter)
                total_tax = int(round(total_fare * 0.12))
                room_entry: dict[str, Any] = {
                    "BookingCode": offer_id,
                    "Name": [raw_label],
                    "TotalFare": total_fare,
                    "TotalTax": total_tax,
                    "Currency": "INR",
                    "MaxOccupancy": rp["occupancy"],
                    "Available": True,
                }
                if rp["size_sqm"] is not None:
                    room_entry["SizeSqm"] = rp["size_sqm"]
                rooms_out.append(room_entry)
                hotel_truth_by_offer[offer_id] = {
                    "hotel_truth_id": bp["truth_id"],
                    "room_truth": rp["room_truth"],
                    "supplier": sup_name,
                }

            hotel_results.append({
                "HotelCode": h_code,
                "HotelName": h_name,
                "Address": h_addr,
                "CityName": bp["city"],
                "CountryCode": bp["country"],
                "Map": f"{bp['lat'] + jitter_lat:.6f}|{bp['lng'] + jitter_lng:.6f}",
                "HotelRating": bp["stars"],
                "SupplierName": sup_name,
                "Facilities": ["Free WiFi", "Swimming Pool", "Fitness Center", "Air Conditioning"],
                "Rooms": rooms_out,
            })

    # Inject 5% deliberate malformed records to exercise #01 strict per-record quarantine live!
    malformed_count = 0
    if include_malformed:
        bad_rows = [
            {
                "HotelCode": "TBO-BAD-NEG",
                "HotelName": "Corrupt Negative Fare Hotel",
                "CityName": "Dubai",
                "Map": "25.1900|55.2700",
                "SupplierName": "Hotelbeds",
                "Rooms": [{"BookingCode": "tbo70-bad-neg-1", "Name": ["STD DBL"], "TotalFare": -4200, "TotalTax": 0, "Currency": "INR"}],
            },
            {
                "HotelCode": "TBO-BAD-CUR",
                "HotelName": "Corrupt Currency Hotel",
                "CityName": "Dubai",
                "Map": "25.1901|55.2701",
                "SupplierName": "WebBeds",
                "Rooms": [{"BookingCode": "tbo70-bad-cur-2", "Name": ["DLX KNG"], "TotalFare": 12000, "TotalTax": 1200, "Currency": "AED$"}],
            },
            {
                "HotelCode": "TBO-BAD-GEO",
                "HotelName": "Impossible Coordinates Hotel",
                "CityName": "Dubai",
                "Map": "99.9500|55.2702",
                "SupplierName": "DOTW",
                "Rooms": [{"BookingCode": "tbo70-bad-geo-3", "Name": ["STNDRD DBL"], "TotalFare": 10500, "TotalTax": 1000, "Currency": "INR"}],
            },
            {
                "HotelCode": "",
                "HotelName": "",
                "CityName": "Dubai",
                "Map": "25.1902|55.2702",
                "SupplierName": "RezLive",
                "Rooms": [{"BookingCode": "", "Name": ["STD"], "TotalFare": 9000, "TotalTax": 900, "Currency": "INR"}],
            },
        ]
        hotel_results.extend(bad_rows)
        malformed_count = len(bad_rows)

    # 2. 150 unstructured free-text Burj Khalifa sightseeing variants across 40+ suppliers
    sightseeing_results: list[dict[str, Any]] = []
    burj_truth_by_offer: dict[str, dict[str, str]] = {}
    exp_suppliers = list(SEVENTY_SUPPLIERS[25:])  # 45 distinct sightseeing/B2B suppliers
    base_bk_lat, base_bk_lng = 25.1972, 55.2744

    for idx in range(max(1, int(burj_variants))):
        tmpl = _BURJ_VARIANT_TEMPLATES[idx % len(_BURJ_VARIANT_TEMPLATES)]
        sup = exp_suppliers[idx % len(exp_suppliers)]
        title = tmpl["titles"][(idx // len(_BURJ_VARIANT_TEMPLATES)) % len(tmpl["titles"])]
        oid = f"tbo-bk-{idx + 1:03d}"
        jitter_lat = rng.uniform(-0.0004, 0.0004)
        jitter_lng = rng.uniform(-0.0004, 0.0004)
        fare = tmpl["base_inr"] + rng.randint(-350, 750)
        tax = int(round(fare * 0.05))
        sightseeing_results.append({
            "ResultIndex": oid,
            "TourCode": f"BK-PROD-{idx + 1:03d}",
            "TourName": title,
            "TourDescription": tmpl["desc"],
            "CityName": "Dubai",
            "Latitude": round(base_bk_lat + jitter_lat, 6),
            "Longitude": round(base_bk_lng + jitter_lng, 6),
            "DurationMinutes": tmpl["duration_min"],
            "SupplierName": sup,
            "Price": {"TotalFare": fare, "TotalTax": tax, "Currency": "INR"},
            "IsRefundable": (idx % 3 != 0),
            "CancelPolicy": "Free cancellation 24 hours prior" if (idx % 3 != 0) else "Non-refundable",
            "Available": True,
        })
        burj_truth_by_offer[oid] = {
            "variant_bucket": tmpl["variant_bucket"],
            "supplier": sup,
            "canonical_attraction": "burj khalifa",
        }

    return {
        "payload": {
            "destination": "Dubai",
            "Currency": "INR",
            "RecordedAt": "2027-04-01T00:00:00+00:00",
            "HotelResult": hotel_results,
            "SightseeingResult": sightseeing_results,
        },
        "ground_truth": {
            "hotels": hotel_truth_by_offer,
            "burj_khalifa": burj_truth_by_offer,
            "distinct_hotel_truth_ids": sorted({v["hotel_truth_id"] for v in hotel_truth_by_offer.values()}),
            "distinct_burj_buckets": sorted({v["variant_bucket"] for v in burj_truth_by_offer.values()}),
        },
        "summary": {
            "hotel_suppliers": len(suppliers),
            "hotel_property_rows": len(hotel_results),
            "valid_room_offers": room_offer_counter,
            "malformed_quarantine_traps": malformed_count,
            "burj_khalifa_variants": len(sightseeing_results),
            "burj_khalifa_distinct_inclusion_buckets": len(_BURJ_VARIANT_TEMPLATES),
        },
    }
