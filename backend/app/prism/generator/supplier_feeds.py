"""Heterogeneous raw supplier feed generator for PRISM's 6 simulated suppliers.

Generates authentic supplier-native JSON payloads (AtlasBed nested, BazaarStays flat,
Meridian unstructured text + local FX, Horizon GDS codes, Kaleido experience departures,
Nomad direct stays & tours) with realistic pricing, availability, hidden fees, policy spreads,
and deliberately challenging entity-resolution cases.

Blueprint ground-truth provenance is returned strictly in a separate side-channel dict for
isolated evaluation labeling and NEVER injected into supplier payloads seen by the matcher.
"""

from __future__ import annotations

from datetime import date, timedelta
import random
from typing import Any

from app.prism.demo_languages import demo_guide_languages
from app.prism.policies import CURRENCY_SPECS

HOTEL_SUPPLIERS = ("atlas_nested", "bazaar_flat", "meridian_text", "horizon_gds", "nomad_direct")
EXP_SUPPLIERS = ("kaleido_exp", "meridian_text", "nomad_direct")


def _abbreviate_address(address: str, style: int) -> str:
    if style == 0:
        return address.replace("Jalan ", "Jl. ").replace(" No. ", " ")
    if style == 1:
        return address.replace("Road ", "Rd. ").replace("Street ", "St. ").replace(" No. ", " #")
    if style == 2:
        return address.replace("Jalan ", "Jln ").replace("Avenue ", "Ave. ")
    return address


def _mutate_hotel_name(name: str, style: int) -> tuple[str, str]:
    """Return (mutated_name, difficulty_category) without leaking blueprint identity."""
    words = name.split()
    if style == 0:
        return name, "exact_match"
    if style == 1 and len(words) >= 3:
        # Word-order permutation
        return " ".join([*words[1:], words[0]]), "word_order"
    if style == 2:
        # Common hotel abbreviations
        swapped = (
            name.replace("Boutique", "Btq")
            .replace("Hotel", "Htl")
            .replace("Resort", "Res")
            .replace("Suites", "Stes")
        )
        return swapped, "typo_or_abbrev"
    if style == 3 and len(words) >= 3:
        # Controlled 1-char typo in a long word (corroborated by street + geo)
        out = list(words)
        for i, w in enumerate(out):
            if len(w) >= 7 and w.isalpha():
                out[i] = w[:-2] + w[-1] + w[-2]
                return " ".join(out), "typo_or_abbrev"
    return name, "exact_match"


def _convert_inr_to_local(inr_amount: int, currency: str) -> int:
    """Inverse integer conversion from INR to local currency so adapter FX conversion round-trips cleanly."""
    if currency == "INR":
        return inr_amount
    spec = CURRENCY_SPECS.get(currency)
    if not spec:
        return inr_amount
    micros = spec["rate_micros"]
    return max(1, (inr_amount * 1_000_000 + micros // 2) // micros)


def _date_list(reference_date: str, days: int) -> list[date]:
    start = date.fromisoformat(reference_date)
    return [start + timedelta(days=offset) for offset in range(days)]


def _price_multiplier_for_date(dt: date, ref_start: date) -> float:
    mult = 1.0
    if dt.weekday() in (4, 5):  # Fri/Sat weekend uplift
        mult *= 1.14
    offset = (dt - ref_start).days
    if 12 <= offset <= 18:  # Mid-month simulated seasonal peak
        mult *= 1.08
    return mult


def _bed_synonym(bed: str, supplier_adapter: str) -> str:
    if supplier_adapter == "bazaar_flat":
        return bed.replace("1 king bed", "King").replace("2 twin beds", "2 singles").replace("1 queen bed", "Queen")
    if supplier_adapter == "horizon_gds":
        return bed.replace("1 king bed", "1 King").replace("2 twin beds", "2 Twin").replace("1 queen bed", "1 Queen")
    return bed


def generate_supplier_feeds(
    blueprints: dict[str, Any],
    *,
    reference_date: str = "2027-04-01",
    date_days: int = 30,
    seed: int = 42,
    plans_per_room_target: int = 2,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build heterogeneous raw supplier payloads per (destination, supplier) + isolated ground truth.

    Returns:
      feeds: list of {"destination": str, "adapter": str, "source_name": str, "payload": dict}
      ground_truth: private blueprint -> offer mappings for isolated prism_eval_match_examples
    """
    rng = random.Random(seed + 101)
    dates = _date_list(reference_date, date_days)
    ref_start = dates[0]
    expired_ts = f"{(ref_start - timedelta(days=2)).isoformat()}T12:00:00Z"
    valid_exp_ts = f"{(ref_start + timedelta(days=date_days + 5)).isoformat()}T23:59:59Z"

    # Keep track of ground-truth provenance purely for Stage 17 isolated evaluation labeling.
    gt_hotels_by_bp: dict[str, list[dict[str, Any]]] = {}
    gt_rooms_by_bp: dict[str, list[dict[str, Any]]] = {}
    gt_exps_by_bp: dict[str, list[dict[str, Any]]] = {}
    gt_variants_by_bp: dict[str, list[dict[str, Any]]] = {}
    ambiguous_pairs: list[tuple[str, str, str]] = []

    # Organize feeds per (destination_slug, adapter_name).
    feed_buckets: dict[tuple[str, str], dict[str, Any]] = {}

    def _bucket(dest_slug: str, dest_name: str, adapter: str) -> dict[str, Any]:
        key = (dest_slug, adapter)
        if key not in feed_buckets:
            if adapter == "atlas_nested":
                payload: dict[str, Any] = {"supplier_name": "AtlasBed Wholesale", "supplier_code": "SUP-ATLAS", "properties": []}
            elif adapter == "bazaar_flat":
                payload = {"supplier_name": "BazaarStays Direct", "supplier_code": "SUP-BAZAAR", "listings": []}
            elif adapter == "meridian_text":
                payload = {"supplier_name": "Meridian Rooms & Tours", "supplier_code": "SUP-MERIDIAN", "stays": [], "tours": []}
            elif adapter == "horizon_gds":
                payload = {"supplier_name": "Horizon GDS Connect", "supplier_code": "SUP-HORIZON", "gds_hotels": []}
            elif adapter == "kaleido_exp":
                payload = {"supplier_name": "Kaleido Experiences", "supplier_code": "SUP-KALEIDO", "catalog_experiences": []}
            else:
                payload = {"supplier_name": "Nomad Local Direct", "supplier_code": "SUP-NOMAD", "direct_stays": [], "direct_experiences": []}
            feed_buckets[key] = {
                "destination": dest_name,
                "destination_slug": dest_slug,
                "adapter": adapter,
                "source_name": f"{adapter}_{dest_slug}_feed",
                "payload": payload,
            }
        return feed_buckets[key]

    # ------------------------------------------------------------------ Hotels -> 5 hotel suppliers
    for h_i, bp in enumerate(blueprints["hotels"]):
        dest_slug = bp["destination_slug"]
        dest_name = bp["destination"]
        # Realistic supplier coverage distribution (~3.0 suppliers avg -> ~450 supplier hotel listings for 150 hotels):
        # 20% 1-supplier exclusive, 20% 2-supplier, 28% 3-supplier, 20% 4-supplier, 12% all-5 suppliers.
        mod = h_i % 25
        if mod < 5:
            sup_count = 1
        elif mod < 10:
            sup_count = 2
        elif mod < 17:
            sup_count = 3
        elif mod < 22:
            sup_count = 4
        else:
            sup_count = 5

        # Ensure h_idx 0 and h_idx 12 (hard-negative twins) have multiple suppliers for matching evaluation!
        if bp["is_hard_neg_twin"] or (h_i % 25 == 0):
            sup_count = max(sup_count, 3)

        chosen_sups = list(HOTEL_SUPPLIERS)
        rng.shuffle(chosen_sups)
        chosen_sups = chosen_sups[:sup_count]

        gt_hotels_by_bp[bp["bp_hotel_id"]] = []

        for s_pos, adapter in enumerate(chosen_sups):
            bkt = _bucket(dest_slug, dest_name, adapter)
            # Controlled naming / address / geo variation
            name_style = 0 if s_pos == 0 else ((h_i + s_pos) % 4)
            sup_name, diff_cat = _mutate_hotel_name(bp["name"], name_style)
            aliases = [bp["name"]] if (s_pos > 0 and name_style != 0 and rng.random() < 0.65) else []
            sup_addr = _abbreviate_address(bp["address"], s_pos % 4)

            # Controlled geo noise: usually +-30m; ~7% missing coords on Horizon GDS (ambiguous review cases!)
            missing_geo = (adapter == "horizon_gds" and h_i % 13 == 5 and s_pos > 0)
            if missing_geo:
                lat_val, lng_val = None, None
                diff_cat = "missing_or_rounded_coords"
                sup_addr = f"{bp['neighborhood']}, {dest_name}"  # incomplete street -> triggers review queue!
            else:
                lat_val = round(bp["lat"] + rng.uniform(-0.0003, 0.0003), 5)
                lng_val = round(bp["lng"] + rng.uniform(-0.0003, 0.0003), 5)

            ext_prop_code = f"{adapter[:3].upper()}-{dest_slug[:3].upper()}-{h_i:03d}"

            # Partial room coverage across suppliers (avg ~2.7 rooms/supplier listing -> ~1,200 room mappings)
            rooms_for_sup = bp["rooms"] if (s_pos == 0 or len(bp["rooms"]) <= 2) else bp["rooms"][: (2 if (h_i + s_pos) % 3 == 0 else 3)]
            rel_base = {
                "atlas_nested": 0.91,
                "bazaar_flat": 0.87,
                "meridian_text": 0.84,
                "horizon_gds": 0.89,
                "nomad_direct": 0.97,
            }[adapter]

            if adapter == "atlas_nested":
                rooms_payload = []
                for rm in rooms_for_sup:
                    plans_payload = []
                    for p_idx in range(plans_per_room_target):
                        is_flex = (p_idx == 1)
                        # Hidden-fee trap on p_idx == 0 when h_i % 4 == 1!
                        hidden_fee_trap = (p_idx == 0 and h_i % 4 == 1)
                        base_inr = int(round(bp["base_night_inr"] * rm["price_mult"] * (1.12 if is_flex else (0.88 if hidden_fee_trap else 0.96)) / 25.0) * 25)
                        tax_inr = int(round(base_inr * 0.14))
                        fee_inr = int(round(base_inr * 0.24)) if hidden_fee_trap else (150 if bp["stars"] >= 4 else 0)
                        use_usd = (h_i % 3 == 0)
                        plan_ccy = "USD" if use_usd else "INR"
                        offer_id = f"at-{dest_slug[:3]}-h{h_i:03d}-{rm['bp_room_id'][-2:]}-p{p_idx}"

                        quotes_payload = []
                        for d_idx, dt in enumerate(dates):
                            dmult = _price_multiplier_for_date(dt, ref_start)
                            b_d = int(round(base_inr * dmult))
                            t_d = int(round(tax_inr * dmult))
                            f_d = fee_inr
                            # Never make default search window (offsets 8..13) all sold out!
                            is_sold = (d_idx not in range(8, 15)) and ((h_i + d_idx + p_idx) % 19 == 0)
                            is_lim = (not is_sold) and ((h_i + d_idx) % 11 == 0)
                            is_exp = (p_idx == 0 and h_i % 23 == 5 and d_idx == 0)
                            st = "expired" if is_exp else "sold_out" if is_sold else "limited" if is_lim else "available"
                            inv = 0 if is_sold else (1 if is_lim else rng.randint(3, 8))
                            quotes_payload.append({
                                "stay_date": dt.isoformat(),
                                "base_rate": _convert_inr_to_local(b_d, plan_ccy),
                                "vat_amount": _convert_inr_to_local(int(t_d * 0.7), plan_ccy),
                                "city_tax": _convert_inr_to_local(t_d - int(t_d * 0.7), plan_ccy),
                                "resort_levy": _convert_inr_to_local(f_d, plan_ccy),
                                "rooms_left": inv,
                                "status": st,
                                "expires_at": expired_ts if is_exp else valid_exp_ts,
                            })
                        plans_payload.append({
                            "offer_id": offer_id,
                            "plan_code": f"PLN-{'FLX' if is_flex else 'SAV'}-{p_idx}",
                            "board": "Breakfast" if is_flex else "Room only",
                            "cancel_rule": "Free cancellation until 48 hours before arrival" if is_flex else "Non-refundable after booking",
                            "pay_rule": "Pay at property" if is_flex else "Prepay",
                            "currency": plan_ccy,
                            "min_stay": 3 if (h_i % 17 == 4 and p_idx == 0) else 1,
                            "max_stay": 21,
                            "quotes": quotes_payload,
                        })
                        rec_meta = {"offer_id": offer_id, "bp_hotel_id": bp["bp_hotel_id"], "bp_room_id": rm["bp_room_id"], "supplier": adapter, "diff": diff_cat, "dest": dest_slug, "is_hard_neg_twin": bp["is_hard_neg_twin"]}
                        gt_hotels_by_bp[bp["bp_hotel_id"]].append(rec_meta)
                        gt_rooms_by_bp.setdefault(rm["bp_room_id"], []).append(rec_meta)
                    rooms_payload.append({
                        "room_code": f"AT-{rm['bp_room_id'][-2:].upper()}",
                        "label": rm["name"],
                        "category": rm["category"],
                        "beds": rm["bed"],
                        "max_adults": rm["max_adults"],
                        "max_children": rm["max_children"],
                        "area_sqm": rm["size_sqm"],
                        "view": rm["view_type"],
                        "accessibility": {"wheelchair_accessible": rm["accessible"]},
                        "room_amenities": rm["amenities"],
                        "plans": plans_payload,
                    })
                bkt["payload"]["properties"].append({
                    "prop_code": ext_prop_code,
                    "title": sup_name,
                    "aliases": aliases,
                    "dest": dest_name,
                    "timezone": bp["timezone"],
                    "addr": sup_addr,
                    "neighborhood": bp["neighborhood"],
                    "geo": {"lat": lat_val, "lng": lng_val},
                    "stars": bp["stars"],
                    "quality": bp["quality"],
                    "property_type": bp["property_type"],
                    "description": bp["description"],
                    "amenities": bp["amenities"],
                    "unavailable_amenities": bp["unavailable_amenities"],
                    "media_url": bp["media_url"],
                    "reliability": rel_base,
                    "verified_at": f"{reference_date}T08:00:00Z",
                    "rooms": rooms_payload,
                })

            elif adapter == "bazaar_flat":
                for rm in rooms_for_sup:
                    for p_idx in range(plans_per_room_target):
                        is_flex = (p_idx == 1)
                        base_inr = int(round(bp["base_night_inr"] * rm["price_mult"] * (1.09 if is_flex else 0.94) / 25.0) * 25)
                        inc_tax = int(round(base_inr * 0.12))
                        all_in = base_inr + inc_tax
                        levy = 450 if (p_idx == 0 and h_i % 5 == 2) else 0
                        offer_id = f"bz-{dest_slug[:3]}-h{h_i:03d}-{rm['bp_room_id'][-2:]}-p{p_idx}"
                        cal = []
                        for d_idx, dt in enumerate(dates):
                            dmult = _price_multiplier_for_date(dt, ref_start)
                            is_sold = (d_idx not in range(8, 15)) and ((h_i + d_idx + p_idx) % 21 == 0)
                            inv = 0 if is_sold else rng.randint(2, 7)
                            cal.append({
                                "date": dt.isoformat(),
                                "rate": int(round(all_in * dmult)),
                                "included_tax": int(round(inc_tax * dmult)),
                                "levy": levy,
                                "qty": inv,
                                "status": "sold_out" if is_sold else ("limited" if inv <= 2 else "available"),
                                "expires_at": valid_exp_ts,
                            })
                        bkt["payload"]["listings"].append({
                            "listing_id": offer_id,
                            "hotel_code": ext_prop_code,
                            "hotel_title": sup_name,
                            "aka": aliases,
                            "dest_city": dest_name,
                            "timezone": bp["timezone"],
                            "street_addr": sup_addr,
                            "neighborhood": bp["neighborhood"],
                            "latitude": lat_val,
                            "longitude": lng_val,
                            "score_5": bp["quality"],
                            "stars": bp["stars"],
                            "property_type": bp["property_type"],
                            "description": bp["description"],
                            "perks": bp["amenities"],
                            "room_code": f"BZ-{rm['bp_room_id'][-2:].upper()}",
                            "room_label": rm["name"],
                            "room_tier": rm["category"],
                            "bed_spec": _bed_synonym(rm["bed"], adapter),
                            "pax_cap": rm["occupancy"],
                            "max_adults": rm["max_adults"],
                            "max_children": rm["max_children"],
                            "sqm": rm["size_sqm"],
                            "view_type": rm["view_type"],
                            "room_perks": rm["amenities"],
                            "meal_tag": "Breakfast" if is_flex else "Room only",
                            "cancel_text": "Free cancellation until 72h prior; 50% penalty within 72h" if is_flex else "No refund after purchase",
                            "pay_mode": "25% deposit now, balance 7 days prior" if is_flex else "Prepay",
                            "min_nights": 1,
                            "reliability": rel_base,
                            "verified_at": f"{reference_date}T08:15:00Z",
                            "avail_calendar": cal,
                        })
                        rec_meta = {"offer_id": offer_id, "bp_hotel_id": bp["bp_hotel_id"], "bp_room_id": rm["bp_room_id"], "supplier": adapter, "diff": diff_cat, "dest": dest_slug, "is_hard_neg_twin": bp["is_hard_neg_twin"]}
                        gt_hotels_by_bp[bp["bp_hotel_id"]].append(rec_meta)
                        gt_rooms_by_bp.setdefault(rm["bp_room_id"], []).append(rec_meta)

            elif adapter == "meridian_text":
                for rm in rooms_for_sup:
                    for p_idx in range(plans_per_room_target):
                        is_flex = (p_idx == 1)
                        base_inr = int(round(bp["base_night_inr"] * rm["price_mult"] * (1.14 if is_flex else 0.99) / 25.0) * 25)
                        tax_inr = int(round(base_inr * 0.15))
                        fee_inr = 250 if p_idx == 0 else 0
                        loc_ccy = bp["local_currency"]
                        offer_id = f"mr-{dest_slug[:3]}-h{h_i:03d}-{rm['bp_room_id'][-2:]}-p{p_idx}"
                        n_rates = []
                        for d_idx, dt in enumerate(dates):
                            dmult = _price_multiplier_for_date(dt, ref_start)
                            is_sold = (d_idx not in range(8, 15)) and ((h_i + d_idx) % 23 == 0)
                            inv = 0 if is_sold else rng.randint(2, 6)
                            n_rates.append({
                                "date": dt.isoformat(),
                                "net_rate": _convert_inr_to_local(int(round(base_inr * dmult)), loc_ccy),
                                "tax_local": _convert_inr_to_local(int(round(tax_inr * dmult)), loc_ccy),
                                "fee_local": _convert_inr_to_local(fee_inr, loc_ccy),
                                "allotment": inv,
                                "state": "sold_out" if is_sold else "available",
                                "expires_at": valid_exp_ts,
                            })
                        bkt["payload"]["stays"].append({
                            "ref_id": offer_id,
                            "vendor_hotel_id": ext_prop_code,
                            "hotel_display": sup_name,
                            "alt_titles": aliases,
                            "destination": dest_name,
                            "timezone": bp["timezone"],
                            "mailing_address": sup_addr,
                            "district": bp["neighborhood"],
                            "geo_lat": lat_val,
                            "geo_lng": lng_val,
                            "guest_score": bp["quality"],
                            "star_rating": bp["stars"],
                            "property_type": bp["property_type"],
                            "blurb": bp["description"],
                            "facilities_csv": ", ".join(bp["amenities"]),
                            "room_ref": f"MR-{rm['bp_room_id'][-2:].upper()}",
                            "room_title": rm["name"],
                            "room_class": rm["category"],
                            "bedding_text": rm["bed"],
                            "max_guests": rm["occupancy"],
                            "max_adults": rm["max_adults"],
                            "max_children": rm["max_children"],
                            "floor_area_sqm": rm["size_sqm"],
                            "room_features": rm["amenities"],
                            "local_currency": loc_ccy,
                            "dining_plan": "Half board" if (is_flex and bp["stars"] >= 4) else ("Breakfast" if is_flex else "Room only"),
                            "policy_notes": "Free cancellation until 72h prior; 50% penalty within 72h; 100% within 24h" if is_flex else "Non-refundable promotional tariff",
                            "settlement_terms": "Pay at hotel on check-in" if is_flex else "Prepay in full",
                            "reliability": rel_base,
                            "captured_at": f"{reference_date}T08:30:00Z",
                            "nightly_rates": n_rates,
                        })
                        rec_meta = {"offer_id": offer_id, "bp_hotel_id": bp["bp_hotel_id"], "bp_room_id": rm["bp_room_id"], "supplier": adapter, "diff": diff_cat, "dest": dest_slug, "is_hard_neg_twin": bp["is_hard_neg_twin"]}
                        gt_hotels_by_bp[bp["bp_hotel_id"]].append(rec_meta)
                        gt_rooms_by_bp.setdefault(rm["bp_room_id"], []).append(rec_meta)

            elif adapter == "horizon_gds":
                for rm in rooms_for_sup:
                    for p_idx in range(plans_per_room_target):
                        is_flex = (p_idx == 1)
                        base_inr = int(round(bp["base_night_inr"] * rm["price_mult"] * (1.10 if is_flex else 0.90) / 25.0) * 25)
                        tax_inr = int(round(base_inr * 0.14))
                        surcharge_amt = 650 if (p_idx == 0 and h_i % 3 == 1) else 100
                        offer_id = f"hz-{dest_slug[:3]}-h{h_i:03d}-{rm['bp_room_id'][-2:]}-p{p_idx}"
                        blocks = []
                        for d_idx, dt in enumerate(dates):
                            dmult = _price_multiplier_for_date(dt, ref_start)
                            is_sold = (d_idx not in range(8, 15)) and ((h_i + d_idx + p_idx) % 17 == 0)
                            inv = 0 if is_sold else rng.randint(1, 5)
                            blocks.append({
                                "dt": dt.isoformat(),
                                "base": int(round(base_inr * dmult)),
                                "tax": int(round(tax_inr * dmult)),
                                "surcharges": surcharge_amt,
                                "avail": inv,
                                "status": "sold_out" if is_sold else ("limited" if inv == 1 else "available"),
                                "expires_at": valid_exp_ts,
                            })
                        bkt["payload"]["gds_hotels"].append({
                            "gds_offer_key": offer_id,
                            "gds_prop_id": ext_prop_code,
                            "prop_name": sup_name,
                            "aliases": aliases,
                            "city_name": dest_name,
                            "timezone": bp["timezone"],
                            "addr_line": sup_addr,
                            "zone": bp["neighborhood"],
                            "lat": lat_val,
                            "lng": lng_val,
                            "rating_5": bp["quality"],
                            "stars": bp["stars"],
                            "property_type": bp["property_type"],
                            "description": bp["description"],
                            "amenity_codes": bp["amenities"],
                            "room_code": f"HZ-{rm['bp_room_id'][-2:].upper()}",
                            "room_desc": rm["name"],
                            "room_cat": rm["category"],
                            "occ_max": rm["occupancy"],
                            "max_adults": rm["max_adults"],
                            "max_children": rm["max_children"],
                            "bed_code_desc": _bed_synonym(rm["bed"], adapter),
                            "size_sqm": rm["size_sqm"],
                            "room_amenities": rm["amenities"],
                            "board_code": "BB" if is_flex else "RO",
                            "cancel_code": "FLEX48" if is_flex else "NRF",
                            "pay_code_text": "Prepay",
                            "mandatory_surcharges": [
                                {"code": "RST", "label": "Mandatory facility surcharge", "amount": surcharge_amt, "timing": "payable_at_property", "component_type": "mandatory_resort_fee"}
                            ],
                            "reliability": rel_base,
                            "timestamp": f"{reference_date}T08:45:00Z",
                            "inventory_blocks": blocks,
                        })
                        rec_meta = {"offer_id": offer_id, "bp_hotel_id": bp["bp_hotel_id"], "bp_room_id": rm["bp_room_id"], "supplier": adapter, "diff": diff_cat, "dest": dest_slug, "is_hard_neg_twin": bp["is_hard_neg_twin"]}
                        gt_hotels_by_bp[bp["bp_hotel_id"]].append(rec_meta)
                        gt_rooms_by_bp.setdefault(rm["bp_room_id"], []).append(rec_meta)

            else:  # nomad_direct
                for rm in rooms_for_sup:
                    for p_idx in range(plans_per_room_target):
                        is_flex = (p_idx == 1)
                        base_inr = int(round(bp["base_night_inr"] * rm["price_mult"] * (1.06 if is_flex else 0.97) / 25.0) * 25)
                        tax_inr = int(round(base_inr * 0.12))
                        offer_id = f"nm-{dest_slug[:3]}-h{h_i:03d}-{rm['bp_room_id'][-2:]}-p{p_idx}"
                        dt_rows = []
                        for d_idx, dt in enumerate(dates):
                            dmult = _price_multiplier_for_date(dt, ref_start)
                            is_sold = (d_idx not in range(8, 15)) and ((h_i + d_idx) % 29 == 0)
                            inv = 0 if is_sold else rng.randint(3, 9)
                            dt_rows.append({
                                "date": dt.isoformat(),
                                "base_inr": int(round(base_inr * dmult)),
                                "tax_inr": int(round(tax_inr * dmult)),
                                "fee_inr": 0,
                                "rooms_left": inv,
                                "status": "sold_out" if is_sold else "available",
                                "expires_at": valid_exp_ts,
                            })
                        bkt["payload"]["direct_stays"].append({
                            "id": offer_id,
                            "direct_property_id": ext_prop_code,
                            "destination": dest_name,
                            "timezone": bp["timezone"],
                            "name": sup_name,
                            "aliases": aliases,
                            "address": bp["address"],
                            "neighborhood": bp["neighborhood"],
                            "lat": lat_val,
                            "lng": lng_val,
                            "quality": bp["quality"],
                            "stars": bp["stars"],
                            "property_type": bp["property_type"],
                            "description": bp["description"],
                            "amenities": bp["amenities"],
                            "unavailable_amenities": bp["unavailable_amenities"],
                            "media_url": bp["media_url"],
                            "room": {
                                "external_room_id": f"NM-{rm['bp_room_id'][-2:].upper()}",
                                "name": rm["name"],
                                "category": rm["category"],
                                "occupancy": rm["occupancy"],
                                "max_adults": rm["max_adults"],
                                "max_children": rm["max_children"],
                                "bed": rm["bed"],
                                "size_sqm": rm["size_sqm"],
                                "view_type": rm["view_type"],
                                "amenities": rm["amenities"],
                            },
                            "meal": "Breakfast" if is_flex else "Room only",
                            "cancellation": "Free cancellation until 48 hours before arrival" if is_flex else "Free cancellation until 24 hours before arrival",
                            "payment": "Pay at property",
                            "reliability": rel_base,
                            "verified_at": f"{reference_date}T09:00:00Z",
                            "dates": dt_rows,
                        })
                        rec_meta = {"offer_id": offer_id, "bp_hotel_id": bp["bp_hotel_id"], "bp_room_id": rm["bp_room_id"], "supplier": adapter, "diff": diff_cat, "dest": dest_slug, "is_hard_neg_twin": bp["is_hard_neg_twin"]}
                        gt_hotels_by_bp[bp["bp_hotel_id"]].append(rec_meta)
                        gt_rooms_by_bp.setdefault(rm["bp_room_id"], []).append(rec_meta)

    # ------------------------------------------------------------------ Experiences -> 3 experience suppliers
    for e_i, ebp in enumerate(blueprints["experiences"]):
        dest_slug = ebp["destination_slug"]
        dest_name = ebp["destination"]
        gt_exps_by_bp[ebp["bp_exp_id"]] = []

        # Each experience has 2 variants; distribute across Kaleido, Meridian, Nomad (~4.16 offers/exp -> ~750 for 180)
        for v_idx, var in enumerate(ebp["variants"]):
            gt_variants_by_bp[var["bp_variant_id"]] = []
            # Variant 0 sold by Kaleido + Meridian (2 suppliers); Variant 1 sold by Kaleido + Nomad (plus Meridian on every 5th)
            sup_list = ["kaleido_exp", "meridian_text"] if v_idx == 0 else (
                ["kaleido_exp", "nomad_direct", "meridian_text"] if e_i % 5 == 0 else ["kaleido_exp", "nomad_direct"]
            )
            for s_pos, adapter in enumerate(sup_list):
                bkt = _bucket(dest_slug, dest_name, adapter)
                # Slight price spread + occasional hidden booking fee
                sup_mult = {"kaleido_exp": 1.0, "meridian_text": 0.95, "nomad_direct": 1.06}[adapter]
                base_inr = int(round(ebp["base_price_inr"] * var["price_mult"] * sup_mult / 25.0) * 25)
                if var["pricing_unit"] == "per_group":
                    base_inr = int(round(base_inr * 1.7 / 50.0) * 50)
                tax_inr = int(round(base_inr * 0.10))
                fee_inr = 180 if (adapter == "meridian_text" and v_idx == 0 and e_i % 3 == 0) else 0
                offer_id = f"{adapter[:2]}-{dest_slug[:3]}-e{e_i:03d}-v{v_idx}"
                languages = demo_guide_languages(bkt["payload"]["supplier_name"], ebp["attraction"]) if var["guide"] else []
                lat_val = round(ebp["lat"] + rng.uniform(-0.00025, 0.00025), 5)
                lng_val = round(ebp["lng"] + rng.uniform(-0.00025, 0.00025), 5)
                is_museum_mon_closed = (ebp["category"] == "museum_visit" and e_i % 2 == 0)

                if adapter == "kaleido_exp":
                    deps = []
                    for d_idx, dt in enumerate(dates):
                        dmult = 1.08 if dt.weekday() in (5, 6) else 1.0
                        closed = is_museum_mon_closed and dt.weekday() == 0 and (d_idx not in range(9, 13))
                        sold = (not closed) and (d_idx not in range(8, 15)) and ((e_i + d_idx) % 23 == 0)
                        spots = 0 if (closed or sold) else rng.randint(4, 18)
                        deps.append({
                            "dep_id": f"dep-{offer_id}-{dt.isoformat()}",
                            "date": dt.isoformat(),
                            "start": var["start_minute"],
                            "end": var["end_minute"],
                            "cap": 20,
                            "left": spots,
                            "status": "closed" if closed else "sold_out" if sold else ("limited" if spots <= 4 else "available"),
                            "base": int(round(base_inr * dmult)),
                            "child_price": int(round(base_inr * dmult * 0.65)),
                            "tax": int(round(tax_inr * dmult)),
                            "fee": fee_inr,
                            "cutoff_min": 180 if v_idx == 1 else 60,
                            "expires_at": valid_exp_ts,
                        })
                    bkt["payload"]["catalog_experiences"].append({
                        "offer_id": offer_id,
                        "product_ref": f"KL-{dest_slug[:3].upper()}-{e_i:03d}-V{v_idx}",
                        "destination_name": dest_name,
                        "timezone": ebp["timezone"],
                        "attraction_name": ebp["attraction"],
                        "covered_sites": [ebp["attraction"]],
                        "variant_title": var["variant_name"],
                        "description": ebp["description"],
                        "category": ebp["category"],
                        "access_tier": var["access"],
                        "guide_mode": var["guide_type"],
                        "languages": languages,
                        "activity_type": var["activity_type"],
                        "duration_mins": var["duration_minutes"],
                        "window": {"open": var["start_minute"], "close": var["end_minute"]},
                        "lat": lat_val,
                        "lng": lng_val,
                        "inclusions_list": var["inclusions"],
                        "exclusions_list": var["exclusions"],
                        "optional_addons": [{"type": "photography", "label": "Digital photo pack", "price_inr": 450}] if v_idx == 1 else [],
                        "equipment": var["equipment"],
                        "interests": ebp["interests"],
                        "quality": var["quality"],
                        "pricing_model": var["pricing_unit"],
                        "cancellation_terms": "Free cancellation until 24 hours before the activity" if v_idx == 1 else "Non-refundable once issued",
                        "payment_terms": "Prepay",
                        "reliability": 0.94,
                        "verified_at": f"{reference_date}T09:10:00Z",
                        "day_hint": ebp["day_hint"],
                        "physical_intensity": ebp["physical_intensity"],
                        "indoor_outdoor_type": ebp["indoor_outdoor_type"],
                        "weather_sensitivity": ebp["weather_sensitivity"],
                        "activity_requirements": ebp["activity_requirements"],
                        "departures": deps,
                    })

                elif adapter == "meridian_text":
                    loc_ccy = ebp["local_currency"]
                    sched_dates = []
                    for d_idx, dt in enumerate(dates):
                        dmult = 1.06 if dt.weekday() in (5, 6) else 1.0
                        sold = (d_idx not in range(8, 15)) and ((e_i + d_idx + 3) % 25 == 0)
                        spots = 0 if sold else rng.randint(4, 14)
                        sched_dates.append({
                            "date": dt.isoformat(),
                            "adult_net": _convert_inr_to_local(int(round(base_inr * dmult)), loc_ccy),
                            "child_net": _convert_inr_to_local(int(round(base_inr * dmult * 0.7)), loc_ccy),
                            "tax_local": _convert_inr_to_local(int(round(tax_inr * dmult)), loc_ccy),
                            "fee_local": _convert_inr_to_local(fee_inr, loc_ccy),
                            "spots_left": spots,
                            "state": "sold_out" if sold else "available",
                            "start_min": var["start_minute"],
                            "end_min": var["end_minute"],
                            "capacity": 16,
                            "expires_at": valid_exp_ts,
                        })
                    bkt["payload"]["tours"].append({
                        "tour_offer_id": offer_id,
                        "tour_code": f"MRX-{dest_slug[:3].upper()}-{e_i:03d}-V{v_idx}",
                        "destination": dest_name,
                        "timezone": ebp["timezone"],
                        "landmark": ebp["attraction"],
                        "covered_landmarks": [ebp["attraction"]],
                        "tour_name": var["variant_name"] + (" (Meridian)" if s_pos > 0 else ""),
                        "variant_name": var["variant_name"],
                        "summary": ebp["description"],
                        "category": ebp["category"],
                        "geo_lat": lat_val,
                        "geo_lng": lng_val,
                        "duration_min": var["duration_minutes"],
                        "start_minute": var["start_minute"],
                        "end_minute": var["end_minute"],
                        "has_pickup": var["transfers"],
                        "included_meal": var["meal"],
                        "has_guide": var["guide"],
                        "language_options": languages,
                        "guide_type": var["guide_type"],
                        "activity_type": var["activity_type"],
                        "ticket_tier": var["access"],
                        "gear_provided": var["equipment"],
                        "tags": ebp["interests"],
                        "guest_score": var["quality"],
                        "local_currency": loc_ccy,
                        "pricing_unit": var["pricing_unit"],
                        "policy_notes": "Free cancellation until 48h prior; 50% fee within 48h",
                        "settlement_terms": "Prepay",
                        "reliability": 0.86,
                        "captured_at": f"{reference_date}T09:15:00Z",
                        "day_hint": ebp["day_hint"],
                        "physical_intensity": ebp["physical_intensity"],
                        "indoor_outdoor_type": ebp["indoor_outdoor_type"],
                        "weather_sensitivity": ebp["weather_sensitivity"],
                        "schedule_dates": sched_dates,
                    })

                else:  # nomad_direct
                    dt_rows = []
                    for d_idx, dt in enumerate(dates):
                        dmult = 1.05 if dt.weekday() in (5, 6) else 1.0
                        spots = rng.randint(4, 12)
                        dt_rows.append({
                            "date": dt.isoformat(),
                            "base_inr": int(round(base_inr * dmult)),
                            "child_inr": int(round(base_inr * dmult * 0.6)),
                            "tax_inr": int(round(tax_inr * dmult)),
                            "fee_inr": 0,
                            "spots_left": spots,
                            "status": "available",
                            "start_minute": var["start_minute"],
                            "end_minute": var["end_minute"],
                            "capacity": 12,
                            "expires_at": valid_exp_ts,
                        })
                    bkt["payload"]["direct_experiences"].append({
                        "id": offer_id,
                        "direct_product_id": f"NMX-{dest_slug[:3].upper()}-{e_i:03d}-V{v_idx}",
                        "destination": dest_name,
                        "timezone": ebp["timezone"],
                        "name": var["variant_name"],
                        "variant_name": var["variant_name"],
                        "description": ebp["description"],
                        "attraction": ebp["attraction"],
                        "included_attractions": [ebp["attraction"]],
                        "category": ebp["category"],
                        "lat": lat_val,
                        "lng": lng_val,
                        "duration_minutes": var["duration_minutes"],
                        "start_minute": var["start_minute"],
                        "end_minute": var["end_minute"],
                        "transfers": var["transfers"],
                        "meal": var["meal"],
                        "guide": var["guide"],
                        "guide_languages": languages,
                        "guide_type": var["guide_type"],
                        "activity_type": var["activity_type"],
                        "access": var["access"],
                        "equipment": var["equipment"],
                        "interests": ebp["interests"],
                        "quality": var["quality"],
                        "pricing_unit": var["pricing_unit"],
                        "cancellation": "Free cancellation until 24 hours before the activity",
                        "payment": "Pay at property",
                        "reliability": 0.97,
                        "verified_at": f"{reference_date}T09:20:00Z",
                        "day_hint": ebp["day_hint"],
                        "physical_intensity": ebp["physical_intensity"],
                        "indoor_outdoor_type": ebp["indoor_outdoor_type"],
                        "weather_sensitivity": ebp["weather_sensitivity"],
                        "activity_requirements": ebp["activity_requirements"],
                        "dates": dt_rows,
                    })

                emeta = {"offer_id": offer_id, "bp_exp_id": ebp["bp_exp_id"], "bp_variant_id": var["bp_variant_id"], "v_idx": v_idx, "supplier": adapter, "dest": dest_slug}
                gt_exps_by_bp[ebp["bp_exp_id"]].append(emeta)
                gt_variants_by_bp[var["bp_variant_id"]].append(emeta)

    feeds = [feed_buckets[k] for k in sorted(feed_buckets)]
    ground_truth = {
        "hotels_by_bp": gt_hotels_by_bp,
        "rooms_by_bp": gt_rooms_by_bp,
        "exps_by_bp": gt_exps_by_bp,
        "variants_by_bp": gt_variants_by_bp,
        "ambiguous_pairs": ambiguous_pairs,
    }
    return feeds, ground_truth
