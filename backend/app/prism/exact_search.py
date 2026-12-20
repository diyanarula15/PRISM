"""Exact best-first branch and bound for PRISM package discovery on catalogues too large to enumerate.

`planning._search_top_options_lazy` lists every hotel x outing combination before it ranks them, which
only works while that list fits under `MAX_SEARCH_PLANS`. Past that size this module searches the same
space implicitly and returns the same answer brute force would: the best package for each objective
(Budget Optimized, Balanced, Experience First) at the largest feasible outing count.

How the space is cut down without losing the optimum:

* Hotels that share a property and a map pin share every route, so they share the day schedule of any
  outing set. The schedule is solved once per (pin, outing set); the hotels at that pin differ only in
  room cost and their own rating, cancellation and reliability terms.
* A node is a partial outing set. Its bound adds the best possible remaining outings (one per attraction)
  to what is already chosen, so a node is dropped only when no completion can beat the best package found.
* The scheduler spreads outings over separate days whenever it can. When a set provably fits one outing per
  day, its transport and driving time are exactly the sum of its hotel round trips, which makes the bound
  tight. Sets that cannot be shown to spread keep the looser bound (see `_Run._bound`).

Every bound is admissible, so a search that finishes is exact. A search that runs out of its work budget
keeps the best package found and reports that it stopped early; it never claims a proof it does not have.
"""

from __future__ import annotations

import heapq
from bisect import insort

from app.prism.planning import (
    CHECKOUT_DAY_END,
    OUTING_END,
    PLAN_WEIGHTS,
    _OBJECTIVE_SPECS,
    _Outing,
    _attraction_name,
    _cancellation_factor,
    _effective_reliability,
    _env_int,
    _location,
    _obj_balanced,
    _plan_profile_key,
    _scale,
    _single_outing_start,
    experience_mobility_crowd_factor,
)

# Work allowed per objective and outing count. Both are counts, never clock time, so a search gives the
# same answer on every machine and every run.
NODE_BUDGET = _env_int("PRISM_BNB_NODE_BUDGET", 20_000, 1_000)
EVAL_BUDGET = _env_int("PRISM_BNB_EVAL_BUDGET", 400, 20)
# Scheduling a set with more outings than days costs several times more than a one-per-day set.
SHARED_DAY_EVAL_DIVISOR = 4

_INF = float("inf")
_COST, _BALANCED, _EXPERIENCE = 0, 1, 2


def _assign(masks, days, new_mask, order):
    """Place one more outing on its own day; returns the new day tuple, or None when no such layout exists.

    `masks[k]` holds the days outing k fits alone and `days[k]` the day it currently has. A free day is
    taken directly, scarcest first, so the days left over stay as widely usable as possible; otherwise an
    augmenting path moves earlier outings to make room.
    """
    used = 0
    for day in days:
        used |= 1 << day
    free = new_mask & ~used
    if free:
        for day in order:
            if free >> day & 1:
                return days + (day,)
    if not new_mask:
        return None
    owner = {day: k for k, day in enumerate(days)}
    all_masks = masks + (new_mask,)
    placed = list(days) + [None]
    seen = 0

    def move(k):
        nonlocal seen
        mask = all_masks[k]
        for day in order:
            bit = 1 << day
            if mask & bit and not seen & bit:
                seen |= bit
                other = owner.get(day)
                if other is None or move(other):
                    owner[day] = k
                    placed[k] = day
                    return True
        return False

    return tuple(placed) if move(len(masks)) else None


def _suffix_best(values, limit, *, largest):
    """rows[i][k] = sum of the k best values at positions >= i (k up to `limit`); None entries are skipped."""
    rows = [None] * (len(values) + 1)
    rows[len(values)] = [0]
    keep = []  # ascending in "worse is larger" order
    for index in range(len(values) - 1, -1, -1):
        value = values[index]
        if value is not None:
            insort(keep, -value if largest else value)
            if len(keep) > limit:
                keep.pop()
        total, row = 0, [0]
        for key in keep:
            total += key
            row.append(-total if largest else total)
        rows[index] = row
    return rows


class _Group:
    """Hotels that share a property and a map pin, so every route and day schedule is shared."""

    __slots__ = (
        "index", "prop", "hotels", "a_min", "cheapest", "cost_hotels", "fit_hotels", "usable", "rc", "rm",
        "strict", "relaxed", "fixed_ok", "fixed_rc", "fixed_rm", "fixed_strict", "fixed_relaxed", "day_order",
    )


class _Space:
    """Everything about one search that does not depend on the outing count or the objective."""

    def __init__(self, planner, properties, locks):
        p = self.p = planner
        self.properties = properties
        self.locks = tuple(locks)
        self.budget = p.prefs.budget
        self.days = p.prefs.days
        self.ok = False

        required = set(self.locks)
        fixed_hotels = required & p.hotels.keys()
        fixed_ids = required & p.experiences.keys()
        hotel_options = [h for h in sorted(p.eligible_hotels, key=lambda h: h["id"])
                         if not fixed_hotels or fixed_hotels == {h["id"]}]
        available = {e["id"]: e for e in p.eligible_experiences}
        if not hotel_options or not available or not fixed_ids <= available.keys():
            return
        self.fixed = [available[key] for key in sorted(fixed_ids)]
        if p._duplicate_coverage(self.fixed) is not None:
            return
        fixed_cores = {p.core.get(key, key) for key in fixed_ids}

        self._fit_model()
        priced = [(p._hotel_cost(h), h) for h in hotel_options]
        priced = [(cost, h) for cost, h in priced if cost is not None and cost <= self.budget]
        if not priced:
            return

        # Free outings: one may be chosen per attraction core. An outing that duplicates a locked one, or has
        # no price, can never be part of a returned package.
        self.items = []
        for offer_id, offer in sorted(available.items()):
            core = p.core.get(offer_id, offer_id)
            if core in fixed_cores or p._experience_min_cost(offer) is None:
                continue
            if any(frozenset((offer_id, f["id"])) in p.duplicate_pairs for f in self.fixed):
                continue
            self.items.append(offer)
        self.item_core = [p.core.get(e["id"], e["id"]) for e in self.items]
        self.core_ids = sorted(set(self.item_core))
        position = {e["id"]: k for k, e in enumerate(self.items)}
        self.conflict = [0] * len(self.items)
        for pair in p.duplicate_pairs:
            first, second = tuple(pair) if len(pair) == 2 else (None, None)
            if first in position and second in position:
                self.conflict[position[first]] |= 1 << position[second]
                self.conflict[position[second]] |= 1 << position[first]

        self.item_stats = [self._offer_stats(e) for e in self.items]
        self.fixed_stats = [self._offer_stats(e) for e in self.fixed]

        groups = {}
        for cost, hotel in sorted(priced, key=lambda pair: (pair[0], pair[1]["id"])):
            pin = p.hotel_positions.get(hotel["id"], _location(hotel))
            key = (properties.get(hotel["id"], hotel["id"]), hotel.get("canonical_id"), pin)
            groups.setdefault(key, []).append((cost, hotel))
        self.groups = [self._group(index, key[0], hotels) for index, (key, hotels) in enumerate(groups.items())]
        self.groups = [g for g in self.groups if g is not None]
        self.ground = {}  # (group index, outing ids) -> (activities, transport, travel) or None
        self.ok = bool(self.groups)

    # ------------------------------------------------------------------ fit model (mirrors _Planner._fit)

    def _fit_model(self):
        p = self.p
        dna = p.dna
        self.interests = sorted(p.interests)
        if dna.soft_active:
            self.weights = dict(dna.weights)
            self.flex = bool(dna.effective_flexible_cancellation)
            convenience = dna.dimensions["convenience_priority"].effective_value
            self.travel_share = min(0.85, max(0.45, 0.65 + (convenience - 0.5) * 0.4))
            self.alpha, self.beta = 0.65, 0.35
            tag_weight = {t: max(0.0, dna.interest_weights.get(t, 1.0)) for t in self.interests}
            if sum(tag_weight.values()) <= 0:
                tag_weight = {t: 1.0 for t in self.interests}
            self.use_mobility = bool(dna.use_mobility_crowd)
        else:
            self.weights = dict(PLAN_WEIGHTS)
            self.flex = bool(p.prefs.flexible_cancellation)
            self.travel_share = 0.65
            self.alpha, self.beta = 0.7, 0.3
            tag_weight = {t: 1.0 for t in self.interests}
            self.use_mobility = False
        self.soft = bool(dna.soft_active)
        self.tag_weight = [tag_weight[t] for t in self.interests]
        self.tag_total = sum(self.tag_weight) or 1.0
        self.tag_max = max(self.tag_weight, default=1.0)
        self.w = lambda key: float(self.weights.get(key, 0.0))
        # Each factor is rounded to 2 decimals and so is their sum, so a real score can exceed the unrounded
        # bound by at most half a cent per rounding.
        self.slack = 0.005 * (len(self.weights) + 1) + 1e-6

    def _offer_stats(self, offer):
        p = self.p
        matched = [k for k, tag in enumerate(self.interests) if tag in (offer.get("interests") or ())]
        tags = 0
        for k in matched:
            tags |= 1 << k
        if not matched:
            match = 0.0
        elif self.soft:
            match = max(self.tag_weight[k] for k in matched) / self.tag_max if self.tag_max > 0 else 1.0
        else:
            match = 1.0
        window = p._experience_window(offer)
        probe = _Outing(offer["id"], None, *window, 0, 0)
        return {
            "id": offer["id"],
            "mc": p._experience_min_cost(offer),
            "q": _scale(offer.get("quality"), 5),
            "canc": _cancellation_factor(offer, self.flex),
            "rel": _effective_reliability(offer)[0],
            "tags": tags,
            "match": match,
            "mob": experience_mobility_crowd_factor(offer, p.crowd_by_group, p.dna) if self.use_mobility else 0.0,
            "duration": window[2],
            "windows": [p._day_window_for_outing(probe, day) for day in range(self.days)],
            "profile": (
                p.core.get(offer["id"], offer["id"]), bool(offer.get("transfers")), bool(offer.get("guide")),
                _attraction_name(offer.get("meal")), _attraction_name(offer.get("access")),
                tuple(sorted(_attraction_name(item) for item in offer.get("equipment") or ())),
                offer.get("duration_minutes"),
                tuple(sorted(_attraction_name(item) for item in offer.get("included_attractions") or ())),
            ),
        }

    def coverage(self, tags):
        if not self.interests:
            return 0.0
        total = 0.0
        for k, weight in enumerate(self.tag_weight):
            if tags >> k & 1:
                total += weight
        return total / self.tag_total

    # ------------------------------------------------------------------ hotel groups

    def _alone_masks(self, stats, leg):
        p = self.p
        cap = p.dna.hard_constraints.max_daily_travel_minutes
        strict = relaxed = 0
        last = self.days - 1
        for day, window in enumerate(stats["windows"]):
            if window is None:
                continue
            if _single_outing_start(window, stats["duration"], leg, OUTING_END, p.max_minutes, cap) is None:
                continue
            relaxed |= 1 << day
            if day != last or self.days < 2 or _single_outing_start(
                window, stats["duration"], leg, CHECKOUT_DAY_END, p.max_minutes, cap
            ) is not None:
                strict |= 1 << day
        return strict, relaxed

    def _group(self, index, prop, hotels):
        p = self.p
        g = _Group()
        g.index, g.prop, g.hotels = index, prop, hotels
        g.a_min, g.cheapest = hotels[0]
        g.cost_hotels = [(cost, h) for cost, h in hotels if cost == g.a_min]

        # Fit objectives only need hotels no other hotel at this pin beats on every count. A hotel that is
        # cheaper or equal and at least as good on rating, cancellation and reliability scores at least as
        # high with any outing set; on a full tie the smaller id wins the ranking's final tie-break.
        vectors = [(cost, _scale(h.get("quality"), 5), _cancellation_factor(h, self.flex),
                    _effective_reliability(h)[0], h) for cost, h in hotels]
        g.fit_hotels = []
        for cost, quality, canc, rel, hotel in vectors:
            beaten = any(
                c2 <= cost and q2 >= quality and x2 >= canc and r2 >= rel
                and (c2 < cost or h2["id"] < hotel["id"])
                for c2, q2, x2, r2, h2 in vectors if h2 is not hotel
            )
            if not beaten:
                g.fit_hotels.append((cost, quality, canc, rel, hotel))

        def route(offer):
            found = p._route(g.cheapest, offer)
            return None if found is None or found[1] is None else found

        g.fixed_rc, g.fixed_rm, g.fixed_strict, g.fixed_relaxed = [], [], [], []
        for offer, stats in zip(self.fixed, self.fixed_stats):
            found = route(offer)
            if found is None:
                return None  # a locked outing has no priced route from this pin
            strict, relaxed = self._alone_masks(stats, found[0])
            g.fixed_rm.append(found[0])
            g.fixed_rc.append(found[1])
            g.fixed_strict.append(strict)
            g.fixed_relaxed.append(relaxed)

        count = len(self.items)
        g.usable = [False] * count
        g.rc, g.rm, g.strict, g.relaxed = [0] * count, [0] * count, [0] * count, [0] * count
        per_day = [0] * self.days
        for k, (offer, stats) in enumerate(zip(self.items, self.item_stats)):
            found = route(offer)
            if found is None:
                continue
            g.usable[k] = True
            g.rm[k], g.rc[k] = found
            g.strict[k], g.relaxed[k] = self._alone_masks(stats, found[0])
            for day in range(self.days):
                per_day[day] += g.strict[k] >> day & 1
        # Scarce days first (fewest outings fit there); later days first on ties, so the departure day is
        # taken as soon as something fits it.
        g.day_order = sorted(range(self.days), key=lambda day: (per_day[day], -day))
        return g

    # ------------------------------------------------------------------ exact evaluation of one outing set

    def evaluate(self, g, experiences, exp_ids):
        """(activities, transport, travel minutes) for the cheapest hotel at this pin, or None if infeasible.

        `plan()` rejects the set when it cannot be fully scheduled or when even the cheapest hotel here goes
        over budget, and in both cases no other hotel at the pin can be feasible either.
        """
        key = (g.index, exp_ids)
        try:
            return self.ground[key]
        except KeyError:
            pass
        self.p.enumerated += 1
        plan = self.p.plan(g.cheapest, experiences, self.locks, search=True)
        result = None
        if plan is not None:
            metrics = plan["metrics"]
            result = (metrics["activities"], metrics["transport"], metrics["travel_minutes"])
        self.ground[key] = result
        return result


class _Run:
    """Search for one outing count. Objectives run in turn and share the evaluated outing sets."""

    def __init__(self, space, size):
        s = self.s = space
        p = self.p = space.p
        self.size = size
        self.free = size - len(s.fixed)
        self.max_out = p.max_outings
        days = s.days
        every_day = (1 << days) - 1
        if self.max_out == 1 or size == 1:
            # No two outings ever share a day, so each one is a plain hotel round trip.
            self.regime = "alone"
            self.allowed = every_day
        elif 3 <= size <= days:
            # The scheduler minimises doubled-up days first, and from 3 outings on also keeps the departure
            # day clear while a spare day exists. If the set fits one outing per allowed day, that is the
            # schedule it picks, and transport is again the sum of the round trips.
            self.regime = "spread"
            self.allowed = every_day & ~(1 << (days - 1)) if size <= days - 1 else every_day
        else:
            self.regime = "open"  # outings may share a day; only the weak transport bound is certain
            self.allowed = every_day
        self.exact_order = self.regime != "open"
        self.k_days = (size + self.max_out - 1) // self.max_out
        self.truncated = False
        self.eval_budget = EVAL_BUDGET // SHARED_DAY_EVAL_DIVISOR if size > days else EVAL_BUDGET
        self.tables = {}

        n = size
        w = s.w
        self.count_fit = max(0.0, 1 - abs(n - p.target) / p.target)
        self.base_const = w("pace") * (1 - s.travel_share) * self.count_fit + (0.0 if s.interests else w("interests"))
        self.travel_const = w("pace") * s.travel_share
        self.per_minute = w("pace") * s.travel_share / (180.0 * n)
        self.cover_weight = w("interests") * s.alpha if s.interests else 0.0

        def base(stats):
            return (
                (w("interests") * s.beta * stats["match"] / n if s.interests else 0.0)
                + w("quality") * stats["q"] / (2 * n)
                + w("cancellation") * stats["canc"] / (n + 1)
                + w("reliability") * stats["rel"] / (n + 1)
                + (w("mobility_crowd") * stats["mob"] / n if s.use_mobility else 0.0)
            )

        self.item_base = [base(stats) for stats in s.item_stats]
        self.fixed_base = sum(base(stats) for stats in s.fixed_stats)
        self.fixed_mc = sum(stats["mc"] for stats in s.fixed_stats)
        self.fixed_tags = 0
        for stats in s.fixed_stats:
            self.fixed_tags |= stats["tags"]

    # ------------------------------------------------------------------ per group, per objective tables

    def _tables(self, g, objective):
        key = (g.index, objective)
        table = self.tables.get(key)
        if table is not None:
            return table
        s = self.s
        budget_rate = s.w("budget") / s.budget if objective == _BALANCED else 0.0
        fit = 0.0 if objective == _COST else 1.0
        minute = self.per_minute if objective != _COST else 0.0
        if objective == _COST:
            budget_rate = 1.0

        weak, no_travel, strong, cost_weak, cost_strong = {}, {}, {}, {}, {}
        by_core = {}
        for k, stats in enumerate(s.item_stats):
            if not g.usable[k]:
                continue
            mc = stats["mc"]
            cost_weak[k] = mc
            cost_strong[k] = mc + g.rc[k]
            weak[k] = fit * self.item_base[k] - budget_rate * mc
            no_travel[k] = weak[k] - budget_rate * g.rc[k]
            strong[k] = no_travel[k] - minute * 2 * g.rm[k]
            by_core.setdefault(s.item_core[k], []).append(k)
        cores = sorted(by_core.values(), key=lambda ks: (-max(strong[k] for k in ks), ks[0]))
        for ks in cores:
            ks.sort(key=lambda k: (-strong[k], k))

        limit = max(self.free, 1)
        t = {
            "cores": cores,
            "weak": weak, "no_travel": no_travel, "strong": strong,
            "cost_weak": cost_weak, "cost_strong": cost_strong,
            "top_weak": _suffix_best([max(weak[k] for k in ks) for ks in cores], limit, largest=True),
            "top_no_travel": _suffix_best([max(no_travel[k] for k in ks) for ks in cores], limit, largest=True),
            "top_strong": _suffix_best([max(strong[k] for k in ks) for ks in cores], limit, largest=True),
            "low_weak": _suffix_best([min(cost_weak[k] for k in ks) for ks in cores], limit, largest=False),
            "low_strong": _suffix_best([min(cost_strong[k] for k in ks) for ks in cores], limit, largest=False),
        }
        tags = [0] * (len(cores) + 1)
        for position in range(len(cores) - 1, -1, -1):
            tags[position] = tags[position + 1]
            for k in cores[position]:
                tags[position] |= s.item_stats[k]["tags"]
        t["tags"] = tags

        # Outings grouped by the allowed days they fit alone. A completion keeps the set spreadable when every
        # outing it adds fits all still-free days; for the others the weak bound has to be used.
        kinds = {}
        if self.regime == "spread":
            masks = g.strict
            for position in range(len(cores) - 1, -1, -1):
                for k in cores[position]:
                    kind = kinds.setdefault(masks[k] & self.allowed, ([_INF] * (len(cores) + 1), [-_INF] * (len(cores) + 1)))
                    kind[0][position] = min(kind[0][position], cost_weak[k])
                    kind[1][position] = max(kind[1][position], weak[k])
            for low, high in kinds.values():
                for position in range(len(cores) - 1, -1, -1):
                    low[position] = min(low[position], low[position + 1])
                    high[position] = max(high[position], high[position + 1])
        t["kinds"] = list(kinds.items())

        if objective == _COST:
            t["hotel"] = -g.a_min
        else:
            n = self.size
            t["hotel"] = max(
                s.w("quality") * quality / 2 + s.w("cancellation") * canc / (n + 1)
                + s.w("reliability") * rel / (n + 1) - budget_rate * cost
                for cost, quality, canc, rel, _ in g.fit_hotels
            )
        t["const"] = 0.0 if objective == _COST else self.base_const + (s.w("budget") if objective == _BALANCED else 0.0)
        t["travel_const"] = 0.0 if objective == _COST else self.travel_const
        self.tables[key] = t
        return t

    # ------------------------------------------------------------------ bounds

    def _bound(self, g, t, objective, position, need, cw, cs, sw, snt, sst, tags, days):
        """(ordering estimate, admissible score bound, admissible total lower bound) for a node, or None.

        The node has chosen some outings (sums cw..sst, covered interest tags) and still needs `need` more
        from attraction cores at `position` onwards. Scores are "larger is better"; for the cost objective
        the score is minus the total.
        """
        top_strong = t["top_strong"][position]
        if need >= len(top_strong):
            return None  # not enough attractions left
        s = self.s
        low_weak = t["low_weak"][position]
        low_strong = t["low_strong"][position]
        total_weak = g.a_min + cw + low_weak[need]
        total_strong = g.a_min + cs + low_strong[need]

        if objective == _COST:
            score_strong, score_weak = -total_strong, -total_weak
        else:
            cover = self.cover_weight * s.coverage(tags | t["tags"][position] if need else tags)
            head = t["const"] + t["hotel"] + cover
            with_travel = t["travel_const"] + sst + top_strong[need]
            without = snt + t["top_no_travel"][position][need]
            score_strong = head + (with_travel if with_travel > without else without)
            score_weak = head + t["travel_const"] + sw + t["top_weak"][position][need]

        certain = self.regime == "alone" or (self.regime == "spread" and days is not None)
        if not certain:
            # In the open regime the strong figure still orders the queue (it is the likely value); in the
            # spread regime an unspreadable node is ordered by what is actually guaranteed.
            estimate = score_strong if self.regime == "open" else score_weak
            return estimate, score_weak, total_weak
        score, total = score_strong, total_strong
        if self.regime == "spread" and need:
            used = 0
            for day in days:
                used |= 1 << day
            free_days = self.allowed & ~used
            risky_cost, risky_score = _INF, -_INF
            for kind, (low, high) in t["kinds"]:
                if kind & free_days != free_days:
                    if low[position] < risky_cost:
                        risky_cost = low[position]
                    if high[position] > risky_score:
                        risky_score = high[position]
            if risky_cost < _INF:
                rest = need - 1
                total_risky = g.a_min + cw + risky_cost + low_weak[rest]
                if total_risky < total:
                    total = total_risky
                if objective == _COST:
                    score = -total
                else:
                    score_risky = head + t["travel_const"] + sw + risky_score + t["top_weak"][position][rest]
                    if score_risky > score:
                        score = score_risky
        return score, score, total

    # ------------------------------------------------------------------ one objective

    def solve(self, objective, shown, seeds=()):
        """Best (key, group, hotel, experiences, signature) for one objective, or None.

        `seeds` are known feasible (hotel, experiences) packages. They start the search with something to
        beat, so a search cut short by its work budget never returns less than it was handed.
        """
        s, p = self.s, self.p
        budget = s.budget
        heap = []
        sequence = 0
        best = None  # (key, group, hotel, experiences, signature)
        best_primary = None
        pops = 0
        for hotel, experiences in seeds:
            if len(experiences) != self.size:
                continue
            signature = _plan_profile_key(hotel["id"], experiences, s.properties, p.core)
            if signature in shown:
                continue
            plan = p.plan(hotel, experiences, s.locks, search=True)
            if plan is None:
                continue
            metrics = plan["metrics"]
            key = self._key(objective, hotel, experiences, tuple(e["id"] for e in experiences),
                            metrics["total"], metrics["travel_minutes"], bound=False)
            if best is None or key < best[0]:
                best = (key, None, hotel, experiences, signature)
                best_primary = key[0] if objective == _COST else -key[0]
        evals_start = p.enumerated
        spread = self.regime == "spread"
        track_days = spread or (self.regime == "alone" and self.max_out == 1)

        def beaten(score, total):
            if total > budget:
                return True
            if best_primary is None:
                return False
            if objective == _COST:
                return total > best_primary
            return score + s.slack < best_primary

        def push(g, t, position, need, picks, bits, cw, cs, sw, snt, sst, tags, days):
            nonlocal sequence
            bound = self._bound(g, t, objective, position, need, cw, cs, sw, snt, sst, tags, days)
            if bound is None or beaten(bound[1], bound[2]):
                p.pruned += 1
                return
            sequence += 1
            heapq.heappush(heap, (-bound[0], sequence, bound[1], bound[2], g, position, need, picks, bits,
                                  cw, cs, sw, snt, sst, tags, days))

        for g in s.groups:
            t = self._tables(g, objective)
            days = () if track_days else None
            masks = g.fixed_strict if spread else g.fixed_relaxed
            feasible = True
            if track_days:
                for k in range(len(s.fixed)):
                    placed = _assign(tuple(m & self.allowed for m in masks[:k]), days, masks[k] & self.allowed,
                                     g.day_order)
                    if placed is None:
                        if spread:
                            days = None  # the locked outings alone cannot spread: only the weak bound holds
                            break
                        feasible = False  # relaxed pace: no day for a locked outing means no schedule at all
                        break
                    days = placed
            if not feasible:
                continue
            fixed_rc = sum(g.fixed_rc)
            fixed_rm = sum(g.fixed_rm)
            if objective == _COST:
                rate, fit, minute = 1.0, 0.0, 0.0
            else:
                rate = s.w("budget") / budget if objective == _BALANCED else 0.0
                fit, minute = 1.0, self.per_minute
            sw = fit * self.fixed_base - rate * self.fixed_mc
            snt = sw - rate * fixed_rc
            sst = snt - minute * 2 * fixed_rm
            push(g, t, 0, self.free, (), 0, self.fixed_mc, self.fixed_mc + fixed_rc, sw, snt, sst,
                 self.fixed_tags, days)

        while heap:
            (_, _, score, total, g, position, need, picks, bits, cw, cs, sw, snt, sst, tags, days) = heapq.heappop(heap)
            if beaten(score, total):
                p.pruned += 1
                if self.exact_order:
                    p.pruned += len(heap)
                    heap.clear()
                    break
                continue
            if pops >= NODE_BUDGET or p.enumerated - evals_start >= self.eval_budget:
                self.truncated = True
                break
            pops += 1
            t = self._tables(g, objective)

            if need == 0:
                found = self._leaf(g, objective, picks, cw, cs, days, shown, best)
                if found is not None:
                    best = found
                    key = found[0]
                    best_primary = key[0] if objective == _COST else -key[0]
                continue

            cores = t["cores"]
            masks = g.strict if spread else g.relaxed
            weak, no_travel, strong = t["weak"], t["no_travel"], t["strong"]
            cost_weak, cost_strong = t["cost_weak"], t["cost_strong"]
            for k in cores[position]:
                if s.conflict[k] & bits:
                    continue
                child_days = days
                if track_days and days is not None:
                    held = tuple(m & self.allowed for m in (g.fixed_strict if spread else g.fixed_relaxed))
                    held += tuple(masks[j] & self.allowed for j in picks)
                    child_days = _assign(held, days, masks[k] & self.allowed, g.day_order)
                    if child_days is None and not spread:
                        p.pruned += 1  # relaxed pace: this set can never be scheduled
                        continue
                push(g, t, position + 1, need - 1, picks + (k,), bits | 1 << k, cw + cost_weak[k],
                     cs + cost_strong[k], sw + weak[k], snt + no_travel[k], sst + strong[k],
                     tags | s.item_stats[k]["tags"], child_days)
            if len(cores) - position - 1 >= need:
                push(g, t, position + 1, need, picks, bits, cw, cs, sw, snt, sst, tags, days)
        return best

    def _leaf(self, g, objective, picks, cw, cs, days, shown, best):
        """Evaluate one complete outing set; returns the new best entry or None."""
        s, p = self.s, self.p
        chosen = sorted(
            [(stats["id"], offer, stats, rc, rm) for offer, stats, rc, rm in
             zip(s.fixed, s.fixed_stats, g.fixed_rc, g.fixed_rm)]
            + [(s.item_stats[k]["id"], s.items[k], s.item_stats[k], g.rc[k], g.rm[k]) for k in picks],
            key=lambda entry: entry[0],
        )
        experiences = [entry[1] for entry in chosen]
        exp_ids = tuple(entry[0] for entry in chosen)
        signature = (g.prop, tuple(sorted(entry[2]["profile"] for entry in chosen)))
        if signature in shown:
            return None

        certain = self.regime == "alone" or (self.regime == "spread" and days is not None)
        if certain:
            lb_transport = cs - cw
            lb_travel = 2 * sum(entry[4] for entry in chosen)
        else:
            lb_transport = sum(sorted(entry[3] for entry in chosen)[:self.k_days])
            lb_travel = 2 * sum(sorted(entry[4] for entry in chosen)[:self.k_days])

        best_key = best[0] if best is not None else None
        hotels = g.cost_hotels if objective == _COST else [(c, h) for c, _, _, _, h in g.fit_hotels]
        alive = []
        for cost, hotel in hotels:
            lb_total = cost + cw + lb_transport
            if lb_total > s.budget:
                continue
            if best_key is not None:
                bound = self._key(objective, hotel, experiences, exp_ids, lb_total, lb_travel, bound=True)
                if bound >= best_key:
                    continue
            alive.append((cost, hotel))
        if not alive:
            p.pruned += 1
            return None

        ground = s.evaluate(g, experiences, exp_ids)
        if ground is None:
            return None
        activities, transport, travel = ground
        found = None
        for cost, hotel in alive:
            total = cost + activities + transport
            if total > s.budget:
                continue
            key = self._key(objective, hotel, experiences, exp_ids, total, travel, bound=False)
            if best_key is None or key < best_key:
                best_key = key
                found = (key, g, hotel, experiences, signature)
        return found

    def _key(self, objective, hotel, experiences, exp_ids, total, travel, *, bound):
        """The ranking key `_OBJECTIVE_SPECS[objective]` gives this package, or its lower bound."""
        breakdown, _ = self.p._fit(hotel, experiences, total, travel)
        fit = round(sum(breakdown.values()), 2)
        selection = (hotel["id"], exp_ids)
        if objective == _COST:
            return total, -fit, selection
        if objective == _BALANCED:
            return -fit, total, -fit, selection
        non_budget = sum(breakdown[name] for name in breakdown if name != "budget")
        return -(non_budget + (1e-9 if bound else 0.0)), -fit, total, -fit, selection


def supported() -> bool:
    """The bounds are written for the three shipped objectives, in their shipped order."""
    return [spec[0] for spec in _OBJECTIVE_SPECS] == ["Budget Optimized", "Balanced", "Experience First"]


def search_top_options(planner, count, properties, locks=(), seeds=()):
    """Drop-in for `_top_options(planner.search(count, locks), ...)` with no enumeration cap or prefilter.

    When a work budget runs out, the packages already found are returned with `planner.optimality_scope`
    set to "timeout_limited": they are real, bookable packages, just not a proven optimum. `planner.truncated`
    is set only when the budget ran out before any package was found, so feasibility itself is unknown.

    `seeds` are plans already known to be feasible for these preferences and locks (the heuristic search's
    answer); the result is never worse than them for the objective each is best at.
    """
    space = _Space(planner, properties, locks)
    if not space.ok:
        return [], None
    known = []
    for plan in seeds:
        hotel = planner.hotels.get(plan["hotel"]["id"])
        experiences = [planner.experiences.get(e["id"]) for e in plan["experiences"]]
        if hotel is not None and all(e is not None for e in experiences):
            known.append((hotel, sorted(experiences, key=lambda e: e["id"])))
    cut = False
    top = min(count, len(space.core_ids) + len(space.fixed))
    for size in range(top, max(1, len(space.fixed)) - 1, -1):
        run = _Run(space, size)
        shown, plans = set(), []
        for objective, (label, _, explanation) in enumerate(_OBJECTIVE_SPECS):
            found = run.solve(objective, shown, known)
            if found is None:
                break
            _, _, hotel, experiences, signature = found
            plan = planner.plan(hotel, experiences, space.locks, search=True)
            if plan is None:  # cannot happen: the key above came from this exact schedule and price
                continue
            shown.add(signature)
            plan["label"] = label
            plan["explanations"].insert(0, explanation)
            plans.append(plan)
        if run.truncated and planner.optimality_scope == "exact":
            planner.optimality_scope = "timeout_limited"
        if plans:
            return plans, min(plans, key=_obj_balanced, default=None)
        cut = cut or run.truncated  # a larger trip may exist; smaller ones are still tried below
    if cut:
        planner.truncated = True
    return [], None
