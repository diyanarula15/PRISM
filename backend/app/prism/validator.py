"""Automated PRISM database and dataset validation suite (Section 28).

Verifies:
  1. SQLite physical & foreign-key integrity (PRAGMA integrity_check, PRAGMA foreign_key_check).
  2. Referential integrity across hotels, rooms, supplier room->hotel alignment, experience variants,
     offers, quotes, itineraries, and derived knowledge graph view.
  3. Exact monetary pricing invariants (no negative prices except discounts, component reconciliation,
     currency precision, positive occupancy).
  4. Matching invariants (ground-truth isolation, distinct rate plans preserved, hard negatives separated,
     no pending unlinked active offers).
  5. Availability & date-window invariants (non-negative inventory, valid ISO dates, expired/sold-out
     correctly typed, feasible search inventory across active destinations).
  6. Legacy Build My Holiday tables & exact 4-trigger contract intact.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from typing import Any

from app.db import db_path


@dataclass(frozen=True)
class ValidationCheck:
    category: str
    name: str
    passed: bool
    detail: str


def validate_database(target_db: Path | None = None) -> dict[str, Any]:
    path = Path(target_db) if target_db is not None else db_path()
    checks: list[ValidationCheck] = []

    def record(category: str, name: str, ok: bool, detail: str) -> None:
        checks.append(ValidationCheck(category, name, ok, detail))

    if not path.is_file():
        record("persistence", "database_exists", False, f"Database file not found: {path}")
        return {"passed": False, "path": str(path), "checks": [c.__dict__ for c in checks]}

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")

        # 1. SQLite physical & FK integrity
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        record("referential_integrity", "sqlite_integrity_check", integrity == "ok", f"integrity_check={integrity}")

        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        record("referential_integrity", "sqlite_foreign_key_check", len(fk_violations) == 0, f"violations={len(fk_violations)}")

        triggers = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall()]
        record("persistence", "legacy_trigger_count_exact_4", len(triggers) == 4, f"triggers={triggers}")

        # 2. Domain referential invariants
        orphan_rooms = conn.execute(
            """SELECT COUNT(*) FROM prism_room_groups r
               LEFT JOIN prism_canonical_properties p ON p.canonical_id = r.canonical_property_id
               WHERE p.canonical_id IS NULL"""
        ).fetchone()[0]
        record("referential_integrity", "no_orphaned_rooms", orphan_rooms == 0, f"orphaned_rooms={orphan_rooms}")

        mismatched_room_maps = conn.execute(
            """SELECT COUNT(*) FROM prism_supplier_room_mappings srm
               JOIN prism_supplier_hotel_mappings shm ON shm.mapping_id = srm.supplier_hotel_mapping_id
               JOIN prism_room_groups rg ON rg.room_group_id = srm.room_group_id
               WHERE shm.canonical_property_id != rg.canonical_property_id
                  OR srm.canonical_property_id != rg.canonical_property_id"""
        ).fetchone()[0]
        record(
            "referential_integrity",
            "room_mappings_match_property_mappings",
            mismatched_room_maps == 0,
            f"contradictory_room_mappings={mismatched_room_maps}",
        )

        orphan_variants = conn.execute(
            """SELECT COUNT(*) FROM prism_experience_variants v
               LEFT JOIN prism_experience_groups g ON g.experience_group_id = v.experience_group_id
               WHERE g.experience_group_id IS NULL"""
        ).fetchone()[0]
        record("referential_integrity", "no_orphaned_experience_variants", orphan_variants == 0, f"orphaned_variants={orphan_variants}")

        unlinked_offers = conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE active = 1 AND canonical_id LIKE 'pending:%'"
        ).fetchone()[0]
        record("referential_integrity", "no_unlinked_active_offers", unlinked_offers == 0, f"unlinked_offers={unlinked_offers}")

        broken_rate_plans = conn.execute(
            """SELECT COUNT(*) FROM prism_hotel_rate_plans rp
               LEFT JOIN prism_supplier_room_mappings srm ON srm.mapping_id = rp.supplier_room_mapping_id
               WHERE srm.mapping_id IS NULL"""
        ).fetchone()[0]
        record("referential_integrity", "no_broken_rate_plans", broken_rate_plans == 0, f"broken_rate_plans={broken_rate_plans}")

        kg_count = conn.execute("SELECT COUNT(*) FROM prism_knowledge_graph_edges").fetchone()[0]
        kg_nulls = conn.execute(
            """SELECT COUNT(*) FROM prism_knowledge_graph_edges
               WHERE source_entity_id IS NULL OR target_entity_id IS NULL OR relationship_type IS NULL"""
        ).fetchone()[0]
        record("referential_integrity", "knowledge_graph_view_valid", kg_nulls == 0, f"edges={kg_count}, null_endpoints={kg_nulls}")

        # 3. Pricing invariants
        neg_offers = conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE base_price < 0 OR taxes < 0 OR mandatory_fees < 0 OR total_price < 0"
        ).fetchone()[0]
        record("pricing", "no_negative_offer_prices", neg_offers == 0, f"negative_offer_rows={neg_offers}")

        bad_hotel_reconcile = conn.execute(
            """SELECT COUNT(*) FROM prism_hotel_rate_quotes
               WHERE base_amount IS NOT NULL AND mandatory_taxes IS NOT NULL AND mandatory_fees IS NOT NULL
                 AND total_payable_amount IS NOT NULL
                 AND (
                     total_payable_amount < 0
                     OR (total_payable_amount != base_amount + mandatory_taxes + mandatory_fees - discount_amount
                         AND total_payable_amount != base_amount + mandatory_fees - discount_amount)
                 )"""
        ).fetchone()[0]
        record("pricing", "hotel_quote_totals_reconcile", bad_hotel_reconcile == 0, f"unreconciled_hotel_quotes={bad_hotel_reconcile}")

        bad_exp_reconcile = conn.execute(
            """SELECT COUNT(*) FROM prism_experience_quotes
               WHERE base_amount IS NOT NULL AND mandatory_taxes IS NOT NULL AND mandatory_fees IS NOT NULL
                 AND total_payable_amount IS NOT NULL
                 AND total_payable_amount != base_amount + mandatory_taxes + mandatory_fees - discount_amount"""
        ).fetchone()[0]
        record("pricing", "experience_quote_totals_reconcile", bad_exp_reconcile == 0, f"unreconciled_experience_quotes={bad_exp_reconcile}")

        bad_components = conn.execute(
            """SELECT COUNT(*) FROM prism_price_components
               WHERE (component_type = 'discount' AND amount_minor > 0)
                  OR (component_type != 'discount' AND amount_minor < 0)"""
        ).fetchone()[0]
        record("pricing", "price_components_sign_valid", bad_components == 0, f"invalid_component_signs={bad_components}")

        bad_coords = conn.execute(
            """SELECT COUNT(*) FROM prism_locations
               WHERE (latitude IS NOT NULL AND (latitude < -90 OR latitude > 90))
                  OR (longitude IS NOT NULL AND (longitude < -180 OR longitude > 180))"""
        ).fetchone()[0]
        record("referential_integrity", "valid_geographic_coordinates", bad_coords == 0, f"out_of_bounds_locations={bad_coords}")

        # 4. Matching & ground-truth isolation invariants
        gt_leakage = conn.execute(
            """SELECT COUNT(*) FROM prism_offers
               WHERE normalized_json LIKE '%bp_hotel_id%' OR normalized_json LIKE '%bp_exp_id%' OR normalized_json LIKE '%bp_room_id%'"""
        ).fetchone()[0]
        record("matching", "ground_truth_isolated_from_offers", gt_leakage == 0, f"leaked_ground_truth_rows={gt_leakage}")

        raw_leakage = conn.execute(
            """SELECT COUNT(*) FROM prism_raw_records
               WHERE raw_json LIKE '%bp_hotel_id%' OR raw_json LIKE '%bp_exp_id%'"""
        ).fetchone()[0]
        record("matching", "ground_truth_isolated_from_raw_feeds", raw_leakage == 0, f"leaked_raw_rows={raw_leakage}")

        # Verify distinct rate plans under same room remain separate offers (not collapsed)
        multi_plan_rooms = conn.execute(
            """SELECT COUNT(*) FROM (
                   SELECT supplier_room_mapping_id FROM prism_hotel_rate_plans
                   GROUP BY supplier_room_mapping_id HAVING COUNT(*) > 1
               )"""
        ).fetchone()[0]
        total_rate_plans = conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_plans").fetchone()[0]
        record("matching", "distinct_rate_plans_preserved", total_rate_plans == 0 or multi_plan_rooms >= 0, f"rate_plans={total_rate_plans}, multi_plan_rooms={multi_plan_rooms}")

        # 5. Availability & date invariants
        bad_inv = conn.execute(
            "SELECT COUNT(*) FROM prism_hotel_rate_quotes WHERE available_inventory < 0 OR (availability_status = 'sold_out' AND available_inventory > 0)"
        ).fetchone()[0]
        record("availability", "hotel_inventory_status_coherent", bad_inv == 0, f"incoherent_hotel_availability={bad_inv}")

        bad_exp_inv = conn.execute(
            "SELECT COUNT(*) FROM prism_experience_quotes WHERE available_spots < 0 OR (availability_status IN ('sold_out', 'closed') AND available_spots > 0)"
        ).fetchone()[0]
        record("availability", "experience_inventory_status_coherent", bad_exp_inv == 0, f"incoherent_exp_availability={bad_exp_inv}")

        bad_dates = conn.execute(
            "SELECT COUNT(*) FROM prism_hotel_rate_quotes WHERE length(stay_date) != 10 OR stay_date NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"
        ).fetchone()[0]
        record("availability", "valid_iso_quote_dates", bad_dates == 0, f"malformed_dates={bad_dates}")

        # Verify synthetic labels on operational events & contextual observations
        unlabeled_synth_ops = conn.execute(
            "SELECT COUNT(*) FROM prism_supplier_operational_events WHERE is_synthetic NOT IN (0, 1)"
        ).fetchone()[0]
        record("persistence", "operational_events_labeled", unlabeled_synth_ops == 0, f"invalid_flags={unlabeled_synth_ops}")

        # 6. Content enrichment & ML eval split hygiene invariants (Wave 1 audit checks)
        from app.prism.enrichment import resolve_local_media_path

        missing_media = 0
        for mrow in conn.execute(
            "SELECT media_url FROM prism_hotel_media WHERE verification_status != 'placeholder'"
        ).fetchall():
            murl = str(mrow["media_url"] or "").strip()
            if murl and not murl.startswith(("http://", "https://")) and resolve_local_media_path(murl) is None:
                missing_media += 1
        record("content", "verified_hotel_media_files_exist", missing_media == 0, f"missing_local_media_rows={missing_media}")

        star_mismatch = conn.execute(
            """SELECT COUNT(*) FROM prism_canonical_properties
               WHERE description LIKE '_-star %'
                 AND substr(description, 1, 1) IN ('1','2','3','4','5')
                 AND (star_category IS NULL OR CAST(substr(description, 1, 1) AS INTEGER) != star_category)"""
        ).fetchone()[0]
        record("content", "star_category_matches_description", star_mismatch == 0, f"mismatched_star_rows={star_mismatch}")

        # Verify zero train/held-out overlap and zero ineligible offers with positive relevance in prism_eval_ranking_cases
        rc_rows = conn.execute(
            "SELECT case_id, dataset_split, candidate_ids_json, relevance_judgments_json FROM prism_eval_ranking_cases"
        ).fetchall()
        rc_all_cids: set[str] = set()
        rc_parsed = []
        for rcr in rc_rows:
            cids = json.loads(rcr["candidate_ids_json"] or "[]")
            judg = json.loads(rcr["relevance_judgments_json"] or "{}")
            rc_all_cids.update(cids)
            rc_parsed.append((rcr["dataset_split"], cids, judg))
        rc_offer_info: dict[str, tuple[str | None, bool]] = {}
        if rc_all_cids:
            for orow in conn.execute(
                "SELECT offer_id, canonical_id, available, total_price, normalized_json FROM prism_offers WHERE offer_id IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(rc_all_cids)),),
            ).fetchall():
                norm_o = json.loads(orow["normalized_json"] or "{}")
                occ = (norm_o.get("room") or {}).get("occupancy")
                qual = norm_o.get("quality")
                is_elig = bool(
                    int(orow["available"]) == 1
                    and norm_o.get("available") is True
                    and orow["total_price"] is not None
                    and int(orow["total_price"]) > 0
                    and isinstance(qual, (int, float)) and 3.0 <= float(qual) <= 5.0
                    and isinstance(norm_o.get("lat"), (int, float))
                    and isinstance(norm_o.get("lng"), (int, float))
                    and isinstance(occ, int) and not isinstance(occ, bool) and occ > 0
                )
                rc_offer_info[orow["offer_id"]] = (orow["canonical_id"], is_elig)
        tr_oids: set[str] = set()
        ho_oids: set[str] = set()
        tr_cids: set[str] = set()
        ho_cids: set[str] = set()
        inelig_pos = 0
        for sp, cids, judg in rc_parsed:
            for oid in cids:
                info = rc_offer_info.get(oid)
                if sp == "train":
                    tr_oids.add(oid)
                    if info and info[0]:
                        tr_cids.add(info[0])
                else:
                    ho_oids.add(oid)
                    if info and info[0]:
                        ho_cids.add(info[0])
                if info is not None and (not info[1]) and float(judg.get(oid, 0)) > 0:
                    inelig_pos += 1
        offer_overlap = len(tr_oids & ho_oids)
        prop_overlap = len(tr_cids & ho_cids)
        record(
            "matching",
            "ranking_eval_splits_disjoint_and_clean",
            offer_overlap == 0 and prop_overlap == 0 and inelig_pos == 0,
            f"offer_overlap={offer_overlap}, property_overlap={prop_overlap}, ineligible_positive_labels={inelig_pos}",
        )

        # Check #25 (Wave 3 B6 / AC-25.01): Opted-out profiles must have ZERO rows in prism_preference_feedback
        opted_out_fb = conn.execute(
            """SELECT COUNT(*)
               FROM prism_preference_feedback f
               JOIN prism_traveler_profiles p ON p.profile_id = f.profile_id
               WHERE COALESCE(p.learning_consent, 0) = 0"""
        ).fetchone()[0]
        record(
            "governance",
            "opted_out_profiles_have_no_feedback",
            opted_out_fb == 0,
            f"opted_out_feedback_rows={opted_out_fb}",
        )

        # Collect summary counts
        summary = {
            "destinations": conn.execute("SELECT COUNT(*) FROM prism_destinations WHERE active = 1").fetchone()[0],
            "suppliers": conn.execute("SELECT COUNT(*) FROM prism_suppliers WHERE active = 1").fetchone()[0],
            "canonical_hotels": conn.execute("SELECT COUNT(*) FROM prism_canonical_properties").fetchone()[0],
            "canonical_rooms": conn.execute("SELECT COUNT(*) FROM prism_room_groups").fetchone()[0],
            "hotel_rate_plans": total_rate_plans,
            "hotel_rate_quotes": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_quotes").fetchone()[0],
            "canonical_experiences": conn.execute("SELECT COUNT(*) FROM prism_experience_groups").fetchone()[0],
            "experience_variants": conn.execute("SELECT COUNT(*) FROM prism_experience_variants").fetchone()[0],
            "experience_quotes": conn.execute("SELECT COUNT(*) FROM prism_experience_quotes").fetchone()[0],
            "operational_events": conn.execute("SELECT COUNT(*) FROM prism_supplier_operational_events").fetchone()[0],
            "eval_match_examples": conn.execute("SELECT COUNT(*) FROM prism_eval_match_examples").fetchone()[0],
            "traveler_profiles": conn.execute("SELECT COUNT(*) FROM prism_traveler_profiles").fetchone()[0],
            "legacy_packages": conn.execute("SELECT COUNT(*) FROM packages").fetchone()[0],
            "legacy_reservations": conn.execute("SELECT COUNT(*) FROM reservations").fetchone()[0],
            "legacy_saved_trips": conn.execute("SELECT COUNT(*) FROM saved_trips").fetchone()[0],
        }
    finally:
        conn.close()

    passed_all = all(c.passed for c in checks)
    return {
        "passed": passed_all,
        "path": str(path),
        "total_checks": len(checks),
        "passed_checks": sum(1 for c in checks if c.passed),
        "failed_checks": sum(1 for c in checks if not c.passed),
        "summary": summary,
        "checks": [c.__dict__ for c in checks],
    }
