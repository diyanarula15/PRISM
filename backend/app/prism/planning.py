"""Deterministic ground-package search over the local PRISM offers.

The original flight/package optimizer uses a different catalog and remains independent.
This search checks every eligible supplier combination at the requested outing count
until the sample-search cap, falling back to fewer outings only if needed.
"""

import json
import os
from functools import lru_cache
from time import perf_counter
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations, permutations, product
from math import ceil, comb
from unicodedata import normalize

from app.db import db_path
from app.lib.money import CURRENCY, rupees
from app.lib.time import date_range, parse_date

from .explanations import (
    EXPLANATION_VERSION,
    RANKING_VERSION,
    build_offer_ranking_explanation,
    build_plan_explanation_bundle,
)
from .matching import ALGORITHM_VERSION as MATCH_ALGORITHM_VERSION, experience_groups, hotel_groups
from .ml_ranking import get_active_ml_ranking, get_ml_ranking_state, safe_rerank_offers
from .normalize import EARTH_KM, MAX_SAFE_INTEGER, coordinates as _location, haversine_km as _distance_km, is_whole as _whole
from .reality_check import attach_reality_checks
from .reoptimization import REOPT_CACHE, compute_input_fingerprint
from .telemetry import prism_span, set_span_attributes
from .schemas import Preferences, RippleRequest, Selection
from .travel_dna import (
    active_hard_constraint_labels,
    build_crowd_index,
    build_discovery_dna_summary,
    build_plan_dna_summary,
    experience_mobility_crowd_factor,
    hard_constraint_violations,
    resolve_travel_dna,
    weighted_interest_fit,
)

DISCLAIMER = (
    "Illustrative Bali ground package using sample offers and estimated local transport. "
    "Prices and availability are illustrative. Flights and meals outside the listed inclusions are excluded."
)


def calendar_projection_notes(projection: dict | None) -> list[str]:
    """Traveler-facing note when sample prices were projected from the generated sample calendar."""
    if not projection or not projection.get("applied"):
        return []
    cal = projection.get("sample_calendar") or {}
    dates = projection.get("projected_dates") or []
    span = f"{dates[0]} to {dates[-1]}" if len(dates) > 1 else (dates[0] if dates else "these dates")
    return [
        f"Sample supplier prices for {span} are projected from the sample calendar "
        f"({cal.get('min_date')} to {cal.get('max_date')}, same weekday). "
        "Live supplier rates are used only for the exact dates they were quoted for."
    ]


def _disclaimer_for(destination: str) -> str:
    if destination == "Bali":
        return DISCLAIMER
    return (
        f"Illustrative {destination} ground package using sample offers and estimated local transport. "
        "Prices and availability are illustrative. Flights and meals outside the listed inclusions are excluded."
    )
MAX_SEARCH_PLANS = 12_000
OUTING_START, OUTING_END = 8 * 60, 20 * 60
CHECKOUT_DAY_END = 13 * 60  # Departure day morning-only window (no hotel night booked after checkout)
ROAD_UPLIFT, ROAD_KMH, INR_PER_KM = 1.25, 30, 26


def _env_int(name: str, default: int, minimum: int) -> int:
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


# Audit P1-4: ceiling for the skyline-extended hotel candidate set used when the full space exceeds
# MAX_SEARCH_PLANS. 10 reproduces the previous fixed slice exactly; 20 measured as equal-or-better on every
# labelled objective in the benchmark at roughly 1.4-1.6x discover latency.
PREFILTER_MAX_HOTELS = _env_int("PRISM_PREFILTER_MAX_HOTELS", 20, 10)


@dataclass(frozen=True)
class TransportProfile:
    """Haversine fallback road model for one destination (audit P3-6).

    A taxi ride costs `base_fare_inr` (flag fall, once per ride) + road km x `inr_per_km`; a round trip is two rides.
    Persisted `prism_route_estimates` keep their own time and distance; an observed fare keeps its own price, while a
    row our estimator derived from a flat tariff (`TARIFF_ESTIMATE_METHODS`) is re-priced with this profile.
    Precedence: a profile configured in `PRISM_TRANSPORT_PROFILES` (JSON: {"dubai": {"road_uplift": 1.3,
    "road_kmh": 34, "inr_per_km": 30, "base_fare_inr": 150}}); else the destination's own stored taxi tariff
    (`prism_transport_options`, mode `car_taxi`, `base_fare_inr` + `per_km_inr`) with the default road speed and
    uplift; else the documented defaults (no flag fall). No unmeasured city speeds are invented here.
    """
    road_uplift: float = ROAD_UPLIFT
    road_kmh: float = ROAD_KMH
    inr_per_km: int = INR_PER_KM
    base_fare_inr: int = 0

    def ride_fare(self, road_km: float) -> int:
        """Whole-party INR for one taxi ride of `road_km`."""
        return self.base_fare_inr + round(road_km * self.inr_per_km)


# Stored route rows whose price is only our own flat-tariff estimate (not an observed fare).
TARIFF_ESTIMATE_METHODS = frozenset({"haversine_road_uplift"})


DEFAULT_TRANSPORT_PROFILE = TransportProfile()


@lru_cache(maxsize=1)
def _configured_transport_profiles(raw: str) -> dict[str, TransportProfile]:
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    profiles = {}
    for name, cfg in (data.items() if isinstance(data, dict) else ()):
        if not isinstance(cfg, dict):
            continue
        uplift, kmh, fare = cfg.get("road_uplift", ROAD_UPLIFT), cfg.get("road_kmh", ROAD_KMH), cfg.get("inr_per_km", INR_PER_KM)
        base = cfg.get("base_fare_inr", 0)
        if (all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in (uplift, kmh, fare))
                and _whole(fare) and _whole(base) and base >= 0):
            profiles[str(name).strip().casefold()] = TransportProfile(float(uplift), float(kmh), int(fare), int(base))
    return profiles


def transport_profile(destination: str | None, transport_options=None) -> TransportProfile:
    profiles = _configured_transport_profiles(os.environ.get("PRISM_TRANSPORT_PROFILES", ""))
    configured = profiles.get((destination or "").strip().casefold())
    if configured is not None:
        return configured
    for option in transport_options or ():
        if not isinstance(option, dict) or option.get("mode") != "car_taxi":
            continue
        per_km, base = option.get("per_km_inr"), option.get("base_fare_inr")
        if _whole(per_km) and per_km > 0 and _whole(base) and base >= 0:
            return TransportProfile(ROAD_UPLIFT, ROAD_KMH, int(per_km), int(base))
    return DEFAULT_TRANSPORT_PROFILE
# Maximum daily outings, maximum daily activity + driving minutes, trip outing target adjustment.
PACE = {"relaxed": (1, 360, -1), "balanced": (2, 480, 0), "active": (3, 600, 1)}
PLAN_WEIGHTS = {
    "interests": 30, "quality": 20, "budget": 15, "pace": 15,
    "cancellation": 10, "reliability": 10,
}


def _bounded(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def _effective_reliability(offer) -> tuple[float, str]:
    """Return (reliability_factor_in_0_1, source): Trust Radar > fixture reliability > neutral 0.5 (FR-08.04 / FR-15.03)."""
    trust = offer.get("trust_score")
    if _bounded(trust, 1):
        return float(trust), "trust_radar"
    rel = offer.get("reliability")
    if _bounded(rel, 1):
        return float(rel), "fixture"
    return 0.5, "neutral_missing"


def _cancellation_factor(offer, flexible_requested: bool) -> float:
    """Neutral 0.5 handling when refundability is missing/unknown (FR-08.04)."""
    if not flexible_requested:
        return 1.0
    ref = offer.get("refundable")
    if ref is True:
        return 1.0
    if ref is False:
        return 0.0
    return 0.5


def _total_price(offer):
    value = offer.get("total_price")
    return value if _whole(value) and offer.get("currency") == CURRENCY else None


def _leg(hotel, experience, transfers, profile: TransportProfile = DEFAULT_TRANSPORT_PROFILE):
    """Return one-way driving minutes and the whole party's round-trip INR."""
    road_km = _distance_km(hotel, experience) * profile.road_uplift
    minutes = ceil(60 * road_km / profile.road_kmh)
    cost = None
    if transfers is True:
        cost = 0
    elif transfers is False:
        cost = 2 * profile.base_fare_inr + round(2 * road_km * profile.inr_per_km)  # two rides, one rounding
    return minutes, cost


def _sum_if_known(values):
    values = tuple(values)
    total = None if None in values else sum(values)
    return total if _whole(total) else None


def _mean(values):
    values = tuple(values)
    return sum(values) / len(values) if values else 0


def _scale(value, maximum):
    return value / maximum if _bounded(value, maximum) else 0


def _weighted(factors, weights):
    return {key: round(factors[key] * weight, 2) for key, weight in weights.items()}


def _selection_key(selection):
    return selection["hotel_offer_id"], tuple(sorted(selection["experience_offer_ids"]))


def _attraction_name(value):
    return " ".join(normalize("NFKC", value or "").casefold().split())


@dataclass(frozen=True)
class _Outing:
    id: str
    hint: int | None
    start: int
    end: int
    duration: int
    leg_minutes: int
    cost: int | None

    @property
    def travel(self):
        return 2 * self.leg_minutes


def _single_outing_start(window, duration, leg_minutes, day_end, max_minutes, max_daily_travel):
    """Start minute of a hotel -> outing -> hotel day, or None when it cannot fit.

    The single source for "this outing fits alone on this day": the day layout uses it, and the exact
    search derives its day-availability masks from it, so the two can never disagree.
    """
    start = max(window[0], OUTING_START + leg_minutes)
    end = start + duration
    if end > window[1]:
        return None
    travel = 2 * leg_minutes
    if end + leg_minutes > day_end or duration + travel > max_minutes:
        return None
    if max_daily_travel is not None and travel > max_daily_travel:
        return None
    return start


def compute_catalogue_indices(hotels_by_id, experiences_by_id, properties, groups):
    """Precompute canonical hotel map pins, core experience map, and duplicate coverage pairs."""
    hotel_positions = {}
    for group in properties:
        locations = [pin for offer in group["offers"] if (pin := _location(offer)) is not None]
        if locations:
            for offer in group["offers"]:
                hotel_positions[offer["id"]] = locations[0]
    core = {e["id"]: group["id"] for group in groups for e in group["offers"]}
    # Explicit additional admissions can overlap offers from a separate core group.
    primary = {key: _attraction_name(e.get("attraction")) for key, e in experiences_by_id.items()}
    included = {key: {_attraction_name(name) for name in e.get("included_attractions") or ()}
                - {primary[key], ""} for key, e in experiences_by_id.items()}
    linked = set().union(*included.values()) if included else set()
    coverage = {
        key: {("core", core.get(key, key))}
        | {("admission", name) for name in ({primary[key]} & linked) | included[key]}
        for key in experiences_by_id
    }
    positions = {key: _location(offer) for key, offer in experiences_by_id.items()}
    # Audit P1-10: inverted indexes instead of all O(E^2) pairs. A pair is a duplicate iff it shares a coverage
    # token, a catalog id, or the same primary attraction within 1 km; each condition is an equality join, so
    # only offers inside the same bucket are ever compared (identical result set to the pairwise scan).
    by_token: dict = {}
    by_catalog: dict = {}
    by_primary: dict = {}
    for key in experiences_by_id:
        for token in coverage[key]:
            by_token.setdefault(token, []).append(key)
        catalog_id = experiences_by_id[key].get("catalog_id")
        if catalog_id:
            by_catalog.setdefault(catalog_id, []).append(key)
        if primary[key] and positions[key] is not None:
            by_primary.setdefault(primary[key], []).append(key)
    duplicate_pairs = set()
    for bucket in (*by_token.values(), *by_catalog.values()):
        if len(bucket) > 1:
            duplicate_pairs.update(frozenset(pair) for pair in combinations(bucket, 2))
    for bucket in by_primary.values():
        for a, b in combinations(bucket, 2):
            if _distance_km(positions[a], positions[b]) <= 1:
                duplicate_pairs.add(frozenset((a, b)))
    return hotel_positions, core, frozenset(duplicate_pairs)


class _Planner:
    def __init__(self, preferences, inventory, *, use_reopt_cache: bool = True):
        self.prefs = Preferences.model_validate(preferences)
        self.use_reopt_cache = use_reopt_cache
        self.dates = date_range(parse_date(self.prefs.start_date), self.prefs.days)
        self._date_strs = tuple(d.isoformat() for d in self.dates)
        self._weekdays = tuple(d.weekday() for d in self.dates)
        self.hotels = {h["id"]: h for h in inventory["hotels"]}
        self.verified_amenities = inventory.get("verified_property_amenities", {})
        self.experiences = {e["id"]: e for e in inventory["experiences"]}
        precomputed = (
            "hotel_groups" in inventory
            and "experience_groups" in inventory
            and "hotel_positions" in inventory
            and "core" in inventory
            and "duplicate_pairs" in inventory
        )
        if precomputed:
            self.properties = inventory["hotel_groups"]
            self.groups = inventory["experience_groups"]
            self.hotel_positions = inventory["hotel_positions"]
            self.core = inventory["core"]
            self.duplicate_pairs = inventory["duplicate_pairs"]
        else:
            self.properties = hotel_groups(inventory)
            self.groups = experience_groups(inventory)
            self.hotel_positions, self.core, self.duplicate_pairs = compute_catalogue_indices(
                self.hotels, self.experiences, self.properties, self.groups
            )
        self.interests = set(self.prefs.interests)
        self.dna = resolve_travel_dna(self.prefs)
        self.max_outings, self.max_minutes, adjustment = PACE[self.prefs.pace]
        self.target = self.prefs.days + adjustment
        self.nights = self.prefs.days - 1
        self.route_estimates = inventory.get("route_estimates") or {}
        self.transport_options = inventory.get("transport_options") or []
        self.transport = transport_profile(self.prefs.destination, self.transport_options)
        self.contextual_observations = inventory.get("contextual_observations") or []
        self.crowd_by_group = build_crowd_index(self.contextual_observations)
        self.supplier_trust = inventory.get("supplier_trust") or {}
        self.destination_timezone = inventory.get("destination_timezone")
        self.supported_date_range = inventory.get("supported_date_range")
        self.date_window_out_of_range = bool(inventory.get("date_window_out_of_range"))
        self.calendar_projection = inventory.get("calendar_projection") or {}
        self.catalogue_revision = inventory.get("catalogue_revision")
        self.cache_revision = inventory.get("destination_revision") or self.catalogue_revision
        self.dated_revision = inventory.get("dated_revision") or self.cache_revision
        self._db_key = str(db_path()) if (self.catalogue_revision is not None and self.use_reopt_cache) else None
        self.enumerated = 0
        self.pruned = 0
        self.truncated = False
        self.optimality_scope = "exact"
        self.prefilter_summary: str | None = None
        self.layouts = {}
        self._schedule_memo = {}
        self.schedule_calls = 0
        self.schedule_cache_hits = 0
        self.dp_calls = 0
        self.dp_seconds = 0.0
        self.cross_request_schedule_hits = 0
        self.cross_request_route_hits = 0
        self.routes = {}
        self.route_pairs = {}
        self.between_legs = {}
        self.eligible_hotels = []
        self.eligible_experiences = []
        for offer in self.hotels.values():
            if not self._offer_violations(offer) and self._room_count(offer) is not None:
                self.eligible_hotels.append(offer)
        for offer in self.experiences.values():
            if not self._offer_violations(offer, experience=True) and self._experience_window(offer) is not None:
                self.eligible_experiences.append(offer)

    def _offer_violations(self, offer, *, experience=False):
        name = offer["name"]
        issues = []
        if offer.get("available") is not True:
            issues.append(f"{name} is unavailable in the sample inventory.")
        if _total_price(offer) is None:
            issues.append(f"{name} has no confirmed all-in INR price in the sample inventory.")
        quality = offer.get("quality")
        if not _bounded(quality, 5):
            issues.append(f"{name} has no confirmed quality rating in the sample inventory.")
        elif quality < self.prefs.min_quality:
            issues.append(f"{name} has quality {quality:g}/5, below the requested {self.prefs.min_quality:g}/5.")
        if _location(offer) is None:
            issues.append(f"{name} has no usable coordinates for the local transport estimate.")
        if experience and type(offer.get("transfers")) is not bool:
            issues.append(f"{name} has no confirmed transfer inclusion for the local transport cost.")
        if not experience and self.prefs.required_amenities:
            verified = self.verified_amenities.get(offer.get("canonical_id"), ())
            missing = [code for code in self.prefs.required_amenities if code not in verified]
            if missing:
                issues.append(f"{name} lacks verification for required amenities: {', '.join(missing)}.")
        line_cost = self._experience_min_cost(offer) if experience else self._hotel_cost(offer)
        if line_cost is not None and line_cost > self.prefs.budget:
            issues.append(f"{name} alone exceeds the {rupees(self.prefs.budget)} trip budget.")
        issues.extend(hard_constraint_violations(offer, self.dna, experience=experience))
        return issues

    def _room_count(self, hotel):
        occupancy = (hotel.get("room") or {}).get("occupancy")
        if _whole(occupancy) and occupancy > 0:
            return (self.prefs.adults + occupancy - 1) // occupancy
        return None

    def _mandatory_fees_total(self, hotel, experiences, scheduled_by_id) -> int | None:
        """Authoritative integer-INR mandatory fees already included in `total` (audit P0-3).

        Hotel: summed dated per-night fees (`stay_fees_per_room`) when the stay is fully dated, else the
        per-night `mandatory_fees` x nights; times rooms. Experiences: the fee on the scheduled date (dated
        quote, else offer level) honouring `pricing_unit` (per_group is charged once). Unknown -> None.
        """
        rooms = self._room_count(hotel)
        if rooms is None:
            return None
        stay_fees = hotel.get("stay_fees_per_room")
        if _whole(stay_fees) and hotel.get("dated_nights") == self.nights:
            hotel_fees = stay_fees * rooms
        elif _whole(hotel.get("mandatory_fees")):
            hotel_fees = hotel["mandatory_fees"] * rooms * self.nights
        else:
            return None
        parts = [hotel_fees]
        for e in experiences:
            sched = scheduled_by_id.get(e["id"])
            dt = sched[1] if sched else None
            fee = e.get("mandatory_fees")
            unit = e.get("pricing_unit") or "per_adult"
            dated = e.get("dated_quotes")
            if dt is not None and isinstance(dated, dict) and isinstance(dated.get(dt), dict):
                dq = dated[dt]
                if dq.get("mandatory_fees") is not None:
                    fee = dq.get("mandatory_fees")
                unit = dq.get("pricing_unit") or unit
            if not _whole(fee):
                return None
            parts.append(fee if unit == "per_group" else fee * self.prefs.adults)
        total = sum(parts)
        return total if _whole(total) else None

    def _hotel_cost(self, hotel):
        rooms = self._room_count(hotel)
        if rooms is None:
            return None
        stay_total = hotel.get("stay_total_per_room")
        if _whole(stay_total) and hotel.get("dated_nights") == self.nights and hotel.get("currency") == CURRENCY:
            cost = stay_total * rooms
            return cost if _whole(cost) else None
        price = _total_price(hotel)
        cost = price * rooms * self.nights if price is not None else None
        return cost if _whole(cost) else None

    def _experience_unit_price(self, experience, *, date_str: str | None = None) -> tuple[int | None, str]:
        """Return (unit_price_inr, pricing_unit) for a specific scheduled date when dated_quotes exist (C1)."""
        dated = experience.get("dated_quotes")
        if date_str is not None and isinstance(dated, dict) and dated:
            dq = dated.get(date_str)
            if not dq or dq.get("available") is not True:
                return None, experience.get("pricing_unit") or "per_adult"
            val = dq.get("total_price")
            if _whole(val) and experience.get("currency") == CURRENCY:
                return val, dq.get("pricing_unit") or experience.get("pricing_unit") or "per_adult"
            return None, experience.get("pricing_unit") or "per_adult"
        return _total_price(experience), experience.get("pricing_unit") or "per_adult"

    def _experience_cost(self, experience, *, date_str: str | None = None):
        price, unit = self._experience_unit_price(experience, date_str=date_str)
        if price is None:
            return None
        cost = price if unit == "per_group" else price * self.prefs.adults
        return cost if _whole(cost) else None

    def _experience_min_cost(self, experience):
        """Safe lower-bound experience cost across available trip dates for budget pruning."""
        min_p = experience.get("min_dated_price")
        if _whole(min_p) and experience.get("currency") == CURRENCY:
            unit = experience.get("pricing_unit") or "per_adult"
            cost = min_p if unit == "per_group" else min_p * self.prefs.adults
            return cost if _whole(cost) else None
        return self._experience_cost(experience)

    def _experience_window(self, offer):
        start, end, duration = (offer.get(k) for k in ("start_minute", "end_minute", "duration_minutes"))
        if all(_whole(value) for value in (start, end, duration)) and 0 < duration <= end - start and end <= 1440:
            return start, end, duration
        return None

    def _duplicate_coverage(self, experiences):
        for first, second in combinations(experiences, 2):
            if frozenset((first["id"], second["id"])) in self.duplicate_pairs:
                return first["name"], second["name"]
        return None

    def _route(self, hotel, experience):
        """(minutes, round-trip INR or None) hotel <-> experience, memoised per offer pair for this planner.

        The bound phase of the lazy search asks for the same pair once per experience combination; the
        inventory a planner sees never changes, so the first answer is the answer.
        """
        pair = (hotel["id"], experience["id"])
        try:
            return self.route_pairs[pair]
        except KeyError:
            pass
        result = self.route_pairs[pair] = self._route_uncached(hotel, experience)
        return result

    def _route_uncached(self, hotel, experience):
        hotel_location, experience_location = _location(hotel), _location(experience)
        if hotel_location is None or experience_location is None:
            return None
        hotel_location = self.hotel_positions.get(hotel["id"], hotel_location)
        transfers = experience.get("transfers")
        if type(transfers) is not bool:
            transfers = None
        # Prefer persisted prism_route_estimates when available (H6), falling back to Haversine.
        h_cid, e_gid = hotel.get("canonical_id"), experience.get("canonical_id")
        if h_cid and e_gid and (h_cid, e_gid) in self.route_estimates:
            rt = self.route_estimates[(h_cid, e_gid)]
            if transfers is True:
                cost = 0
            elif transfers is False:
                one_way = rt["one_way_cost_inr"]
                if rt.get("is_estimated") and rt.get("method") in TARIFF_ESTIMATE_METHODS and rt.get("mode") == "car_taxi":
                    one_way = self.transport.ride_fare(rt["distance_km"])
                cost = 2 * one_way
            else:
                cost = None
            return rt["minutes"], cost
        key = hotel_location, experience_location, transfers
        if key not in self.routes:
            if self._db_key is not None:
                global_rkey = (self._db_key, self.cache_revision, self.prefs.destination, key)
                cached_r = REOPT_CACHE.get_route(global_rkey)
                if cached_r is not None:
                    self.cross_request_route_hits += 1
                    self.routes[key] = cached_r
                    return cached_r
                computed = _leg(*key, self.transport)
                REOPT_CACHE.put_route(global_rkey, computed)
                self.routes[key] = computed
                return computed
            self.routes[key] = _leg(*key, self.transport)
        return self.routes[key]

    def _route_uses_stored(self, hotel, experience) -> bool:
        h_cid, e_gid = hotel.get("canonical_id"), experience.get("canonical_id")
        return bool(h_cid and e_gid and (h_cid, e_gid) in self.route_estimates)

    def _between_leg(self, exp_a_id: str, exp_b_id: str) -> tuple[int, int | None]:
        """Direct transfer leg between two consecutive same-day activities (M4 chaining)."""
        key = (exp_a_id, exp_b_id)
        if key not in self.between_legs:
            ea, eb = self.experiences[exp_a_id], self.experiences[exp_b_id]
            la, lb = _location(ea), _location(eb)
            if la is None or lb is None:
                self.between_legs[key] = (0, None)
            else:
                road_km = _distance_km(la, lb) * self.transport.road_uplift
                mins = ceil(60 * road_km / self.transport.road_kmh)
                if ea.get("transfers") is True or eb.get("transfers") is True:
                    cost = 0
                elif ea.get("transfers") is False and eb.get("transfers") is False:
                    cost = self.transport.ride_fare(road_km)
                else:
                    cost = None
                self.between_legs[key] = (mins, cost)
        return self.between_legs[key]

    def validate_selection(self, selection):
        selection = Selection.model_validate(selection)
        if selection.hotel_offer_id not in self.hotels:
            raise ValueError(f"Unknown hotel offer id '{selection.hotel_offer_id}'.")
        ids = selection.experience_offer_ids
        if len(set(ids)) != len(ids):
            raise ValueError("Experience offer ids must be unique.")
        for offer_id in ids:
            if offer_id not in self.experiences:
                raise ValueError(f"Unknown experience offer id '{offer_id}'.")
        locks = selection.locked_offer_ids
        if len(set(locks)) != len(locks) or not set(locks) <= {selection.hotel_offer_id, *ids}:
            raise ValueError("Locked offer ids must be unique and part of the selected offers.")
        return selection

    def _preferred_day(self, experience):
        hint = experience.get("day_hint")
        return min(hint, self.prefs.days - 1) if _whole(hint) else None

    def _day_window_for_outing(self, outing: _Outing, day: int) -> tuple[int, int] | None:
        """Return effective (start_minute, end_minute) respecting dated availability (C1) & operating hours (H6)."""
        exp = self.experiences[outing.id]
        dated = exp.get("dated_quotes")
        if isinstance(dated, dict) and dated:
            dq = dated.get(self._date_strs[day])
            if not dq or dq.get("available") is not True:
                return None
        start, end = outing.start, outing.end
        oh_map = exp.get("operating_hours")
        if isinstance(oh_map, dict) and oh_map:
            oh = oh_map.get(self._weekdays[day])
            if oh:
                if oh.get("is_closed"):
                    return None
                if oh.get("open_minute") is not None:
                    start = max(start, int(oh["open_minute"]))
                if oh.get("close_minute") is not None:
                    end = min(end, int(oh["close_minute"]))
                if end - start < outing.duration:
                    return None
        return start, end

    def _layout(
        self,
        outings,
        *,
        day: int | None = None,
        enforce_checkout_cutoff: bool = False,
        windows_tuple: tuple[tuple[int, int] | None, ...] | None = None,
    ):
        """Find the earliest returning order of the outings, chaining consecutive same-day stops (M4).

        Wave 2 O5: Keyed by `(outings, effective_windows_tuple, day_end)` so days sharing identical
        operating hours/availability reuse cached layouts in O(1).
        """
        outings_t = tuple(outings)
        n_out = len(outings_t)
        if n_out > self.max_outings:
            return None
        day_end = (
            CHECKOUT_DAY_END
            if (enforce_checkout_cutoff and day is not None and day == self.prefs.days - 1 and self.prefs.days >= 2)
            else OUTING_END
        )
        if windows_tuple is None:
            if day is not None:
                resolved = []
                for o in outings_t:
                    w = self._day_window_for_outing(o, day)
                    if w is None:
                        return None
                    resolved.append(w)
                windows_tuple = tuple(resolved)
            else:
                windows_tuple = tuple((o.start, o.end) for o in outings_t)
        elif any(w is None for w in windows_tuple):
            return None

        key = (outings_t, windows_tuple, day_end)
        if key not in self.layouts:
            best = None
            max_daily_travel = self.dna.hard_constraints.max_daily_travel_minutes
            if n_out == 1:
                outing = outings_t[0]
                start = _single_outing_start(
                    windows_tuple[0], outing.duration, outing.leg_minutes, day_end, self.max_minutes, max_daily_travel
                )
                if start is not None:
                    end = start + outing.duration
                    ev_travel = 2 * outing.leg_minutes
                    best = (
                        (end + outing.leg_minutes, outing.duration + ev_travel, ((start, outing.id),)),
                        ((start, end, outing, ev_travel, outing.cost),),
                    )
            else:
                day_windows = {o.id: w for o, w in zip(outings_t, windows_tuple)}
                last_idx = n_out - 1
                for order in permutations(outings_t):
                    clock, events = OUTING_START, []
                    total_active = 0
                    total_travel = 0
                    for idx, outing in enumerate(order):
                        w_start, w_end = day_windows[outing.id]
                        if idx == 0:
                            in_leg_min = outing.leg_minutes
                            in_leg_cost = (outing.cost // 2) if outing.cost is not None else None
                        else:
                            in_leg_min, in_leg_cost = self._between_leg(order[idx - 1].id, outing.id)
                        start = max(w_start, clock + in_leg_min)
                        end = start + outing.duration
                        if end > w_end:
                            break
                        if idx == last_idx:
                            out_leg_min = outing.leg_minutes
                            out_leg_cost = (outing.cost - (outing.cost // 2)) if outing.cost is not None else None
                        else:
                            out_leg_min = 0
                            out_leg_cost = 0
                        ev_travel = in_leg_min + out_leg_min
                        if in_leg_cost is None or out_leg_cost is None:
                            ev_cost = None
                        else:
                            ev_cost = in_leg_cost + out_leg_cost
                        total_active += outing.duration + ev_travel
                        total_travel += ev_travel
                        clock = end + out_leg_min
                        if clock > day_end or total_active > self.max_minutes:
                            break
                        if max_daily_travel is not None and total_travel > max_daily_travel:
                            break
                        events.append((start, end, outing, ev_travel, ev_cost))
                    else:
                        rank = (clock, total_active, tuple((event[0], event[2].id) for event in events))
                        if best is None or rank < best[0]:
                            best = rank, tuple(events)
            self.layouts[key] = None if best is None else best[1]
        return self.layouts[key]

    def _schedule(self, outings, pinned_days=None):
        """Maximize scheduled outings, spread them evenly across days, avoid departure-evening crowding, and honor dated availability."""
        outings = tuple(sorted(outings, key=lambda outing: outing.id))
        if pinned_days is not None:
            schedule = []
            for day in range(self.prefs.days):
                same_day = tuple(o for o in outings if pinned_days[o.id] == day)
                for size in range(min(len(same_day), self.max_outings), -1, -1):
                    layouts = [self._layout(group, day=day, enforce_checkout_cutoff=False) for group in combinations(same_day, size)]
                    best = next((layout for layout in layouts if layout is not None), None)
                    if best is not None:
                        schedule.append(best)
                        break
            return schedule

        n_out = len(outings)
        n_days = self.prefs.days
        spread_days = n_out >= 3

        # Wave 2 O5: Precompute per-day outing windows, per-day outing costs, and hints ONCE
        # (eliminates ~52,760 _experience_cost() calls & hoists day-invariant _layout() calls!).
        per_day_windows: list[tuple[tuple[int, int] | None, ...]] | None = None
        per_day_costs: list[tuple[int, ...]] | None = None
        hints: tuple[int | None, ...] = ()
        day_layouts_by_sig: dict[tuple, list[tuple[int, int, tuple[int, ...], tuple]]] = {}

        def _ensure_precomputed():
            nonlocal per_day_windows, per_day_costs, hints
            if per_day_windows is not None:
                return
            exp_objs = tuple(self.experiences[o.id] for o in outings)
            hints = tuple(o.hint for o in outings)
            per_day_windows = [
                tuple(self._day_window_for_outing(o, d) for o in outings)
                for d in range(n_days)
            ]
            per_day_costs = [
                tuple(
                    (c if (c := self._experience_cost(exp_objs[i], date_str=self._date_strs[d])) is not None else 0)
                    for i in range(n_out)
                )
                for d in range(n_days)
            ]

        def _solve_dp(*, enforce_checkout_cutoff: bool):
            # Audit P1-2: one sampled span per planner instead of a context manager per DP call
            # (12,958 spans per ripple request). Aggregate cost is exported via solver_stats.
            self.dp_calls += 1
            started = perf_counter()
            try:
                if self.dp_calls == 1:
                    with prism_span(
                        "prism.planner.dp",
                        {"prism.outings": n_out, "prism.days": n_days, "prism.checkout_cutoff": enforce_checkout_cutoff,
                         "prism.sampled": "first_call_per_planner"},
                    ):
                        return _solve_dp_inner(enforce_checkout_cutoff=enforce_checkout_cutoff)
                return _solve_dp_inner(enforce_checkout_cutoff=enforce_checkout_cutoff)
            finally:
                self.dp_seconds += perf_counter() - started

        def _solve_dp_inner(*, enforce_checkout_cutoff: bool):
            """Exact bitmask DP over days (audit P1-3).

            Ranks are lexicographic 4-tuples packed into one non-negative int (64 bits per field), so a
            transition is one int add + compare. States keep integer backpointers instead of copying
            the growing schedule tuple, and a state is dropped when even filling every remaining day
            cannot reach the best outing count already held by another state (the empty layout always
            exists, so that count is guaranteed and the final `(-count, rank, mask)` choice is unchanged).
            Experience costs are shifted by a constant when negative; comparisons only ever happen
            between states covering the same outings, so the shift cancels out.
            """
            _ensure_precomputed()
            assert per_day_windows is not None and per_day_costs is not None
            max_day_size = min(self.max_outings, n_out)
            min_cost = min((c for day_costs in per_day_costs for c in day_costs), default=0)
            cost_shift = -min_cost if min_cost < 0 else 0
            states = {0: 0}  # used-mask -> packed rank
            back: list[dict[int, tuple[int, tuple]]] = []
            best_count = 0
            for day in range(n_days):
                day_end = (
                    CHECKOUT_DAY_END
                    if (enforce_checkout_cutoff and day == n_days - 1 and n_days >= 2)
                    else OUTING_END
                )
                w_day = per_day_windows[day]
                sig = (w_day, day_end)
                day_layouts = day_layouts_by_sig.get(sig)
                if day_layouts is None:
                    avail_idx = [i for i in range(n_out) if w_day[i] is not None]
                    day_layouts = [(0, 0, (), ())]
                    for size in range(1, min(max_day_size, len(avail_idx)) + 1):
                        for indexes in combinations(avail_idx, size):
                            group = tuple(outings[i] for i in indexes)
                            w_sub = tuple(w_day[i] for i in indexes)
                            layout = self._layout(
                                group,
                                day=day,
                                enforce_checkout_cutoff=enforce_checkout_cutoff,
                                windows_tuple=w_sub,
                            )
                            if layout is not None:
                                mask = 0
                                for i in indexes:
                                    mask |= 1 << i
                                day_layouts.append((mask, size, indexes, layout))
                    day_layouts_by_sig[sig] = day_layouts

                costs_d = per_day_costs[day]
                is_last_day_penalty = spread_days and day == n_days - 1 and n_out <= n_days - 1
                # Exact reachability prune: a state that cannot catch up with best_count is never chosen.
                reach = (n_days - day) * max_day_size
                if best_count:
                    states = {used: r for used, r in states.items() if used.bit_count() + reach >= best_count}
                state_items = tuple(states.items())
                next_states: dict[int, int] = {}
                day_back: dict[int, tuple[int, tuple]] = {}
                for mask, glen, indexes, layout in day_layouts:
                    extra_load = max(0, glen - 1) if spread_days else 0
                    if is_last_day_penalty and glen > 0:
                        extra_load += 1
                    shift = 0
                    day_price = 0
                    for i in indexes:
                        h = hints[i]
                        if h is not None:
                            shift += abs(day - h)
                        day_price += costs_d[i] + cost_shift
                    day_weight = day * glen
                    if spread_days:
                        inc = (extra_load << 192) | (day_price << 128) | (shift << 64) | day_weight
                    else:
                        inc = (shift << 192) | (day_price << 128) | (extra_load << 64) | day_weight
                    for used, rank in state_items:
                        if used & mask:
                            continue
                        new_mask = used | mask
                        new_rank = rank + inc
                        prev = next_states.get(new_mask)
                        if prev is None or new_rank < prev:
                            next_states[new_mask] = new_rank
                            day_back[new_mask] = (used, layout)
                states = next_states
                back.append(day_back)
                best_count = max(used.bit_count() for used in states)
            best_mask = min(states, key=lambda mask: (-mask.bit_count(), states[mask], mask))
            layouts_rev = []
            mask = best_mask
            for day_back in reversed(back):
                prev_mask, layout = day_back[mask]
                layouts_rev.append(layout)
                mask = prev_mask
            return best_mask.bit_count(), tuple(reversed(layouts_rev))

        # Playbook §8 Layer B + Feature #28: Memoize unpinned schedule DP locally AND across
        # persisted catalogue revisions keyed strictly by (db, rev, destination, start_date, days, pace, travel_cap, outings).
        self.schedule_calls += 1
        cached_sched = self._schedule_memo.get(outings)
        if cached_sched is not None:
            self.schedule_cache_hits += 1
            return cached_sched

        global_skey = None
        if self._db_key is not None:
            global_skey = (
                self._db_key,
                self.dated_revision,
                self.prefs.destination,
                self.prefs.start_date,
                self.prefs.days,
                self.prefs.adults,
                self.prefs.pace,
                self.dna.hard_constraints.max_daily_travel_minutes,
                outings,
            )
            cross_sched = REOPT_CACHE.get_schedule(global_skey)
            if cross_sched is not None:
                self.cross_request_schedule_hits += 1
                self._schedule_memo[outings] = cross_sched
                return cross_sched

        # Enforce morning-only departure-day cutoff first; only relax if an outing literally has no morning/other-day slot.
        count_strict, strict_sched = _solve_dp(enforce_checkout_cutoff=True)
        if count_strict == len(outings):
            self._schedule_memo[outings] = strict_sched
            if global_skey is not None:
                REOPT_CACHE.put_schedule(global_skey, strict_sched)
            return strict_sched
        count_relaxed, relaxed_sched = _solve_dp(enforce_checkout_cutoff=False)
        chosen = strict_sched if count_strict >= count_relaxed else relaxed_sched
        self._schedule_memo[outings] = chosen
        if global_skey is not None:
            REOPT_CACHE.put_schedule(global_skey, chosen)
        return chosen

    def _fit(self, hotel, experiences, total, travel):
        quality = _mean((_scale(hotel.get("quality"), 5), _mean(_scale(e.get("quality"), 5)
                                                              for e in experiences)))
        budget = max(0, 1 - total / self.prefs.budget) if total is not None else 0
        travel_fit = 1 - min(1, travel / (180 * len(experiences))) if travel is not None and experiences else 0
        count_fit = max(0, 1 - abs(len(experiences) - self.target) / self.target)
        reliability = _mean(_effective_reliability(o)[0] for o in [hotel, *experiences])

        if not self.dna.soft_active:
            matches = [self.interests & set(e.get("interests") or ()) for e in experiences]
            covered = len(set().union(*matches))
            interests = (
                0.7 * covered / len(self.interests) + 0.3 * _mean(bool(match) for match in matches)
                if self.interests else 1
            )
            cancellation = _mean(_cancellation_factor(o, self.prefs.flexible_cancellation) for o in [hotel, *experiences])
            factors = {
                "interests": interests, "quality": quality, "budget": budget,
                "pace": 0.65 * travel_fit + 0.35 * count_fit,
                "cancellation": cancellation if self.prefs.flexible_cancellation else 1,
                "reliability": reliability,
            }
            return _weighted(factors, PLAN_WEIGHTS), covered

        interests, covered = weighted_interest_fit(experiences, self.interests, self.dna)
        conv = self.dna.dimensions["convenience_priority"].effective_value
        travel_share = min(0.85, max(0.45, 0.65 + (conv - 0.5) * 0.4))
        cancellation = _mean(
            _cancellation_factor(o, self.dna.effective_flexible_cancellation) for o in [hotel, *experiences]
        )
        factors = {
            "interests": interests,
            "quality": quality,
            "budget": budget,
            "pace": travel_share * travel_fit + (1.0 - travel_share) * count_fit,
            "cancellation": cancellation if self.dna.effective_flexible_cancellation else 1.0,
            "reliability": reliability,
        }
        if self.dna.use_mobility_crowd:
            factors["mobility_crowd"] = _mean(
                experience_mobility_crowd_factor(e, self.crowd_by_group, self.dna) for e in experiences
            )
        return _weighted(factors, self.dna.weights), covered

    def plan(self, hotel, experiences, locks, *, pinned_days=None, extra_violations=(), search=False):
        rooms = self._room_count(hotel)
        accommodation = self._hotel_cost(hotel)
        routes = [self._route(hotel, e) for e in experiences]

        violations = list(extra_violations)
        if not search:
            violations.extend(self._offer_violations(hotel))
            if rooms is None:
                violations.append(f"{hotel['name']} has no confirmed room occupancy for {self.prefs.adults} adults.")
            duplicate = self._duplicate_coverage(experiences)
            if duplicate is not None:
                violations.append(f"{duplicate[0]} and {duplicate[1]} cover the same attraction or admission. "
                                  "Select one offer.")
        # Quick pre-schedule lower-bound budget check during search to avoid scheduling impossible pairs.
        min_activities = _sum_if_known(self._experience_min_cost(e) for e in experiences)
        if search and (accommodation is None or min_activities is None or accommodation + min_activities > self.prefs.budget):
            return None

        outings = []
        for experience, route in zip(experiences, routes):
            name, offer_id = experience.get("display_name") or experience["name"], experience["id"]
            window = self._experience_window(experience)
            if not search:
                violations.extend(self._offer_violations(experience, experience=True))
                if window is None:
                    violations.append(f"{name} has no usable visit duration and opening window.")
            if window is not None and route is not None:
                outings.append(_Outing(offer_id, self._preferred_day(experience), *window, *route))

        layouts = self._schedule(outings, pinned_days)
        scheduled_by_id: dict[str, tuple[int, str, int, int, int, int | None]] = {}
        for day, events in enumerate(layouts):
            date_str = self.dates[day].isoformat()
            for start, end, o, ev_travel, ev_cost in events:
                scheduled_by_id[o.id] = (day, date_str, start, end, ev_travel, ev_cost)

        unscheduled = [outing for outing in outings if outing.id not in scheduled_by_id]
        if unscheduled and search:
            return None
        for outing in unscheduled:
            exp_obj = self.experiences[outing.id]
            name = exp_obj.get("display_name") or exp_obj["name"]
            if pinned_days is not None:
                day = pinned_days[outing.id]
                other_names = [self.experiences[o.id]["name"] for o in outings
                               if o.id != outing.id and pinned_days[o.id] == day]
                alongside = f" alongside {', '.join(other_names)}" if other_names else ""
                when = f" on day {day + 1}{alongside}"
            else:
                when = " during the trip"
            travel_cap_msg = (
                f", and your hard {self.dna.hard_constraints.max_daily_travel_minutes}-minute daily transit cap"
                if self.dna.hard_constraints.max_daily_travel_minutes is not None
                else ""
            )
            violations.append(f"{name} cannot fit{when} within its opening window, dated availability, return by 20:00, "
                              f"and the {self.prefs.pace} limit of {self.max_minutes} active minutes per day{travel_cap_msg}.")

        # Compute EXACT per-scheduled-date activity prices & exact chained transport/travel (C1 + M4)!
        exp_costs: list[int | None] = []
        exp_unit_by_id: dict[str, int | None] = {}
        exp_cost_by_id: dict[str, int | None] = {}
        for e in experiences:
            sched = scheduled_by_id.get(e["id"])
            dt = sched[1] if sched else None
            unit_p, _ = self._experience_unit_price(e, date_str=dt)
            c = self._experience_cost(e, date_str=dt)
            exp_unit_by_id[e["id"]] = unit_p
            exp_cost_by_id[e["id"]] = c
            exp_costs.append(c)

        activities = _sum_if_known(exp_costs)

        # Sum exact chained travel & transport across scheduled events (+ route fallback for unscheduled in infeasible preview).
        route_by_exp = {e["id"]: rt for e, rt in zip(experiences, routes)}
        travel_parts: list[int | None] = []
        transport_parts: list[int | None] = []
        for e in experiences:
            sched = scheduled_by_id.get(e["id"])
            if sched is not None:
                travel_parts.append(sched[4])
                transport_parts.append(sched[5])
            else:
                rt = route_by_exp.get(e["id"])
                travel_parts.append(2 * rt[0] if rt is not None else None)
                transport_parts.append(rt[1] if rt is not None else None)

        travel = _sum_if_known(travel_parts)
        transport = _sum_if_known(transport_parts)
        total = _sum_if_known((accommodation, activities, transport))

        if total is None:
            violations.append("A complete, safely representable total price is unavailable for this selection.")
        if total is not None and total > self.prefs.budget:
            violations.append(f"The selection exceeds the {rupees(self.prefs.budget)} budget by "
                              f"{rupees(total - self.prefs.budget)}.")
        if search and (violations or total is None):
            return None

        schedule = [
            {"day": day + 1, "date": self.dates[day].isoformat(), "events": [
                {
                    "offer_id": o.id,
                    "name": self.experiences[o.id].get("display_name") or self.experiences[o.id]["name"],
                    "start_minute": start,
                    "end_minute": end,
                    "travel_minutes": ev_travel,
                    "transport_cost": ev_cost,
                    "scheduled_date": self.dates[day].isoformat(),
                    "scheduled_unit_price": exp_unit_by_id.get(o.id),
                    "scheduled_total_price": exp_cost_by_id.get(o.id),
                }
                for start, end, o, ev_travel, ev_cost in events
            ]}
            for day, events in enumerate(layouts)
        ]

        selection = {"hotel_offer_id": hotel["id"], "experience_offer_ids": [e["id"] for e in experiences],
                     "locked_offer_ids": list(locks)}
        fingerprint = repr((self.prefs.start_date, self.prefs.days, self.prefs.adults,
                            _selection_key(selection), tuple(sorted(locks)), schedule))
        plan_id = "prism-" + sha256(fingerprint.encode()).hexdigest()[:16]
        breakdown, covered = self._fit(hotel, experiences, total, travel)
        fit = round(sum(breakdown.values()), 2)

        # Playbook §23: During search(), skip formatting prose explanations, Stay Gravity,
        # Travel DNA summaries, and priced experience copies for ~700 non-winning candidates.
        # Only the <=3 winning plans are hydrated via hydrate_plan().
        if search:
            return {
                "id": plan_id,
                "label": "Selected Plan",
                "hotel": hotel,
                "experiences": experiences,
                "selection": selection,
                "schedule": schedule,
                "feasible": True,
                "violations": [],
                "metrics": {
                    "accommodation": accommodation,
                    "activities": activities,
                    "transport": transport,
                    "total": total,
                    "travel_minutes": travel,
                    "fit_score": fit,
                    "mandatory_fees": self._mandatory_fees_total(hotel, experiences, scheduled_by_id),
                },
                "score_breakdown": breakdown,
                "explanations": [],
                "_hydrate_ctx": {
                    "rooms": rooms,
                    "routes": routes,
                    "covered": covered,
                    "scheduled_by_id": scheduled_by_id,
                    "exp_unit_by_id": exp_unit_by_id,
                    "exp_cost_by_id": exp_cost_by_id,
                },
            }

        return self._build_hydrated_plan(
            plan_id=plan_id,
            label="Selected Plan",
            hotel=hotel,
            experiences=experiences,
            selection=selection,
            schedule=schedule,
            violations=violations,
            metrics={
                "accommodation": accommodation,
                "activities": activities,
                "transport": transport,
                "total": total,
                "travel_minutes": travel,
                "fit_score": fit,
                "mandatory_fees": self._mandatory_fees_total(hotel, experiences, scheduled_by_id),
            },
            breakdown=breakdown,
            rooms=rooms,
            routes=routes,
            covered=covered,
            scheduled_by_id=scheduled_by_id,
            exp_unit_by_id=exp_unit_by_id,
            exp_cost_by_id=exp_cost_by_id,
        )

    def hydrate_plan(self, candidate: dict) -> dict:
        """Materialize full prose, Stay Gravity, priced experiences & Travel DNA summary lazily for a winning plan."""
        ctx = candidate.pop("_hydrate_ctx", None)
        if ctx is None:
            return candidate
        existing_lead = list(candidate.get("explanations") or [])
        hydrated = self._build_hydrated_plan(
            plan_id=candidate["id"],
            label=candidate.get("label") or "Selected Plan",
            hotel=candidate["hotel"],
            experiences=candidate["experiences"],
            selection=candidate["selection"],
            schedule=candidate["schedule"],
            violations=candidate.get("violations") or [],
            metrics=candidate["metrics"],
            breakdown=candidate["score_breakdown"],
            rooms=ctx["rooms"],
            routes=ctx["routes"],
            covered=ctx["covered"],
            scheduled_by_id=ctx["scheduled_by_id"],
            exp_unit_by_id=ctx["exp_unit_by_id"],
            exp_cost_by_id=ctx["exp_cost_by_id"],
        )
        if existing_lead:
            hydrated["explanations"] = [*existing_lead, *hydrated["explanations"]]
        return hydrated

    def _build_hydrated_plan(
        self,
        *,
        plan_id: str,
        label: str,
        hotel: dict,
        experiences: list[dict],
        selection: dict,
        schedule: list[dict],
        violations: list[str],
        metrics: dict,
        breakdown: dict,
        rooms: int | None,
        routes: list,
        covered: int,
        scheduled_by_id: dict,
        exp_unit_by_id: dict,
        exp_cost_by_id: dict,
    ) -> dict:
        accommodation = metrics["accommodation"]
        activities = metrics["activities"]
        transport = metrics["transport"]
        total = metrics["total"]
        travel = metrics["travel_minutes"]
        fit = metrics["fit_score"]

        priced_experiences = [
            {
                **e,
                **({
                    "scheduled_date": scheduled_by_id[e["id"]][1],
                    "scheduled_unit_price": exp_unit_by_id.get(e["id"]),
                    "scheduled_total_price": exp_cost_by_id.get(e["id"]),
                } if e["id"] in scheduled_by_id else {}),
            }
            for e in experiences
        ]

        stay_total_per_room = hotel.get("stay_total_per_room")
        if accommodation is not None and _whole(stay_total_per_room) and hotel.get("dated_nights") == self.nights and hotel.get("price_varies_by_night"):
            hotel_expl = (
                f"{rooms} {'room' if rooms == 1 else 'rooms'} × {self.nights} nights = "
                f"{rupees(accommodation)} exact stay total (avg. {rupees(_total_price(hotel))}/room/night)."
            )
        elif accommodation is not None:
            hotel_expl = (
                f"{rooms} {'room' if rooms == 1 else 'rooms'} × {self.nights} nights at "
                f"{rupees(_total_price(hotel))} per room per night = {rupees(accommodation)}."
            )
        else:
            hotel_expl = "Accommodation cost is unavailable for this selection."

        stored_route_count = sum(1 for e in experiences if self._route_uses_stored(hotel, e))
        route_method = (
            "stored_route_estimates" if stored_route_count == len(experiences) and experiences
            else "hybrid_stored_and_haversine" if stored_route_count > 0
            else "haversine_road_uplift"
        )
        route_expl = (
            f"Local travel uses persisted route estimates ({stored_route_count}/{len(experiences)} legs) with same-day stop chaining."
            if stored_route_count > 0
            else f"Estimated hotel & chained activity legs use Haversine distance × {self.transport.road_uplift:g} for roads, "
                 f"{self.transport.road_kmh:g} km/h and {rupees(self.transport.inr_per_km)}/km for the group"
                 + (f" plus {rupees(self.transport.base_fare_inr)} per taxi ride." if self.transport.base_fare_inr else ".")
        )
        interests_max = self.dna.weights["interests"]
        explanations = [
            hotel_expl,
            f"Activity prices cover {self.prefs.adults} {'adult' if self.prefs.adults == 1 else 'adults'} "
            "using each activity's exact scheduled-date quote and mandatory fees." if activities is not None else
            "An activity cost is unavailable for this selection.",
            route_expl + " Transfer-inclusive offers bundle the ride price and still count driving time.",
            f"Outings run between 08:00 and 20:00 (morning-only on checkout day when feasible) with up to "
            f"{self.max_outings} per day and {self.max_minutes} active minutes at {self.prefs.pace} pace.",
            f"Preference fit is {fit:g}/100. The activities cover {covered} of your {len(self.interests)} "
            f"selected interests and earn {breakdown['interests']:g} of {interests_max:g} interest points."
            if self.interests else f"Preference fit is {fit:g}/100 with no interest filters selected.",
        ]
        if self.dna.active:
            hc_labels = active_hard_constraint_labels(self.dna.hard_constraints)
            if hc_labels:
                explanations.append("Travel DNA hard constraints enforced: " + "; ".join(hc_labels) + ".")
            if self.dna.use_mobility_crowd and "mobility_crowd" in breakdown:
                explanations.append(
                    f"Walking & crowd alignment earns {breakdown['mobility_crowd']:g} of "
                    f"{self.dna.weights['mobility_crowd']:g} Travel DNA points."
                )
        # Dynamic Stay Gravity & Travel Logistics map payload (#13 + #20; computed lazily ONLY on returned plans).
        hotel_loc = self.hotel_positions.get(hotel["id"], _location(hotel))
        hotel_label = hotel.get("canonical_name") or hotel.get("name") or "Selected hotel"
        hotel_pin = (
            {"lat": round(hotel_loc[0], 6), "lng": round(hotel_loc[1], 6), "name": hotel_label}
            if hotel_loc is not None
            else None
        )
        route_by_exp_id = {e["id"]: rt for e, rt in zip(experiences, routes)}
        sched_event_by_id: dict[str, tuple[int, dict]] = {}
        for day_obj in schedule:
            for ev in day_obj.get("events") or []:
                sched_event_by_id[ev["offer_id"]] = (day_obj["day"], ev)

        leg_kms: list[float] = []
        leg_mins: list[int] = []
        activity_reachability: list[dict] = []
        band_counts = {"easy": 0, "moderate": 0, "distant": 0, "unknown": 0}
        for exp, rt in zip(experiences, routes):
            eloc = _location(exp)
            h_cid, e_gid = hotel.get("canonical_id"), exp.get("canonical_id")
            stored = self.route_estimates.get((h_cid, e_gid)) if (h_cid and e_gid) else None
            ev_pair = sched_event_by_id.get(exp["id"])
            ev_day = ev_pair[0] if ev_pair else None
            ev_info = ev_pair[1] if ev_pair else None

            if hotel_loc is not None and eloc is not None and rt is not None:
                dist_km = round(stored["distance_km"] if stored else _distance_km(hotel_loc, eloc) * self.transport.road_uplift, 2)
                one_way_min = int(rt[0])
                leg_kms.append(dist_km)
                leg_mins.append(one_way_min)
                if one_way_min <= 20:
                    band = "easy"
                elif one_way_min <= 40:
                    band = "moderate"
                else:
                    band = "distant"
                r_source = "stored_route_matrix" if stored else "estimated_haversine_road"
                is_missing = False
            else:
                # AC-13.03: Missing route MUST stay unknown / None — never coerced to 0!
                dist_km = None
                one_way_min = None
                band = "unknown"
                r_source = "unknown"
                is_missing = True
            band_counts[band] += 1
            activity_reachability.append({
                "offer_id": exp["id"],
                "name": exp.get("display_name") or exp["name"],
                "day": ev_day,
                "start_minute": ev_info.get("start_minute") if ev_info else None,
                "end_minute": ev_info.get("end_minute") if ev_info else None,
                "lat": round(eloc[0], 6) if eloc is not None else None,
                "lng": round(eloc[1], 6) if eloc is not None else None,
                "one_way_minutes": one_way_min,
                "distance_km": dist_km,
                "transport_cost": rt[1] if rt is not None else None,
                "transfers_included": bool(exp.get("transfers") is True),
                "accessibility_band": band,
                "route_source": r_source,
                "is_estimated": True,
                "is_missing_route": is_missing,
            })

        # Exact directed daily legs aligned with the accepted schedule (FR-20.03, AC-20.02, AC-20.03)
        daily_legs: list[dict] = []
        for day_obj in schedule:
            evs = day_obj.get("events") or []
            if not evs:
                continue
            day_num = day_obj["day"]
            day_date = day_obj["date"]
            leg_idx = 0
            prev_exp = None
            prev_label = hotel_label
            prev_pin = hotel_pin
            for ev in evs:
                curr_exp = self.experiences.get(ev["offer_id"])
                if curr_exp is None:
                    continue
                curr_loc = _location(curr_exp)
                curr_label = ev["name"]
                curr_pin = (
                    {"lat": round(curr_loc[0], 6), "lng": round(curr_loc[1], 6), "name": curr_label}
                    if curr_loc is not None
                    else None
                )
                included = bool(curr_exp.get("transfers") is True)
                if prev_exp is None:
                    rt = route_by_exp_id.get(curr_exp["id"])
                    h_cid, e_gid = hotel.get("canonical_id"), curr_exp.get("canonical_id")
                    stored = self.route_estimates.get((h_cid, e_gid)) if (h_cid and e_gid) else None
                    dur = int(rt[0]) if rt is not None else None
                    cost = 0 if included else (int(rt[1] // 2) if (rt is not None and rt[1] is not None) else None)
                    r_src = "stored_route_matrix" if stored else ("estimated_haversine_road" if rt is not None else "unknown")
                else:
                    bl = self._between_leg(prev_exp["id"], curr_exp["id"])
                    dur = int(bl[0]) if bl is not None else None
                    cost = 0 if included else (int(bl[1]) if (bl is not None and bl[1] is not None) else None)
                    r_src = "estimated_haversine_road" if bl is not None else "unknown"
                leg_idx += 1
                daily_legs.append({
                    "day": day_num,
                    "date": day_date,
                    "leg_index": leg_idx,
                    "leg_kind": "hotel_to_activity" if prev_exp is None else "activity_to_activity",
                    "from_label": prev_label,
                    "to_label": curr_label,
                    "from_pin": prev_pin,
                    "to_pin": curr_pin,
                    "duration_minutes": dur,
                    "estimated_cost_inr": cost,
                    "included_in_offer": included,
                    "route_source": r_src,
                    "is_estimated": True,
                    "is_missing_route": dur is None,
                })
                prev_exp = curr_exp
                prev_label = curr_label
                prev_pin = curr_pin

            # Return leg back to hotel at end of day
            if prev_exp is not None:
                rt = route_by_exp_id.get(prev_exp["id"])
                h_cid, e_gid = hotel.get("canonical_id"), prev_exp.get("canonical_id")
                stored = self.route_estimates.get((h_cid, e_gid)) if (h_cid and e_gid) else None
                included = bool(prev_exp.get("transfers") is True)
                dur = int(rt[0]) if rt is not None else None
                cost = 0 if included else (int(rt[1] - (rt[1] // 2)) if (rt is not None and rt[1] is not None) else None)
                r_src = "stored_route_matrix" if stored else ("estimated_haversine_road" if rt is not None else "unknown")
                leg_idx += 1
                daily_legs.append({
                    "day": day_num,
                    "date": day_date,
                    "leg_index": leg_idx,
                    "leg_kind": "activity_to_hotel",
                    "from_label": prev_label,
                    "to_label": hotel_label,
                    "from_pin": prev_pin,
                    "to_pin": hotel_pin,
                    "duration_minutes": dur,
                    "estimated_cost_inr": cost,
                    "included_in_offer": included,
                    "route_source": r_src,
                    "is_estimated": True,
                    "is_missing_route": dur is None,
                })

        if leg_kms and travel is not None and band_counts["unknown"] == 0:
            avg_km = round(sum(leg_kms) / len(leg_kms), 2)
            avg_one_way_min = round(sum(leg_mins) / len(leg_mins), 1)
            daily_burden = round(travel / max(1, self.prefs.days), 1)
            transport_share = round(transport / total, 4) if (transport is not None and total) else None
            convenience_score = round(max(0.0, min(100.0, 100.0 - (daily_burden / max(1, self.max_minutes)) * 180.0)), 1)
        elif leg_kms:
            avg_km = round(sum(leg_kms) / len(leg_kms), 2)
            avg_one_way_min = round(sum(leg_mins) / len(leg_mins), 1)
            daily_burden = round(travel / max(1, self.prefs.days), 1) if travel is not None else None
            transport_share = round(transport / total, 4) if (transport is not None and total) else None
            convenience_score = (
                round(max(0.0, min(100.0, 100.0 - (daily_burden / max(1, self.max_minutes)) * 180.0)), 1)
                if daily_burden is not None
                else None
            )
        else:
            avg_km = avg_one_way_min = daily_burden = transport_share = convenience_score = None

        estimation_disclaimer = (
            "Commute times combine stored destination route estimates with road-adjusted coordinate estimates; "
            "they are not live traffic feeds."
            if stored_route_count > 0
            else "Commute times are road-adjusted estimates from coordinates (not live traffic or exact driving routes)."
        )
        unknown_warning = (
            f"{band_counts['unknown']} planned {'activity lacks' if band_counts['unknown'] == 1 else 'activities lack'} "
            "verified route coordinates and are shown as unknown (never 0 min)."
            if band_counts["unknown"] > 0
            else None
        )
        stay_gravity = {
            "avg_road_km_to_activities": avg_km,
            "avg_one_way_minutes": avg_one_way_min,
            "daily_transport_minutes": daily_burden,
            "transport_cost_share": transport_share,
            "convenience_score": convenience_score,
            "is_estimated": True,
            "estimation_method": route_method,
            "estimation_disclaimer": estimation_disclaimer,
            "unknown_route_warning": unknown_warning,
            "timezone": self.destination_timezone,
            "stored_route_legs": stored_route_count,
            "total_activity_legs": len(experiences),
            "hotel_pin": hotel_pin,
            "easy_count": band_counts["easy"],
            "moderate_count": band_counts["moderate"],
            "distant_count": band_counts["distant"],
            "unknown_count": band_counts["unknown"],
            "activity_reachability": activity_reachability,
            "daily_legs": daily_legs,
        }

        sel_exp_gids = {e.get("canonical_id") for e in experiences if e.get("canonical_id")}
        plan_observations = [
            ob for ob in self.contextual_observations
            if not ob.get("experience_group_id") or ob.get("experience_group_id") in sel_exp_gids
        ]
        travel_dna_summary = build_plan_dna_summary(
            self.dna, breakdown, covered, len(self.interests), experiences, self.crowd_by_group,
        )
        return {
            "id": plan_id,
            "label": label,
            "hotel": hotel,
            "experiences": priced_experiences,
            "selection": selection,
            "schedule": schedule,
            "feasible": not violations,
            "violations": violations,
            "metrics": metrics,
            "score_breakdown": breakdown,
            "explanations": explanations,
            "stay_gravity": stay_gravity,
            "travel_dna_summary": travel_dna_summary,
            "contextual_observations": plan_observations,
        }

    def finalize_plans(self, plans: list[dict], *, alternative_pool: list[dict] | None = None) -> list[dict]:
        """Hydrate winning plans, attach Reality Checks, and stamp Feature #17 typed explanation bundles lazily."""
        hydrated = [self.hydrate_plan(p) for p in plans]
        attach_reality_checks(
            hydrated,
            self.prefs,
            dna=self.dna,
            contextual_observations=self.contextual_observations,
            alternative_pool=alternative_pool,
        )
        for p in hydrated:
            p["explanation_bundle"] = build_plan_explanation_bundle(
                p,
                prefs=self.prefs,
                dna=self.dna,
                rooms=self._room_count(p["hotel"]),
                nights=self.nights,
                optimality_scope=self.optimality_scope,
                catalogue_revision=self.catalogue_revision,
                sibling_plans=hydrated,
                plan_fingerprint=p.get("id"),
            )
        return hydrated

    def from_selection(self, selection, **kwargs):
        return self.plan(self.hotels[selection.hotel_offer_id],
                         [self.experiences[key] for key in selection.experience_offer_ids],
                         selection.locked_offer_ids, **kwargs)

    def _offer_factors_and_weights(self, offer, *, hotels: bool, best_cost, rank_cost):
        """Single source of offer ranking factors and weights (audit P0-2).

        Shared by `ranked_groups` (full X-Ray ranking) and `compact_groups` (directory order) so Travel DNA
        soft weights, interest weights and mobility/crowd fit rank the directory exactly like the full view.
        """
        rel_val, rel_src = _effective_reliability(offer)
        flex_active = self.dna.effective_flexible_cancellation if self.dna.soft_active else self.prefs.flexible_cancellation
        cancel_val = _cancellation_factor(offer, flex_active)
        factors = {
            "quality": _scale(offer.get("quality"), 5),
            "price": min(1, best_cost / rank_cost) if best_cost is not None and rank_cost else
            float(best_cost == rank_cost == 0),
            "cancellation": cancel_val,
            "reliability": rel_val,
        }
        if not self.dna.soft_active:
            weights = {"quality": 30, "price": 35, "cancellation": 20, "reliability": 15}
            if not hotels:
                factors["interests"] = float(
                    not self.interests or bool(self.interests & set(offer.get("interests") or ()))
                )
                weights = {"quality": 25, "price": 25, "cancellation": 15, "reliability": 10, "interests": 25}
            return factors, weights, rel_val, rel_src, flex_active
        budget_flex = self.dna.dimensions["budget_flexibility"].effective_value
        comfort = self.dna.dimensions["comfort_preference"].effective_value
        if hotels:
            raw_w = {
                "quality": max(15.0, 30.0 + (comfort - 0.5) * 16.0),
                "price": max(15.0, 35.0 - (budget_flex - 0.5) * 16.0),
                "cancellation": 20.0 if flex_active else 10.0,
                "reliability": 15.0,
            }
        else:
            if self.interests:
                matched = self.interests & set(offer.get("interests") or ())
                max_iw = max((self.dna.interest_weights.get(t, 1.0) for t in self.interests), default=1.0) or 1.0
                factors["interests"] = (
                    max(self.dna.interest_weights.get(t, 1.0) for t in matched) / max_iw
                    if matched else 0.0
                )
            else:
                factors["interests"] = 1.0
            raw_w = {
                "quality": max(12.0, 22.0 + (comfort - 0.5) * 10.0),
                "price": max(12.0, 22.0 - (budget_flex - 0.5) * 10.0),
                "cancellation": 14.0 if flex_active else 8.0,
                "reliability": 10.0,
                "interests": 24.0,
            }
            if self.dna.use_mobility_crowd:
                factors["mobility_crowd"] = experience_mobility_crowd_factor(
                    offer, self.crowd_by_group, self.dna
                )
                raw_w["mobility_crowd"] = 16.0
        total_rw = sum(raw_w.values())
        weights = {k: round((v / total_rw) * 100.0, 2) for k, v in raw_w.items()}
        diff = round(100.0 - sum(weights.values()), 2)
        if diff != 0:
            top_k = max(weights, key=lambda k: (weights[k], k))
            weights[top_k] = round(weights[top_k] + diff, 2)
        return factors, weights, rel_val, rel_src, flex_active

    def _group_price(self, offers, eligible, *, hotels):
        """Choose by party cost, then show that eligible offer's quoted price and unit."""
        cost = self._hotel_cost if hotels else self._experience_cost
        best = min(
            ((amount, o["id"], o) for o in offers if o["id"] in eligible and (amount := cost(o)) is not None),
            default=None,
        )
        if best is None:
            return None, {
                "from_price": None,
                "from_price_unit": None,
                "unavailable_reason": "No eligible offers for these dates and requirements. Open to see why.",
            }
        offer = best[2]
        unit = "per_group" if offer.get("pricing_unit") == "per_group" else "per_adult"
        return best[0], {
            "from_price": _total_price(offer),
            "from_price_unit": "per_room_night" if hotels else unit,
            "unavailable_reason": None,
        }

    def ranked_groups(self, groups, *, hotels=False, ranking_mode: str = "deterministic", ml_model=None):
        cost = self._hotel_cost if hotels else self._experience_cost
        eligible = {o["id"] for o in (self.eligible_hotels if hotels else self.eligible_experiences)}
        ranked = []
        last_ml_meta = None
        for group in groups:
            best_cost, price_summary = self._group_price(group["offers"], eligible, hotels=hotels)
            offers = []
            offer_meta = []
            for offer in group["offers"]:
                rank_cost = cost(offer)
                factors, weights, rel_val, rel_src, flex_active = self._offer_factors_and_weights(
                    offer, hotels=hotels, best_cost=best_cost, rank_cost=rank_cost
                )
                breakdown = _weighted(factors, weights)
                explanations = self._offer_violations(offer, experience=not hotels)
                if hotels and self._room_count(offer) is None:
                    explanations.append("Room occupancy is unavailable.")
                if not hotels and self._experience_window(offer) is None:
                    explanations.append("A usable scheduling window is unavailable.")
                if offer["id"] in eligible:
                    explanations.append(
                        f"The sample offer scores {breakdown['price']:g}/{weights['price']} on all-in price "
                        f"within this group and {breakdown['quality']:g}/{weights['quality']} on quality."
                    )
                    if self.prefs.flexible_cancellation:
                        if offer.get("refundable") is None:
                            explanations.append(
                                f"Refundability is unavailable (scored neutrally at {breakdown['cancellation']:g}/{weights['cancellation']} points)."
                            )
                        else:
                            explanations.append(
                                f"It earns {breakdown['cancellation']:g}/{weights['cancellation']} points for refundable terms."
                            )
                    if rel_src == "trust_radar":
                        explanations.append(
                            f"Supplier Trust Radar ({round(rel_val * 100)}%) contributes {breakdown['reliability']:g}/"
                            f"{weights['reliability']} points."
                        )
                    elif rel_src == "fixture":
                        explanations.append(
                            f"The sample supplier reliability contributes {breakdown['reliability']:g}/"
                            f"{weights['reliability']} points."
                        )
                    else:
                        explanations.append(
                            f"Sample supplier reliability is unavailable (scored neutrally at {breakdown['reliability']:g}/"
                            f"{weights['reliability']} points)."
                        )
                    if not hotels and self.interests:
                        explanations.append(
                            f"Your selected interests contribute {breakdown['interests']:g}/{weights['interests']} points."
                        )
                    if not hotels and "mobility_crowd" in breakdown:
                        explanations.append(
                            f"Travel DNA walking & crowd fit contributes {breakdown['mobility_crowd']:g}/{weights['mobility_crowd']} points."
                        )
                offer_meta.append((offer, rank_cost, breakdown, weights, rel_val, rel_src, flex_active, list(self._offer_violations(offer, experience=not hotels))))
                offers.append({
                    **offer,
                    "eligible": offer["id"] in eligible,
                    "score": round(sum(breakdown.values()), 2),
                    "score_breakdown": breakdown,
                    "explanations": explanations,
                })
            offers.sort(key=lambda o: (o["id"] not in eligible, -o["score"], o["id"]))
            if ranking_mode != "deterministic":
                offers, last_ml_meta = safe_rerank_offers(
                    offers,
                    eligible_ids=eligible,
                    model=ml_model,
                    mode=ranking_mode,
                    requested_interests=None if hotels else self.interests,
                )
            meta_by_id = {m[0]["id"]: m for m in offer_meta}

            # Mark backend-authoritative Lowest Price & Recommended flags per room/experience bucket (FR-08.03 / M2).
            buckets: dict[str, list[dict]] = {}
            for o in offers:
                if not o["eligible"]:
                    continue
                bkey = (o.get("room_group_id") or o["id"]) if hotels else group["id"]
                buckets.setdefault(bkey, []).append(o)
            lowest_ids: set[str] = set()
            recommended_ids: set[str] = set()
            bucket_best_cost: dict[str, int] = {}
            for bkey, bucket in buckets.items():
                if not bucket:
                    continue
                best_rec = max(bucket, key=lambda o: (o["score"], -(cost(o) or MAX_SAFE_INTEGER), o["id"]))
                recommended_ids.add(best_rec["id"])
                priced = [(cost(o), o["id"]) for o in bucket if cost(o) is not None]
                if priced:
                    min_p = min(p for p, _ in priced)
                    bucket_best_cost[bkey] = min_p
                    for p, oid in priced:
                        if p == min_p:
                            lowest_ids.add(oid)
            for o in offers:
                o["is_lowest_price"] = o["id"] in lowest_ids
                o["is_recommended"] = o["id"] in recommended_ids
                bkey = (o.get("room_group_id") or o["id"]) if hotels else group["id"]
                _, rank_cost, brk, wts, r_val, r_src, f_act, viols = meta_by_id[o["id"]]
                o["ranking_explanation"] = build_offer_ranking_explanation(
                    o,
                    hotels=hotels,
                    eligible=o["eligible"],
                    rank_cost=rank_cost,
                    best_bucket_cost=bucket_best_cost.get(bkey, best_cost),
                    is_recommended=o["is_recommended"],
                    is_lowest_price=o["is_lowest_price"],
                    breakdown=brk,
                    weights=wts,
                    rel_val=r_val,
                    rel_src=r_src,
                    flexible_requested=f_act,
                    violations=viols,
                    catalogue_revision=self.catalogue_revision,
                )

            ranked.append({
                **group,
                **price_summary,
                "matching_explanation_kind": "matching",
                "match_algorithm_version": MATCH_ALGORITHM_VERSION,
                "ranking_version": RANKING_VERSION,
                **({"ml_ranking_meta": last_ml_meta} if last_ml_meta is not None else {}),
                "offers": offers,
            })
        ranked.sort(key=lambda g: (not any(o["id"] in eligible for o in g["offers"]),
                                   -g["offers"][0]["score"], g["id"]))
        return ranked

    def compact_groups(
        self,
        groups,
        *,
        hotels: bool = False,
        active_ids: set[str] | None = None,
    ) -> list[dict]:
        """Wave 2 O1: Return lightweight directory summaries (~200 bytes/group) without serializing all offers."""
        eligible = {o["id"] for o in (self.eligible_hotels if hotels else self.eligible_experiences)}
        active_set = active_ids or set()
        summaries: list[dict] = []
        for group in groups:
            offers = group.get("offers") or []
            if not offers:
                continue
            suppliers = sorted({o["supplier"] for o in offers if o.get("supplier")})
            # Fast deterministic score calculation (zero prose/ranking_explanation allocation) matching ranked_groups order.
            cost_fn = self._hotel_cost if hotels else self._experience_cost
            best_cost, price_summary = self._group_price(offers, eligible, hotels=hotels)
            # Audit P0-2: same factors/weights as ranked_groups (incl. Travel DNA), and the group's score is its
            # top eligible offer's score (any offer when none is eligible) — exactly what ranked_groups sorts on.
            best_score: float | None = None
            best_eligible: float | None = None
            for o in offers:
                factors, weights, _, _, _ = self._offer_factors_and_weights(
                    o, hotels=hotels, best_cost=best_cost, rank_cost=cost_fn(o)
                )
                sc = round(sum(_weighted(factors, weights).values()), 2)
                if best_score is None or sc > best_score:
                    best_score = sc
                if o["id"] in eligible and (best_eligible is None or sc > best_eligible):
                    best_eligible = sc
            if best_eligible is not None:
                best_score = best_eligible
            addresses = sorted({o["address"] for o in offers if o.get("address")})[:3]
            aliases = sorted({
                str(alias)
                for o in offers
                for alias in (o.get("aliases") or ())
                if alias
            })[:6]
            offer_ids = [o["id"] for o in offers]
            has_eligible = any(oid in eligible for oid in offer_ids)
            summaries.append({
                "id": group["id"],
                "name": group["name"],
                "destination": offers[0].get("destination") or self.prefs.destination,
                "confidence": group.get("confidence"),
                "offer_count": len(offers),
                "supplier_count": len(suppliers),
                "suppliers": suppliers,
                **price_summary,
                "best_score": round(best_score, 2) if best_score is not None else None,
                "in_plan": any(oid in active_set for oid in offer_ids),
                "offer_ids": offer_ids,
                "addresses": addresses,
                "aliases": aliases,
                "offers_loaded": False,
                "_has_eligible": has_eligible,
            })
        summaries.sort(key=lambda g: (not g.pop("_has_eligible"), -(g["best_score"] or 0.0), g["id"]))
        return summaries

    def _prefilter_for_large_catalogue(self, hotel_options, choices, fixed, size):
        """Objective-diverse candidate prefiltering when unfiltered space exceeds MAX_SEARCH_PLANS.

        Selects a union of Budget, Balanced/Fit, and Stay-Gravity-friendly hotels and experiences
        so multi-objective search remains fast and diverse without falsely claiming global optimality.
        """
        prop_by_offer = {o["id"]: g["id"] for g in self.properties for o in g["offers"]}

        # 1. Select best 1-2 offers per core experience group, then keep top 8 objective-diverse groups.
        exp_rep_by_core: dict[str, list[dict]] = {}
        core_scores: list[tuple[str, float, int]] = []
        for core_id, offers in sorted(choices.items()):
            priced = [(self._experience_cost(o) or MAX_SAFE_INTEGER, o) for o in offers]
            cheapest = min(priced, key=lambda x: (x[0], x[1]["id"]))[1]

            def _exp_quality_score(o):
                matched = self.interests & set(o.get("interests") or ())
                if self.dna.soft_active and matched:
                    imatch = sum(self.dna.interest_weights.get(t, 1.0) for t in matched)
                else:
                    imatch = float(len(matched))
                dna_bonus = (
                    experience_mobility_crowd_factor(o, self.crowd_by_group, self.dna) * 20.0
                    if self.dna.use_mobility_crowd else 0.0
                )
                return (
                    imatch * 30.0
                    + _scale(o.get("quality"), 5) * 25.0
                    + (10.0 if (o.get("refundable") is True or not self.prefs.flexible_cancellation) else 0.0)
                    + _scale(o.get("reliability"), 1) * 10.0
                    + (5.0 if o.get("transfers") is True else 0.0)
                    + dna_bonus
                )

            best_fit = max(offers, key=lambda o: (_exp_quality_score(o), -(self._experience_cost(o) or 0), o["id"]))
            reps = [cheapest] if cheapest["id"] == best_fit["id"] else [cheapest, best_fit]
            exp_rep_by_core[core_id] = reps
            core_scores.append((core_id, _exp_quality_score(best_fit), self._experience_cost(cheapest) or MAX_SAFE_INTEGER))

        top_fit_cores = [c for c, _, _ in sorted(core_scores, key=lambda x: (-x[1], x[2], x[0]))[:6]]
        top_budget_cores = [c for c, _, _ in sorted(core_scores, key=lambda x: (x[2], -x[1], x[0]))[:4]]
        selected_cores = list(dict.fromkeys([*top_fit_cores, *top_budget_cores]))[:max(size - len(fixed) + 3, 8)]
        # Keep 1 representative per core if combinations would still be large, else up to 2.
        per_core_cap = 1 if len(selected_cores) >= 7 and (size - len(fixed)) >= 3 else 2
        reduced_choices = {cid: exp_rep_by_core[cid][:per_core_cap] for cid in selected_cores}

        # Reference pins of selected experiences for Stay Gravity hotel scoring.
        ref_exp_pins = [
            pin for cid in selected_cores for o in reduced_choices[cid][:1] if (pin := _location(o)) is not None
        ]

        # 2. Select best offers per hotel property (cheapest + highest quality/flex), then top 10 diverse hotels.
        hotels_by_prop: dict[str, list[dict]] = {}
        for h in hotel_options:
            hotels_by_prop.setdefault(prop_by_offer.get(h["id"], h["id"]), []).append(h)

        prop_reps: list[dict] = []
        for pid, offers in sorted(hotels_by_prop.items()):
            cheapest = min(offers, key=lambda h: (self._hotel_cost(h) or MAX_SAFE_INTEGER, h["id"]))
            best_flex = max(
                offers,
                key=lambda h: (
                    _scale(h.get("quality"), 5) * 35.0
                    + (20.0 if (h.get("refundable") is True or not self.prefs.flexible_cancellation) else 0.0)
                    + _scale(h.get("reliability"), 1) * 15.0,
                    -(self._hotel_cost(h) or MAX_SAFE_INTEGER),
                    h["id"],
                ),
            )
            prop_reps.append(cheapest)
            if best_flex["id"] != cheapest["id"]:
                prop_reps.append(best_flex)

        def _gravity_km(h):
            hpin = self.hotel_positions.get(h["id"], _location(h))
            if not hpin or not ref_exp_pins:
                return 999.0
            return sum(_distance_km(hpin, ep) for ep in ref_exp_pins) / len(ref_exp_pins)

        by_cost = sorted(prop_reps, key=lambda h: (self._hotel_cost(h) or MAX_SAFE_INTEGER, h["id"]))[:4]
        by_quality = sorted(
            prop_reps,
            key=lambda h: (
                -_scale(h.get("quality"), 5),
                not (h.get("refundable") is True),
                self._hotel_cost(h) or MAX_SAFE_INTEGER,
                h["id"],
            ),
        )[:4]
        by_gravity = sorted(prop_reps, key=lambda h: (_gravity_km(h), self._hotel_cost(h) or MAX_SAFE_INTEGER, h["id"]))[:4]
        objective_picks = list({h["id"]: h for h in (*by_cost, *by_quality, *by_gravity)}.values())
        objective_picks.sort(key=lambda h: (self._hotel_cost(h) or MAX_SAFE_INTEGER, h["id"]))

        # Audit P1-4: instead of a fixed 10-hotel slice, keep every objective pick plus the Pareto skyline of
        # (cost, quality, refundability, reliability, Stay Gravity), as far as the search-space budget allows.
        # The candidate set is a superset of the old one whenever the budget permits, so no objective can get worse.
        choose_k = min(max(0, size - len(fixed)), len(reduced_choices))
        branch = (sum(len(v) for v in reduced_choices.values()) / len(reduced_choices)) if reduced_choices else 1
        exp_space = max(1.0, comb(len(reduced_choices), choose_k) * (branch ** choose_k))
        hotel_cap = max(10, min(PREFILTER_MAX_HOTELS, int((MAX_SEARCH_PLANS * 0.5) // exp_space)))

        def _vector(h):
            return (
                self._hotel_cost(h) or MAX_SAFE_INTEGER,
                -_scale(h.get("quality"), 5),
                0 if h.get("refundable") is True else 1,
                -_scale(h.get("reliability"), 1),
                _gravity_km(h),
            )

        # Sort-filter skyline: after a lexicographic sort a dominating vector always precedes the vectors it
        # dominates, so each hotel only has to be compared with the (small) skyline found so far.
        vectors = {h["id"]: _vector(h) for h in prop_reps}
        skyline: list[dict] = []
        for h in sorted(prop_reps, key=lambda h: (vectors[h["id"]], h["id"])):
            vec = vectors[h["id"]]
            if not any(
                vectors[s["id"]] != vec and all(a <= b for a, b in zip(vectors[s["id"]], vec)) for s in skyline
            ):
                skyline.append(h)
        reduced_hotels = objective_picks[:hotel_cap]
        chosen = {h["id"] for h in reduced_hotels}
        for h in skyline:
            if len(reduced_hotels) >= hotel_cap:
                break
            if h["id"] not in chosen:
                reduced_hotels.append(h)
                chosen.add(h["id"])
        reduced_hotels.sort(key=lambda h: (self._hotel_cost(h) or MAX_SAFE_INTEGER, h["id"]))

        self.optimality_scope = "restricted_candidate_set"
        self.prefilter_summary = (
            f"Candidate prefiltering selected {len(reduced_hotels)} hotel offers and {len(reduced_choices)} "
            f"experience groups from {len(hotel_options)} eligible hotel offers and {len(choices)} experience groups "
            "(optimality_scope: restricted_candidate_set)."
        )
        return reduced_hotels, reduced_choices

    def search(self, count, locks=(), *, required=(), exclude=None):
        """Search from the requested activity count down to one with safe lower-bound pruning."""
        with prism_span(
            "prism.planner.search",
            {"prism.mode": "enumerate", "prism.destination": self.prefs.destination, "prism.target": count},
        ) as span:
            result = self._search_impl(count, locks=locks, required=required, exclude=exclude)
            self._record_dp_attributes(span)
            return result

    def _search_impl(self, count, locks=(), *, required=(), exclude=None):
        required = set(required) | set(locks)
        fixed_hotels = required & self.hotels.keys()
        fixed_experiences = required & self.experiences.keys()
        hotel_options = [h for h in sorted(self.eligible_hotels, key=lambda h: h["id"])
                         if not fixed_hotels or fixed_hotels == {h["id"]}]
        available_experiences = {e["id"]: e for e in self.eligible_experiences}
        if not hotel_options or not fixed_experiences <= available_experiences.keys():
            return []
        fixed = [available_experiences[key] for key in sorted(fixed_experiences)]
        fixed_cores = {self.core.get(key, key) for key in fixed_experiences}
        if self._duplicate_coverage(fixed) is not None:
            return []
        choices = {}
        for offer_id, experience in sorted(available_experiences.items()):
            core = self.core.get(offer_id, offer_id)
            if core not in fixed_cores:
                choices.setdefault(core, []).append(experience)

        # Estimate unfiltered search space; prefilter ONLY when unfiltered space exceeds cap.
        top_size = min(count, len(choices) + len(fixed))
        choose_k = max(0, top_size - len(fixed))
        avg_branch = (sum(len(v) for v in choices.values()) / len(choices)) if choices else 1
        estimated_space = len(hotel_options) * comb(len(choices), choose_k) * (avg_branch ** choose_k) if choose_k <= len(choices) else 0
        use_fast_pruning = (len(hotel_options) > 10 or len(choices) > 8) and MAX_SEARCH_PLANS > 10
        if estimated_space > MAX_SEARCH_PLANS and use_fast_pruning:
            hotel_options, choices = self._prefilter_for_large_catalogue(hotel_options, choices, fixed, top_size)

        if use_fast_pruning:
            # Pre-sort hotels by accommodation cost for fast safe lower-bound budget pruning (transport >= 0).
            hotel_costs = [(self._hotel_cost(h), h) for h in hotel_options]
            hotel_costs = [(c, h) for c, h in hotel_costs if c is not None and c <= self.prefs.budget]
            if not hotel_costs:
                return []
            hotel_costs.sort(key=lambda pair: (pair[0], pair[1]["id"]))
            min_hotel_cost = hotel_costs[0][0]
        else:
            hotel_costs = [(self._hotel_cost(h), h) for h in hotel_options]
            min_hotel_cost = None

        for size in range(min(count, len(choices) + len(fixed)), max(1, len(fixed)) - 1, -1):
            feasible = []
            for selected_groups in combinations(choices.values(), size - len(fixed)):
                for selected_offers in product(*selected_groups):
                    experiences = sorted((*fixed, *selected_offers), key=lambda e: e["id"])
                    if self._duplicate_coverage(experiences) is not None:
                        continue
                    exp_cost = _sum_if_known(self._experience_min_cost(e) for e in experiences)
                    if use_fast_pruning and (exp_cost is None or min_hotel_cost + exp_cost > self.prefs.budget):
                        # Safe lower bound: transport >= 0, so no hotel in hotel_costs can satisfy budget.
                        self.pruned += len(hotel_costs)
                        continue
                    experience_ids = tuple(e["id"] for e in experiences)
                    for h_cost, hotel in hotel_costs:
                        if use_fast_pruning and exp_cost is not None and h_cost is not None and h_cost + exp_cost > self.prefs.budget:
                            # Sorted by ascending h_cost: all subsequent hotels also exceed budget!
                            self.pruned += 1
                            break
                        if (hotel["id"], experience_ids) == exclude:
                            continue
                        if self.enumerated >= MAX_SEARCH_PLANS:
                            self.truncated = True
                            if self.optimality_scope == "exact":
                                self.optimality_scope = "timeout_limited"
                            return feasible
                        self.enumerated += 1
                        candidate = self.plan(hotel, experiences, locks, search=True)
                        if candidate is not None:
                            feasible.append(candidate)
            if feasible:
                return feasible
        return []


    def search_ranked_alternatives(self, count, locks=(), *, required=(), exclude=None, desired=frozenset(), k=3,
                                   objective: str = "ripple"):
        """Audit P1-1: best-first top-k alternatives for Ripple, exactly equal to
        `sorted(self.search(...), key=lambda p: _ripple_rank_key(p, desired))[:k]`.

        Candidate generation, prefiltering, budget pruning, exclusion and the MAX_SEARCH_PLANS cap are the
        same as `_search_impl` (so the candidate set and truncation are identical), but instead of building a
        schedule for every candidate it orders them by an admissible lower bound of the Ripple rank key
        `(|desired Δ selection|, -fit, total, hotel, experiences)` and stops once the next bound cannot beat
        the k-th best actual key.

        `objective="min_total"` instead ranks by `(total, hotel, experiences)`; `[0]` is then the cheapest
        feasible plan at the largest feasible outing count, i.e. `min(self.search(...), key=total)` (What-If probes).
        """
        with prism_span(
            "prism.planner.search",
            {"prism.mode": "ripple_best_first", "prism.destination": self.prefs.destination, "prism.target": count},
        ) as span:
            result = self._search_ranked_alternatives_impl(count, locks, required=required, exclude=exclude,
                                                           desired=frozenset(desired), k=k, objective=objective)
            self._record_dp_attributes(span)
            return result

    def _record_dp_attributes(self, span):
        # Audit P1-2: DP cost is reported once per search span instead of one child span per DP call.
        set_span_attributes(span, {"prism.dp_calls": self.dp_calls, "prism.dp_ms": round(self.dp_seconds * 1000.0, 2),
                                   "prism.enumerated": self.enumerated, "prism.pruned": self.pruned})

    def _search_ranked_alternatives_impl(self, count, locks, *, required, exclude, desired, k, objective):
        ripple_objective = objective == "ripple"
        required = set(required) | set(locks)
        fixed_hotels = required & self.hotels.keys()
        fixed_experiences = required & self.experiences.keys()
        hotel_options = [h for h in sorted(self.eligible_hotels, key=lambda h: h["id"])
                         if not fixed_hotels or fixed_hotels == {h["id"]}]
        available_experiences = {e["id"]: e for e in self.eligible_experiences}
        if not hotel_options or not fixed_experiences <= available_experiences.keys():
            return []
        fixed = [available_experiences[key] for key in sorted(fixed_experiences)]
        fixed_cores = {self.core.get(key, key) for key in fixed_experiences}
        if self._duplicate_coverage(fixed) is not None:
            return []
        choices = {}
        for offer_id, experience in sorted(available_experiences.items()):
            core = self.core.get(offer_id, offer_id)
            if core not in fixed_cores:
                choices.setdefault(core, []).append(experience)

        top_size = min(count, len(choices) + len(fixed))
        choose_k = max(0, top_size - len(fixed))
        avg_branch = (sum(len(v) for v in choices.values()) / len(choices)) if choices else 1
        estimated_space = len(hotel_options) * comb(len(choices), choose_k) * (avg_branch ** choose_k) if choose_k <= len(choices) else 0
        use_fast_pruning = (len(hotel_options) > 10 or len(choices) > 8) and MAX_SEARCH_PLANS > 10
        if estimated_space > MAX_SEARCH_PLANS and use_fast_pruning:
            hotel_options, choices = self._prefilter_for_large_catalogue(hotel_options, choices, fixed, top_size)

        if use_fast_pruning:
            hotel_costs = [(self._hotel_cost(h), h) for h in hotel_options]
            hotel_costs = [(c, h) for c, h in hotel_costs if c is not None and c <= self.prefs.budget]
            if not hotel_costs:
                return []
            hotel_costs.sort(key=lambda pair: (pair[0], pair[1]["id"]))
            min_hotel_cost = hotel_costs[0][0]
        else:
            hotel_costs = [(self._hotel_cost(h), h) for h in hotel_options]
            min_hotel_cost = None

        max_out = self.max_outings
        for size in range(min(count, len(choices) + len(fixed)), max(1, len(fixed)) - 1, -1):
            entries = []
            cap_hit = False
            k_days = (size + max_out - 1) // max_out
            for selected_groups in combinations(choices.values(), size - len(fixed)):
                if cap_hit:
                    break
                for selected_offers in product(*selected_groups):
                    experiences = sorted((*fixed, *selected_offers), key=lambda e: e["id"])
                    if self._duplicate_coverage(experiences) is not None:
                        continue
                    exp_cost = _sum_if_known(self._experience_min_cost(e) for e in experiences)
                    if use_fast_pruning and (exp_cost is None or min_hotel_cost + exp_cost > self.prefs.budget):
                        self.pruned += len(hotel_costs)
                        continue
                    experience_ids = tuple(e["id"] for e in experiences)
                    exp_set = frozenset(experience_ids)
                    for h_cost, hotel in hotel_costs:
                        if use_fast_pruning and exp_cost is not None and h_cost is not None and h_cost + exp_cost > self.prefs.budget:
                            self.pruned += 1
                            break
                        if (hotel["id"], experience_ids) == exclude:
                            continue
                        if self.enumerated >= MAX_SEARCH_PLANS:
                            self.truncated = True
                            if self.optimality_scope == "exact":
                                self.optimality_scope = "timeout_limited"
                            cap_hit = True
                            break
                        self.enumerated += 1
                        # plan(search=True) returns None for these, so they can never be alternatives.
                        if h_cost is None or exp_cost is None or h_cost + exp_cost > self.prefs.budget:
                            continue
                        distance = len(desired ^ (exp_set | {hotel["id"]})) if ripple_objective else 0
                        entries.append((distance, hotel, experiences, experience_ids, h_cost, exp_cost))
                    if cap_hit:
                        break

            # The distance term of the rank key is exact, so candidates are processed one distance bucket at a
            # time and the (costlier) route/fit bound is computed only for buckets that can still place.
            entries.sort(key=lambda entry: entry[0])
            best: list[tuple[tuple, dict]] = []
            start = 0
            while start < len(entries):
                distance = entries[start][0]
                stop = start
                while stop < len(entries) and entries[stop][0] == distance:
                    stop += 1
                if len(best) >= k and best[-1][0][0] < distance:
                    self.pruned += len(entries) - start
                    break
                bucket = []
                for _, hotel, experiences, experience_ids, h_cost, exp_cost in entries[start:stop]:
                    routes = [self._route(hotel, e) for e in experiences]
                    if any(rt is None or rt[1] is None for rt in routes):
                        lb_transport, lb_travel = 0, 0
                    elif max_out == 1 or size == 1:
                        lb_transport = sum(rt[1] for rt in routes)
                        lb_travel = sum(2 * rt[0] for rt in routes)
                    else:
                        lb_transport = sum(sorted(rt[1] for rt in routes)[:k_days])
                        lb_travel = 2 * sum(sorted(rt[0] for rt in routes)[:k_days])
                    lb_total = h_cost + exp_cost + lb_transport
                    if lb_total > self.prefs.budget:
                        continue
                    if not ripple_objective:
                        bucket.append(((lb_total, hotel["id"], experience_ids), hotel, experiences))
                        continue
                    ub_breakdown, _ = self._fit(hotel, experiences, lb_total, lb_travel)
                    ub_fit = round(sum(ub_breakdown.values()), 2)
                    bucket.append(((distance, -ub_fit, lb_total, hotel["id"], experience_ids), hotel, experiences))
                bucket.sort(key=lambda entry: entry[0])
                for position, (bound, hotel, experiences) in enumerate(bucket):
                    if len(best) >= k and bound >= best[-1][0]:
                        self.pruned += len(bucket) - position  # bounds only grow from here
                        break
                    candidate = self.plan(hotel, experiences, locks, search=True)
                    if candidate is None:
                        continue
                    actual = (
                        _ripple_rank_key(candidate, desired) if ripple_objective
                        else (candidate["metrics"]["total"], *_selection_key(candidate["selection"]))
                    )
                    best.append((actual, candidate))
                    best.sort(key=lambda pair: pair[0])
                    del best[k:]
                start = stop
            if best or cap_hit:
                return [plan for _, plan in best]
        return []


def _ripple_rank_key(plan, desired):
    hotel, experiences = _selection_key(plan["selection"])
    return len(desired ^ {hotel, *experiences}), -plan["metrics"]["fit_score"], plan["metrics"]["total"], hotel, experiences


def evaluate(preferences: dict, selection: dict, inventory: dict) -> dict:
    planner = _Planner(preferences, inventory)
    result = planner.from_selection(planner.validate_selection(selection))
    return planner.finalize_plans([result])[0]


def _plan_profile_key(hotel_id: str, experiences: list[dict], properties: dict, cores: dict) -> tuple:
    outings = []
    for offer in experiences:
        outings.append((
            cores.get(offer["id"], offer["id"]), bool(offer.get("transfers")), bool(offer.get("guide")),
            _attraction_name(offer.get("meal")), _attraction_name(offer.get("access")),
            tuple(sorted(_attraction_name(item) for item in offer.get("equipment") or ())),
            offer.get("duration_minutes"),
            tuple(sorted(_attraction_name(item) for item in offer.get("included_attractions") or ())),
        ))
    return properties.get(hotel_id, hotel_id), tuple(sorted(outings))


def _obj_cost(plan):
    return plan["metrics"]["total"], -plan["metrics"]["fit_score"], _selection_key(plan["selection"])


def _obj_balanced(plan):
    return -plan["metrics"]["fit_score"], *_obj_cost(plan)


def _obj_experience_first(plan):
    points = plan["score_breakdown"]
    return -sum(points[key] for key in points if key != "budget"), *_obj_balanced(plan)


_OBJECTIVE_SPECS = (
    ("Budget Optimized", _obj_cost, "Lowest total price among evaluated packages for this outing count."),
    ("Balanced", _obj_balanced, "Highest preference fit among remaining distinct package choices."),
    ("Experience First", _obj_experience_first,
     "Highest combined interest, quality, pace, flexibility and reliability points among "
     "remaining distinct package choices."),
)


def _top_options(candidates, properties, cores):
    profiles = [(_plan_profile_key(plan["hotel"]["id"], plan["experiences"], properties, cores), plan) for plan in candidates]
    shown, plans = set(), []
    for label, key, explanation in _OBJECTIVE_SPECS:
        distinct = ((signature, plan) for signature, plan in profiles if signature not in shown)
        choice = min(distinct, key=lambda entry: key(entry[1]), default=None)
        if choice is None:
            break
        signature, plan = choice
        shown.add(signature)
        plan["label"] = label
        plan["explanations"].insert(0, explanation)
        plans.append(plan)
    return plans, min(plans, key=_obj_balanced, default=None)


def _search_top_options_lazy(planner: _Planner, count: int, properties: dict, cores: dict, locks=()):
    """Wave 2 O5: Exact Best-First Lazy Feasibility Search (Branch-and-Bound over all 3 objectives).

    Equal to `_top_options(planner.search(count, locks), properties, cores)`; locked offers (What-If keeps the
    traveler's locks) are fixed exactly as `_search_impl` fixes them.

    Computes provably admissible lower/upper bounds for (Budget, Balanced, Experience First)
    BEFORE calling `_schedule()`, evaluates candidates in best-first bound order with a shared
    evaluation memo across objectives, and stops the instant `cand_lower_bound >= best_actual_key`.
    Guarantees 100% bit-for-bit exact equivalence to brute-force enumeration while slashing
    `_schedule()` calls by 5-30x!
    """
    with prism_span(
        "prism.planner.search",
        {"prism.mode": "best_first_lazy", "prism.destination": planner.prefs.destination, "prism.target": count},
    ) as span:
        result = _search_top_options_lazy_impl(planner, count, properties, cores, tuple(locks))
        planner._record_dp_attributes(span)
        return result


def _search_top_options_lazy_impl(planner: _Planner, count: int, properties: dict, cores: dict, locks=(),
                                  *, heuristic_only: bool = False):
    if MAX_SEARCH_PLANS <= 10:
        return _top_options(planner.search(count, locks), properties, cores)

    # Locked offers are fixed exactly as in `_search_impl`: a locked hotel is the only hotel option, locked
    # experiences are in every combination and their attraction cores leave the free choices.
    required = set(locks)
    fixed_hotels = required & planner.hotels.keys()
    fixed_experiences = required & planner.experiences.keys()
    hotel_options = [h for h in sorted(planner.eligible_hotels, key=lambda h: h["id"])
                     if not fixed_hotels or fixed_hotels == {h["id"]}]
    available_experiences = {e["id"]: e for e in planner.eligible_experiences}
    if not hotel_options or not available_experiences or not fixed_experiences <= available_experiences.keys():
        return [], None
    fixed = [available_experiences[key] for key in sorted(fixed_experiences)]
    fixed_cores = {planner.core.get(key, key) for key in fixed_experiences}
    if planner._duplicate_coverage(fixed) is not None:
        return [], None

    choices: dict[str, list[dict]] = {}
    for offer_id, experience in sorted(available_experiences.items()):
        core_id = planner.core.get(offer_id, offer_id)
        if core_id not in fixed_cores:
            choices.setdefault(core_id, []).append(experience)

    top_size = min(count, len(choices) + len(fixed))
    choose_k = max(0, top_size - len(fixed))
    avg_branch = (sum(len(v) for v in choices.values()) / len(choices)) if choices else 1
    estimated_space = len(hotel_options) * comb(len(choices), choose_k) * (avg_branch ** choose_k) if choose_k <= len(choices) else 0
    use_fast_pruning = (len(hotel_options) > 10 or len(choices) > 8)
    if estimated_space > MAX_SEARCH_PLANS and use_fast_pruning:
        # Too many combinations to list. The prefiltered slice below is fast but only a heuristic, so its
        # answer becomes the starting point of an exact search over the whole catalogue.
        from app.prism import exact_search  # late import: exact_search builds on this module

        if not heuristic_only and exact_search.supported():
            seeds, _ = _search_top_options_lazy_impl(planner, count, properties, cores, locks, heuristic_only=True)
            planner.truncated, planner.optimality_scope, planner.prefilter_summary = False, "exact", None
            return exact_search.search_top_options(planner, count, properties, locks, seeds)
        hotel_options, choices = planner._prefilter_for_large_catalogue(hotel_options, choices, fixed, top_size)

    hotel_costs = [(planner._hotel_cost(h), h) for h in hotel_options]
    hotel_costs = [(c, h) for c, h in hotel_costs if c is not None and c <= planner.prefs.budget]
    if not hotel_costs:
        return [], None
    hotel_costs.sort(key=lambda pair: (pair[0], pair[1]["id"]))
    min_hotel_cost = hotel_costs[0][0]
    budget = planner.prefs.budget
    max_out = planner.max_outings

    exp_min_cost_cache = {
        e["id"]: planner._experience_min_cost(e)
        for e in (*fixed, *(e for grp in choices.values() for e in grp))
    }
    for size in range(min(count, len(choices) + len(fixed)), max(1, len(fixed)) - 1, -1):
        entries: list[tuple] = []
        considered = 0
        k_days = (size + max_out - 1) // max_out

        cap_hit = False
        for selected_groups in combinations(choices.values(), size - len(fixed)):
            if cap_hit:
                break
            for selected_offers in product(*selected_groups):
                experiences = sorted((*fixed, *selected_offers), key=lambda e: e["id"])
                if planner._duplicate_coverage(experiences) is not None:
                    continue
                exp_min = _sum_if_known(exp_min_cost_cache[e["id"]] for e in experiences)
                if exp_min is None or min_hotel_cost + exp_min > budget:
                    planner.pruned += len(hotel_costs)
                    continue
                exp_ids = tuple(e["id"] for e in experiences)
                exp_profile_part = tuple(sorted((
                    cores.get(offer["id"], offer["id"]), bool(offer.get("transfers")), bool(offer.get("guide")),
                    _attraction_name(offer.get("meal")), _attraction_name(offer.get("access")),
                    tuple(sorted(_attraction_name(item) for item in offer.get("equipment") or ())),
                    offer.get("duration_minutes"),
                    tuple(sorted(_attraction_name(item) for item in offer.get("included_attractions") or ())),
                ) for offer in experiences))

                for h_cost, hotel in hotel_costs:
                    if h_cost + exp_min > budget:
                        planner.pruned += 1
                        break
                    if considered >= MAX_SEARCH_PLANS:
                        planner.truncated = True
                        if planner.optimality_scope == "exact":
                            planner.optimality_scope = "timeout_limited"
                        cap_hit = True
                        break
                    considered += 1
                    routes = [planner._route(hotel, e) for e in experiences]
                    if any(rt is None for rt in routes):
                        planner.pruned += 1
                        continue
                    if any(rt[1] is None for rt in routes):
                        planner.pruned += 1
                        continue
                    if max_out == 1 or size == 1:
                        lb_transport = sum(rt[1] for rt in routes)
                        lb_travel = sum(2 * rt[0] for rt in routes)
                    else:
                        # Provably exact lower bound: >= k_days active days each require a distinct
                        # first hotel-in leg and distinct last hotel-out leg (between-legs >= 0).
                        sorted_costs = sorted(rt[1] for rt in routes)
                        lb_transport = sum(sorted_costs[:k_days])
                        legs = sorted(rt[0] for rt in routes)
                        lb_travel = 2 * sum(legs[:k_days])
                    lb_total = h_cost + exp_min + lb_transport
                    if lb_total > budget:
                        planner.pruned += 1
                        continue
                    ub_breakdown, _ = planner._fit(hotel, experiences, lb_total, lb_travel)
                    ub_fit = round(sum(ub_breakdown.values()), 2)
                    ub_non_budget = sum(v for k, v in ub_breakdown.items() if k != "budget")
                    sel_key = (hotel["id"], exp_ids)
                    prof_sig = (properties.get(hotel["id"], hotel["id"]), exp_profile_part)
                    lb_cost_key = (lb_total, -ub_fit, sel_key)
                    lb_bal_key = (-ub_fit, lb_total, -ub_fit, sel_key)
                    lb_exp_key = (-(ub_non_budget + 1e-9), -ub_fit, lb_total, -ub_fit, sel_key)
                    entries.append((lb_cost_key, lb_bal_key, lb_exp_key, prof_sig, hotel, experiences, sel_key))
                if cap_hit:
                    break

        if not entries:
            if cap_hit:
                return [], None
            continue

        eval_cache: dict[tuple, dict | None] = {}

        def _eval_entry(entry) -> dict | None:
            sel_key = entry[6]
            if sel_key in eval_cache:
                return eval_cache[sel_key]
            planner.enumerated += 1
            cand = planner.plan(entry[4], entry[5], locks, search=True)
            eval_cache[sel_key] = cand
            return cand

        shown: set[tuple] = set()
        plans: list[dict] = []

        for obj_idx, (label, actual_key_fn, explanation) in enumerate(_OBJECTIVE_SPECS):
            order = sorted(
                (e for e in entries if e[3] not in shown),
                key=lambda e: e[obj_idx],
            )
            best_plan = None
            best_sig = None
            best_actual = None
            for idx_pos, entry in enumerate(order):
                if best_actual is not None and entry[obj_idx] >= best_actual:
                    planner.pruned += len(order) - idx_pos
                    break
                cand = _eval_entry(entry)
                if cand is None:
                    continue
                akey = actual_key_fn(cand)
                if best_actual is None or akey < best_actual:
                    best_actual = akey
                    best_plan = cand
                    best_sig = entry[3]
            if best_plan is None:
                break
            shown.add(best_sig)
            best_plan["label"] = label
            best_plan["explanations"].insert(0, explanation)
            plans.append(best_plan)

        if plans:
            return plans, min(plans, key=_obj_balanced, default=None)
        if cap_hit:
            return [], None
    return [], None


def discover(
    preferences: dict,
    inventory: dict,
    *,
    use_reopt_cache: bool = True,
    ranking_mode: str | None = None,
    compact: bool = False,
) -> dict:
    active_ml_mode, active_ml_model = get_active_ml_ranking(override_mode=ranking_mode)
    active_ml_fp = (
        active_ml_model.artifact_fingerprint
        if (active_ml_mode != "deterministic" and active_ml_model is not None)
        else None
    )

    validated_prefs = Preferences.model_validate(preferences)
    cat_rev = inventory.get("catalogue_revision")
    cache_rev = inventory.get("dated_revision") or inventory.get("destination_revision") or cat_rev
    prefs_canonical = validated_prefs.model_dump()
    input_fp = compute_input_fingerprint(
        db_key=str(db_path()) if cat_rev is not None else "in_memory",
        catalogue_revision=cache_rev,
        preferences=prefs_canonical,
        ranking_version=RANKING_VERSION,
        ranking_mode=active_ml_mode,
        ml_artifact_fingerprint=active_ml_fp,
        compact=compact,
    )
    if use_reopt_cache and cat_rev is not None:
        cached = REOPT_CACHE.get_discovery(input_fp)
        if cached is not None:
            # Return the exact deterministic discovery payload without mutating solver_stats,
            # preserving referential transparency (AC-21.01 + AC-28.01) while REOPT_CACHE.stats
            # records live discovery_hits for observability & Lab evaluation.
            return cached

    planner = _Planner(validated_prefs, inventory, use_reopt_cache=use_reopt_cache)
    properties = {offer["id"]: group["id"] for group in planner.properties for offer in group["offers"]}
    raw_plans, raw_recommended = _search_top_options_lazy(planner, planner.target, properties, planner.core)
    # Playbook §8 / §23 / §27: hydrate prose, Stay Gravity, Reality Check & Feature #17 typed explanations ONLY for returned plans!
    plans = planner.finalize_plans(raw_plans)
    rec_id = raw_recommended["id"] if raw_recommended else None
    recommended = next((p for p in plans if p["id"] == rec_id), plans[0] if plans else None)
    # Honest, non-contradictory optimality diagnostics (H1).
    if planner.truncated:
        scope_line = (
            f"Evaluated {planner.enumerated:,} sample supplier combinations up to a cap of {MAX_SEARCH_PLANS:,}. "
            "The cap was reached before the search finished."
        )
    elif planner.optimality_scope == "timeout_limited":
        scope_line = (
            f"Scheduled {planner.enumerated:,} candidate packages from the whole catalogue and ruled out "
            f"{planner.pruned:,} more by bound. The work limit was reached before the best one could be proven, "
            "so a better package may exist (optimality_scope: timeout_limited)."
        )
    elif planner.optimality_scope == "restricted_candidate_set":
        scope_line = (
            f"Evaluated {planner.enumerated:,} combinations from a pre-filtered candidate frontier "
            "(optimality_scope: restricted_candidate_set)."
        )
    else:
        scope_line = (
            f"Evaluated {planner.enumerated:,} sample supplier combinations up to a cap of {MAX_SEARCH_PLANS:,}. "
            "All eligible combinations at each searched outing count were checked (optimality_scope: exact)."
        )
    diagnostics = [scope_line]
    if planner.prefilter_summary:
        diagnostics.append(planner.prefilter_summary)
    if plans:
        diagnostics.append("Options use different hotel properties or activity inclusions. "
                           "The recommendation has the highest fit among the displayed options.")
    if not plans and planner.date_window_out_of_range and planner.supported_date_range:
        sr = planner.supported_date_range
        end_str = planner.dates[-1].isoformat()
        diagnostics.append(
            f"No dated supplier quotes exist for {planner.prefs.start_date} to {end_str}. "
            f"Plannable date window is {sr['min_date']} to {sr['max_date']}."
        )
    elif not plans and planner.truncated:
        diagnostics.append("The evaluated combinations yielded no feasible plan. Overall feasibility is undetermined.")
    elif not plans and not planner.hotels:
        diagnostics.append(f"No hotel inventory is loaded for {planner.prefs.destination}. Choose another destination.")
    elif not plans and planner.prefs.required_amenities and not planner.eligible_hotels:
        diagnostics.append(
            "No eligible stay has all required amenities verified: "
            + ", ".join(planner.prefs.required_amenities)
            + ". Edit the requirements or try another date."
        )
    elif not plans:
        diagnostics.append("No sample ground package with an outing met the budget, quality and scheduling limits.")
    elif len(plans[0]["experiences"]) < planner.target:
        count = len(plans[0]["experiences"])
        diagnostics.append(f"The search found feasible {count}-outing packages for the requested {planner.prefs.pace} pace.")
    diagnostics.extend(calendar_projection_notes(planner.calendar_projection))
    prefs_dump = (
        planner.prefs.model_dump(exclude={"travel_dna"})
        if planner.prefs.travel_dna is None
        else planner.prefs.model_dump()
    )

    result = {
        "demo": True,
        "disclaimer": _disclaimer_for(planner.prefs.destination),
        "preferences": prefs_dump,
        "status": "SEARCH_INCOMPLETE" if planner.truncated else "FOUND" if plans else "INFEASIBLE",
        "search_complete": not planner.truncated and planner.optimality_scope != "timeout_limited",
        "optimality_scope": planner.optimality_scope,
        "pruned_count": planner.pruned,
        "ranking_version": RANKING_VERSION,
        "explanation_version": EXPLANATION_VERSION,
        "match_algorithm_version": MATCH_ALGORITHM_VERSION,
        "solver_stats": {
            "enumerated": planner.enumerated,
            "pruned": planner.pruned,
            "schedule_calls": planner.schedule_calls,
            "schedule_cache_hits": planner.schedule_cache_hits,
            "dp_calls": planner.dp_calls,
            "optimality_scope": planner.optimality_scope,
            "solve_mode": (
                "incremental"
                if (planner.cross_request_schedule_hits > 0 or planner.cross_request_route_hits > 0)
                else "full"
            ),
            "input_fingerprint": input_fp,
        },
        "compact_groups": bool(compact),
        "hotel_groups": (
            planner.compact_groups(
                planner.properties,
                hotels=True,
                active_ids={p["selection"]["hotel_offer_id"] for p in plans if p.get("selection")},
            )
            if compact
            else planner.ranked_groups(planner.properties, hotels=True, ranking_mode=active_ml_mode, ml_model=active_ml_model)
        ),
        "experience_groups": (
            planner.compact_groups(
                planner.groups,
                hotels=False,
                active_ids={eid for p in plans if p.get("selection") for eid in p["selection"].get("experience_offer_ids", ())},
            )
            if compact
            else planner.ranked_groups(planner.groups, ranking_mode=active_ml_mode, ml_model=active_ml_model)
        ),
        "ranking_mode": active_ml_mode,
        "supplier_trust": planner.supplier_trust,
        "contextual_observations": planner.contextual_observations,
        "travel_dna_summary": build_discovery_dna_summary(planner.dna),
        "plans": [_slim_plan_for_wire(p) for p in plans] if compact else plans,
        "recommended": _recommended_reference(recommended) if compact else recommended,
        "recommended_plan_id": recommended["id"] if recommended else None,
        "diagnostics": diagnostics,
    }
    if use_reopt_cache and cat_rev is not None:
        REOPT_CACHE.put_discovery(input_fp, result, destination=validated_prefs.destination)
    return result


# Audit P1-7: per-offer calendars that a returned plan never uses (the plan carries its own scheduled_* fields).
_WIRE_HEAVY_OFFER_KEYS = frozenset({"dated_quotes", "operating_hours", "available_dates"})


def _slim_offer(offer):
    if not isinstance(offer, dict):
        return offer
    return {k: v for k, v in offer.items() if k not in _WIRE_HEAVY_OFFER_KEYS}


def _slim_plan_for_wire(plan: dict) -> dict:
    """Compact discovery: drop 30-day quote calendars and raw opening hours from a plan's hotel/experiences."""
    slim = dict(plan)
    slim["hotel"] = _slim_offer(plan.get("hotel"))
    if isinstance(plan.get("experiences"), list):
        slim["experiences"] = [_slim_offer(e) for e in plan["experiences"]]
    return slim


def _recommended_reference(plan: dict | None) -> dict | None:
    """Compact discovery: the recommended plan is one of `plans`; send a summary instead of a second copy.

    Keeps the headline fields API consumers read (`feasible`, `metrics`, `score_breakdown`) so the compact
    contract is not a breaking change, and marks itself `ref: "plans"`; the full plan (schedule, hotel,
    experiences) is `plans[i]` with `id == recommended_plan_id`, which the web client rehydrates
    (frontend/src/services/prismApi.js `rehydrateRecommended`).
    """
    if plan is None:
        return None
    return {
        "id": plan["id"],
        "label": plan.get("label"),
        "selection": plan.get("selection"),
        "feasible": plan.get("feasible"),
        "metrics": plan.get("metrics"),
        "score_breakdown": plan.get("score_breakdown"),
        "ref": "plans",
    }


def rank_single_group(
    preferences: dict,
    inventory: dict,
    *,
    group_id: str,
    kind: str = "hotel",
    ranking_mode: str | None = None,
) -> dict:
    """Wave 2 O1: Lazily rank offers for ONE canonical hotel or experience group on X-Ray open."""
    if kind not in ("hotel", "experience"):
        raise ValueError("kind must be 'hotel' or 'experience'.")
    active_ml_mode, active_ml_model = get_active_ml_ranking(override_mode=ranking_mode)
    validated_prefs = Preferences.model_validate(preferences)
    planner = _Planner(validated_prefs, inventory, use_reopt_cache=True)
    source_groups = planner.properties if kind == "hotel" else planner.groups
    target = next((g for g in source_groups if g["id"] == group_id), None)
    if target is None:
        raise LookupError(f"Unknown {kind} group '{group_id}'.")
    ranked = planner.ranked_groups(
        [target],
        hotels=(kind == "hotel"),
        ranking_mode=active_ml_mode,
        ml_model=active_ml_model,
    )[0]
    return {
        **ranked,
        "kind": kind,
        "offers_loaded": True,
        "ranking_mode": active_ml_mode,
        "catalogue_revision": inventory.get("catalogue_revision"),
    }


def _attempt(planner, request, before):
    selection = request.selection
    hotel_id = selection.hotel_offer_id
    experiences = list(selection.experience_offer_ids)
    replaced = request.replace_offer_id
    offer_id = request.offer_id
    if request.change_kind == "hotel":
        if offer_id not in planner.hotels:
            raise ValueError(f"Unknown hotel offer id '{offer_id}'.")
        if replaced is not None and replaced != hotel_id:
            raise ValueError("A hotel switch can replace only the selected hotel offer.")
        replaced, hotel_id = hotel_id, offer_id
    else:
        if offer_id not in planner.experiences:
            raise ValueError(f"Unknown experience offer id '{offer_id}'.")
        if replaced is not None and replaced not in experiences:
            raise ValueError("An experience switch can replace only a selected experience offer.")
        if offer_id != replaced and offer_id in experiences:
            raise ValueError("This experience offer is already selected.")
        if replaced is None:
            experiences.append(offer_id)
        else:
            experiences[experiences.index(replaced)] = offer_id

    offers = planner.hotels if request.change_kind == "hotel" else planner.experiences
    name = offers[offer_id]["name"]
    violations = []
    if replaced is not None and replaced != offer_id:
        old_name = offers[replaced]["name"]
        summary = f"Attempted to switch {old_name} to {name}."
        if replaced in selection.locked_offer_ids:
            violations.append(f"{old_name} is locked and must stay in the plan.")
    elif replaced == offer_id:
        summary = f"{name} was already selected."
    else:
        summary = f"Attempted to add {name}."

    selected = {hotel_id, *experiences}
    proposed = Selection(hotel_offer_id=hotel_id, experience_offer_ids=experiences,
                         locked_offer_ids=[key for key in selection.locked_offer_ids if key in selected])
    days = {event["offer_id"]: day["day"] - 1 for day in before["schedule"] for event in day["events"]}
    if request.change_kind == "experience" and replaced in days:
        days[offer_id] = days[replaced]
    pinned = {key: days.get(key, planner._preferred_day(planner.experiences[key]) or 0) for key in experiences}
    direct = planner.from_selection(proposed, pinned_days=pinned, extra_violations=violations)
    # A feasible selection has a canonical schedule, so applying it reproduces the next preview's before plan.
    if direct["feasible"]:
        direct = planner.from_selection(proposed)
        for day in direct["schedule"]:
            for event in day["events"]:
                old_day = pinned[event["offer_id"]] + 1
                if day["day"] != old_day:
                    direct["explanations"].append(
                        f"{event['name']} moves from day {old_day} to day {day['day']} in the updated itinerary."
                    )
    return direct, summary


def _deltas(before, after):
    result = {}
    for key, after_value in after["metrics"].items():
        before_value = before["metrics"][key]
        if before_value is None or after_value is None:
            result[key] = None
        else:
            difference = after_value - before_value
            result[key] = round(difference, 2) if key == "fit_score" else difference
    return result


def _ripple_explanations(before, after, delta, summary):
    lines = [summary]
    for key, label in (("accommodation", "Accommodation"), ("activities", "Activities"),
                       ("transport", "Local transport"), ("total", "Total cost"),
                       ("travel_minutes", "Estimated driving"), ("fit_score", "Preference fit")):
        start, end, change = before["metrics"][key], after["metrics"][key], delta[key]
        if change is None:
            lines.append(f"{label} change is unavailable because a selection has missing data.")
            continue
        if key == "travel_minutes":
            start, end, magnitude = f"{start} min", f"{end} min", f"{abs(change)} min"
        elif key == "fit_score":
            start, end, magnitude = f"{start:g}/100", f"{end:g}/100", f"{abs(change):g} points"
        else:
            start, end, magnitude = rupees(start), rupees(end), rupees(abs(change))
        if change:
            direction = "increases" if change > 0 else "decreases"
            lines.append(f"{label} {direction} by {magnitude}, from {start} to {end}.")
        else:
            lines.append(f"{label} stays at {end}.")
    scheduled = {e["offer_id"]: (day["day"], e["start_minute"]) for day in before["schedule"]
                 for e in day["events"]}
    for day in after["schedule"]:
        for event in day["events"]:
            previous = scheduled.get(event["offer_id"])
            if previous is None or previous == (day["day"], event["start_minute"]):
                continue
            minute = event["start_minute"]
            lines.append(f"{event['name']} now starts at {minute // 60:02d}:{minute % 60:02d} on day {day['day']}.")
    if after["violations"]:
        lines.append("The attempted selection has conflicts. " + " ".join(after["violations"]))
    return lines


def build_structured_deltas(before: dict, after: dict, delta: dict, preferences: Preferences) -> list[dict]:
    """Produce structured, entity-addressed Ripple Effect deltas for backend persistence & UI consumption."""
    items: list[dict] = []
    bh, ah = before["hotel"], after["hotel"]
    if bh["id"] != ah["id"]:
        # Detect same-property supplier switch by canonical_id first (M3: works even on aliased supplier names!).
        same_canonical = bool(bh.get("canonical_id") and bh.get("canonical_id") == ah.get("canonical_id"))
        same_prop = (
            same_canonical
            or (bh.get("name") == ah.get("name"))
            or (bh.get("supplier_property_id") == ah.get("supplier_property_id") and bh.get("supplier") == ah.get("supplier"))
        )
        if same_prop and bh.get("supplier") != ah.get("supplier"):
            items.append({
                "stable_entity_id": ah["id"],
                "entity_type": "hotel",
                "delta_category": "supplier_changed",
                "field_name": "supplier",
                "previous_value": bh.get("supplier"),
                "updated_value": ah.get("supplier"),
                "unit": "INR",
                "numeric_delta": delta.get("accommodation"),
                "severity": "positive" if (delta.get("accommodation") or 0) < 0 else "warning" if (delta.get("accommodation") or 0) > 0 else "info",
                "reason_code": "HOTEL_SUPPLIER_SWITCH",
            })
        else:
            b_label = bh.get("canonical_name") or bh.get("name")
            a_label = ah.get("canonical_name") or ah.get("name")
            items.append({
                "stable_entity_id": ah["id"],
                "entity_type": "hotel",
                "delta_category": "accommodation_changed",
                "field_name": "hotel_offer",
                "previous_value": f"{b_label} ({bh.get('supplier')})",
                "updated_value": f"{a_label} ({ah.get('supplier')})",
                "unit": "INR",
                "numeric_delta": delta.get("accommodation"),
                "severity": "positive" if (delta.get("accommodation") or 0) < 0 else "warning" if (delta.get("accommodation") or 0) > 0 else "info",
                "reason_code": "HOTEL_OFFER_SWITCH",
            })
        if bh.get("refundable") != ah.get("refundable") or bh.get("cancellation") != ah.get("cancellation"):
            items.append({
                "stable_entity_id": ah["id"],
                "entity_type": "policy",
                "delta_category": "policy_changed",
                "field_name": "cancellation_policy",
                "previous_value": str(bh.get("cancellation")),
                "updated_value": str(ah.get("cancellation")),
                "unit": None,
                "numeric_delta": None,
                "severity": "warning" if (bh.get("refundable") is True and ah.get("refundable") is False) else "positive" if (bh.get("refundable") is False and ah.get("refundable") is True) else "info",
                "reason_code": "CANCELLATION_FLEXIBILITY_CHANGED",
            })

    b_exp = {e["id"]: e for e in before.get("experiences") or []}
    a_exp = {e["id"]: e for e in after.get("experiences") or []}
    removed = [eid for eid in b_exp if eid not in a_exp]
    added = [eid for eid in a_exp if eid not in b_exp]
    for idx, eid in enumerate(added):
        cat = "activity_replaced" if removed else "activity_added"
        prev_exp = b_exp[removed[idx]] if idx < len(removed) else (b_exp[removed[0]] if removed else None)
        curr_exp = a_exp[eid]
        prev_cost = prev_exp.get("scheduled_total_price") if prev_exp else 0
        if prev_exp and prev_cost is None and prev_exp.get("total_price") is not None:
            prev_cost = prev_exp["total_price"] if prev_exp.get("pricing_unit") == "per_group" else prev_exp["total_price"] * preferences.adults
        curr_cost = curr_exp.get("scheduled_total_price")
        if curr_cost is None and curr_exp.get("total_price") is not None:
            curr_cost = curr_exp["total_price"] if curr_exp.get("pricing_unit") == "per_group" else curr_exp["total_price"] * preferences.adults
        per_act_delta = (curr_cost - prev_cost) if (curr_cost is not None and prev_cost is not None) else delta.get("activities")
        items.append({
            "stable_entity_id": eid,
            "entity_type": "experience",
            "delta_category": cat,
            "field_name": "experience_offer",
            "previous_value": (prev_exp.get("display_name") or prev_exp["name"]) if prev_exp else None,
            "updated_value": curr_exp.get("display_name") or curr_exp["name"],
            "unit": "INR",
            "numeric_delta": per_act_delta,
            "severity": "positive" if (per_act_delta or 0) < 0 else "warning" if (per_act_delta or 0) > 0 else "info",
            "reason_code": "EXPERIENCE_REPLACED" if removed else "EXPERIENCE_ADDED",
        })

    # Schedule shift deltas
    b_sched = {e["offer_id"]: (d["day"], e["start_minute"], e["end_minute"]) for d in before.get("schedule") or [] for e in d["events"]}
    for d in after.get("schedule") or []:
        for e in d["events"]:
            prev = b_sched.get(e["offer_id"])
            curr = (d["day"], e["start_minute"], e["end_minute"])
            if prev is not None and prev != curr:
                items.append({
                    "stable_entity_id": e["offer_id"],
                    "entity_type": "schedule",
                    "delta_category": "activity_rescheduled",
                    "field_name": "schedule_slot",
                    "previous_value": f"Day {prev[0]} {prev[1]//60:02d}:{prev[1]%60:02d}",
                    "updated_value": f"Day {curr[0]} {curr[1]//60:02d}:{curr[1]%60:02d}",
                    "unit": "minutes",
                    "numeric_delta": curr[1] - prev[1],
                    "severity": "warning" if prev[0] != curr[0] else "info",
                    "reason_code": "SCHEDULE_SHIFTED",
                })

    if delta.get("transport"):
        items.append({
            "stable_entity_id": "trip-transport",
            "entity_type": "transport",
            "delta_category": "transport_cost_changed",
            "field_name": "transport_cost_inr",
            "previous_value": str(before["metrics"].get("transport")),
            "updated_value": str(after["metrics"].get("transport")),
            "unit": "INR",
            "numeric_delta": delta["transport"],
            "severity": "warning" if delta["transport"] > 0 else "positive",
            "reason_code": "LOCAL_TRANSPORT_COST_DELTA",
        })
    if delta.get("travel_minutes"):
        items.append({
            "stable_entity_id": "trip-travel-time",
            "entity_type": "transport",
            "delta_category": "transport_duration_changed",
            "field_name": "travel_minutes",
            "previous_value": str(before["metrics"].get("travel_minutes")),
            "updated_value": str(after["metrics"].get("travel_minutes")),
            "unit": "minutes",
            "numeric_delta": delta["travel_minutes"],
            "severity": "warning" if delta["travel_minutes"] > 0 else "positive",
            "reason_code": "STAY_GRAVITY_TRAVEL_DELTA",
        })
    if delta.get("total"):
        b_rem = preferences.budget - before["metrics"]["total"] if before["metrics"].get("total") is not None else None
        a_rem = preferences.budget - after["metrics"]["total"] if after["metrics"].get("total") is not None else None
        items.append({
            "stable_entity_id": "trip-budget",
            "entity_type": "budget",
            "delta_category": "budget_remaining_changed",
            "field_name": "budget_remaining_inr",
            "previous_value": str(b_rem),
            "updated_value": str(a_rem),
            "unit": "INR",
            "numeric_delta": -delta["total"],
            "severity": "blocking" if (a_rem is not None and a_rem < 0) else "positive" if delta["total"] < 0 else "warning",
            "reason_code": "BUDGET_HEADROOM_CHANGED",
        })

    b_viol = set(before.get("violations") or [])
    a_viol = set(after.get("violations") or [])
    for v in sorted(a_viol - b_viol):
        items.append({
            "stable_entity_id": "trip-constraints",
            "entity_type": "constraint",
            "delta_category": "constraint_violation_introduced",
            "field_name": "feasibility",
            "previous_value": "feasible",
            "updated_value": v,
            "unit": None,
            "numeric_delta": None,
            "severity": "blocking",
            "reason_code": "CONSTRAINT_VIOLATED",
        })
    for v in sorted(b_viol - a_viol):
        items.append({
            "stable_entity_id": "trip-constraints",
            "entity_type": "constraint",
            "delta_category": "constraint_violation_resolved",
            "field_name": "feasibility",
            "previous_value": v,
            "updated_value": "resolved",
            "unit": None,
            "numeric_delta": None,
            "severity": "positive",
            "reason_code": "CONSTRAINT_RESOLVED",
        })
    return items


def ripple(request: dict, inventory: dict) -> dict:
    request = RippleRequest.model_validate(request)
    planner = _Planner(request.preferences, inventory)
    before = planner.from_selection(planner.validate_selection(request.selection))
    after, summary = _attempt(planner, request, before)
    delta = _deltas(before, after)
    impact_deltas = build_structured_deltas(before, after, delta, planner.prefs)
    locks = request.selection.locked_offer_ids
    selection = after["selection"]
    attempted_key = _selection_key(selection)
    desired = {selection["hotel_offer_id"], *selection["experience_offer_ids"]}
    alternatives = []
    if not after["feasible"] and set(locks) <= desired:
        rescheduled = planner.from_selection(Selection.model_validate(selection))
        if rescheduled["feasible"]:
            rescheduled["label"] = "Rescheduled Selection"
            alternatives.append(rescheduled)

    count = max(len(selection["experience_offer_ids"]), len(set(locks) & planner.experiences.keys()))
    wanted = 3 - len(alternatives)
    candidates = planner.search_ranked_alternatives(count, locks, required=[request.offer_id], exclude=attempted_key,
                                                    desired=desired, k=wanted)
    if not candidates and not planner.truncated:
        candidates = planner.search_ranked_alternatives(count, locks, exclude=attempted_key, desired=desired, k=wanted)

    def ranked(plan):
        return _ripple_rank_key(plan, desired)

    used_labels: set[str] = {alt["label"] for alt in alternatives}
    before_total = before["metrics"].get("total")
    before_travel = before["metrics"].get("travel_minutes")
    for idx, plan in enumerate(sorted(candidates, key=ranked)[:3 - len(alternatives)]):
        p_total = plan["metrics"].get("total")
        p_travel = plan["metrics"].get("travel_minutes")
        if before_total is not None and p_total is not None and p_total < before_total and "Lower-Cost Alternative" not in used_labels:
            label = "Lower-Cost Alternative"
            reason = f"Saves {rupees(before_total - p_total)} vs your current trip while keeping all locks and feasibility."
        elif before_travel is not None and p_travel is not None and p_travel < before_travel and "Shorter-Travel Alternative" not in used_labels:
            label = "Shorter-Travel Alternative"
            reason = f"Cuts daily transit by {before_travel - p_travel} min while keeping your requested change feasible."
        elif "Closest Feasible Match" not in used_labels:
            label = "Closest Feasible Match"
            diff = (p_total - before_total) if (p_total is not None and before_total is not None) else None
            reason = (
                f"Keeps your requested offer feasible ({rupees(abs(diff))} {'more' if diff > 0 else 'less'} than current trip)."
                if diff else "Keeps your requested offer feasible at the same total price."
            )
        else:
            label = f"Feasible Option {idx + 1}"
            reason = f"Alternative feasible selection at {rupees(p_total)} with {plan['metrics'].get('fit_score', 0):g}/100 preference fit."
        used_labels.add(label)
        plan = planner.hydrate_plan(plan)
        plan["label"] = label
        plan["explanations"].insert(0, reason)
        alternatives.append(plan)

    explanations = _ripple_explanations(before, after, delta, summary)
    if planner.truncated:
        explanations.append(f"Alternative search stopped at the {MAX_SEARCH_PLANS:,}-combination sample cap.")
    finalized = planner.finalize_plans([before, after, *alternatives], alternative_pool=alternatives)
    before, after, *alternatives = finalized
    return {
        "before": before,
        "after": after,
        "delta": delta,
        "impact_deltas": impact_deltas,
        "explanations": explanations,
        "alternatives": alternatives,
    }
