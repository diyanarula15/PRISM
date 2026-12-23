"""Orchestration of package changes: parse a change body, preview it, apply it, list options.

No rule or pricing logic lives here: the engine (app.engine.change.propose_change) decides what a change
does, app.services.change_view words it, app.services.itinerary shows the proposed package and
app.repositories.packages stores it. The client's proposal is never trusted: apply recomputes the change
on the stored package inside the write transaction.
"""

import hashlib
import json
from collections import Counter
from dataclasses import asdict, replace
from typing import Any

from pydantic import ValidationError

from app.engine.change import dependency_impact, propose_change, target_item_id
from app.lib.money import rupees
from app.models import CHANGE_ARRIVAL_FLIGHT, CHANGE_COMMAND, CHANGE_HOTEL, CHANGE_RETURN_FLIGHT
from app.repositories import packages as repo
from app.engine.personalization import broken_preferences, saved_preferences
from app.engine.repair import ChangeProposal
from app.engine.schedule import find_start, make_room, transfer_blocks
from app.lib.time import date_range, parse_date
from app.prism.holiday_hotels import with_city_rooms, with_rooms
from app.prism.holiday_offers import for_package, offers_for, resolve, tour_record, with_flights
from app.rules.common import EDITED, Party, Violation
from app.services import alternatives as alt
from app.services import prism_air
from app.services.change_view import batch_headline, changed_item_view, headline, violation_view
from app.services.itinerary import present_package
from app.services.photos import sightseeing_photo_url

GENERAL = "request"
INVALID_MESSAGE = "This change request is not valid."
EXTRA_FIELD = "{name} is not accepted: prices, availability and schedules are always computed by the server."


class InvalidChange(Exception):
    def __init__(self, errors: list[dict]):
        super().__init__("invalid change request")
        self.errors = errors  # [{"field", "rule", "message"}]

    def payload(self) -> dict:
        field_errors: dict[str, list[str]] = {}
        for e in self.errors:
            field_errors.setdefault(e["field"], []).append(e["message"])
        return {
            "status": "INVALID_CHANGE_REQUEST",
            "error": "INVALID_CHANGE_REQUEST",
            "message": INVALID_MESSAGE,
            "field_errors": field_errors,
            "errors": self.errors,
            "reasons": list(dict.fromkeys(e["message"] for e in self.errors)),
        }


class PreviewOutdated(Exception):
    """The recomputed change differs from the preview the client saw."""


class InvalidCityPlan(InvalidChange):
    def payload(self):
        body = super().payload()
        return {**body, "status": "INVALID_CITY_PLAN", "error": "INVALID_CITY_PLAN",
                "message": "The selected city plan is not valid."}


def _tickets(command):
    return [(a.attraction_id, a.date.isoformat(), a.offer_id, None)
            for a in getattr(command, "additions", [command]) if getattr(a, "offer_id", None)]


def _is_live_flight(command) -> bool:
    return command.kind in (CHANGE_ARRIVAL_FLIGHT, CHANGE_RETURN_FLIGHT) and command.flight_id.startswith("TBO-")


def _flight_search(pkg, direction: str) -> tuple:
    """What TBO is asked for one leg: the route, day and party, never the traveler or the holiday."""
    leg = pkg.arrival_flight if direction == "arrival" else pkg.return_flight
    return leg.from_airport, leg.to_airport, leg.departure.date(), pkg.adults, tuple(pkg.child_ages)


def live_flights(stored, direction: str, catalog) -> dict:
    """Every TBO fare for one leg, best first, each with the change that books it or why it cannot join this holiday."""
    pkg = stored.package
    leg = pkg.arrival_flight if direction == "arrival" else pkg.return_flight
    kind = CHANGE_ARRIVAL_FLIGHT if direction == "arrival" else CHANGE_RETURN_FLIGHT
    travelers = pkg.adults + len(pkg.child_ages)
    result = prism_air.search_air(*_flight_search(pkg, direction))
    held = for_package(catalog, pkg)
    for option in result["options"]:
        lands = option["arrive"][:10]
        problem = None
        option["current"] = option["id"] == leg.flight_id
        if option["fare_inr"] is None:
            problem = "No confirmed fare in rupees."
        elif option["seats_left"] is None or option["seats_left"] < travelers:
            problem = "Not enough seats for your party."
        elif direction == "arrival" and lands != pkg.plan.start_date.isoformat():
            problem = f"Lands on {parse_date(lands):%-d %B}, after your holiday starts."
        option["price_difference_inr"] = None if option["fare_inr"] is None else option["fare_inr"] - leg.price
        option["also_changes"] = []
        command = {"kind": kind, "flight_id": option["id"]}
        if not problem and not option["current"]:
            # The whole holiday is planned again with this flight, so a flight that breaks it never looks bookable.
            proposal = propose_change(pkg, CHANGE_COMMAND.validate_python({"base_version": stored.version, **command}), with_flights(held, [option]))
            if proposal.valid:
                option["price_difference_inr"] = proposal.price_difference
                option["also_changes"] = [changed_item_view(c, held)["summary"] for c in proposal.automatic_repairs]
            else:
                problem = headline(proposal.violations, held)
        option["problem"] = None if option["current"] else problem
        option["command"] = None if option["problem"] or option["current"] else command
    return {**result, "options": prism_air.rank(result["options"], travelers)}


def _propose(stored, command, catalog):
    if _is_live_flight(command):
        direction = "arrival" if command.kind == CHANGE_ARRIVAL_FLIGHT else "return"
        offer = prism_air.find_offer(command.flight_id, *_flight_search(stored.package, direction))
        if offer is None:
            problem = Violation("R-FLT-LIVE", "This TBO fare is no longer held. Search TBO again and pick a flight.")
            return ChangeProposal(False, None, [problem], [], [], stored.package.total, None, None, None)
        catalog = with_flights(catalog, [offer])
    if command.kind == CHANGE_HOTEL:
        plan = stored.package.plan
        catalog = with_rooms(catalog, [command.room_id], plan.start_date, plan.end_date)
    if command.kind == "CHANGE_CITY_PLAN":
        from app.services.city_plans import propose_city_plan
        return propose_city_plan(stored, command, catalog)
    if tickets := _tickets(command):
        pkg = stored.package
        catalog = resolve(catalog, Party(pkg.adults, tuple(pkg.child_ages)), tickets)
        if catalog is None:
            problem = Violation("R-ATT-OFFER", "A selected supplier ticket is unavailable for this date or party. Choose another offer.")
            return ChangeProposal(False, None, [problem], [], [], pkg.total, None, None, None)
    return propose_change(stored.package, command, catalog)


def _target(command):
    return "city-plan" if command.kind == "CHANGE_CITY_PLAN" else target_item_id(command)


def _route_metadata(proposal):
    if not hasattr(proposal, "city_changes"):
        return {}
    return {"status": proposal.status, "search_complete": proposal.search_complete,
            "city_changes": proposal.city_changes, "preserved_items": proposal.preserved_items}


class ChangeInvalid(Exception):
    def __init__(self, message: str, violations: list[dict]):
        super().__init__(message)
        self.message, self.violations = message, violations


def parse_change(body: Any):
    """The validated command for a request body, or InvalidChange with one entry per problem."""
    if not isinstance(body, dict):
        raise InvalidChange(
            [
                {
                    "field": GENERAL,
                    "rule": "R-CHG-0",
                    "message": "Send the change as a JSON object.",
                }
            ]
        )
    try:
        return CHANGE_COMMAND.validate_python(body)
    except ValidationError as e:
        errors = []
        for err in e.errors():
            loc = [str(p) for p in err["loc"]]
            if len(loc) > 1 or (loc and loc[0].isupper() and "_" in loc[0]):
                loc = loc[1:]  # the first element is the union tag
            field = ".".join(loc) or "kind"
            if err["type"] == "model_attributes_type":
                field, message = GENERAL, "Send the change as a JSON object."
            elif err["type"] == "extra_forbidden":
                message = EXTRA_FIELD.format(name=field)
            elif err["type"] in ("union_tag_invalid", "union_tag_not_found"):
                field, message = (
                    "kind",
                    "kind must be one of the supported change kinds.",
                )
            elif err["type"] == "missing":
                message = f"{field} is required."
            else:
                message = err["msg"].removeprefix("Value error, ")
                message = f"{field}: {message[:1].lower()}{message[1:]}"
            errors.append({"field": field, "rule": "R-CHG-REQ", "message": message})
        raise InvalidChange(errors) from None


def preview_token(base_version: int, package) -> str:
    text = json.dumps(
        {"base_version": base_version, "package": repo.package_to_dict(package)},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(text.encode()).hexdigest()


def _valid_message(proposal, catalog, lead: str | None = None) -> str:
    diff = proposal.price_difference or 0
    if diff > 0:
        text = f"This change adds {rupees(diff)} to the package total."
    elif diff < 0:
        text = f"This change saves {rupees(-diff)} on the package total."
    else:
        text = "This change does not change the package total."
    n = len(proposal.automatic_repairs)
    if n:
        text += f" It also changes {n} other item{'s' if n != 1 else ''} automatically."
    return f"{lead} {text}" if lead else text


def _views(items, catalog) -> list[dict]:
    return [changed_item_view(c, catalog) for c in items]


def preview(stored, command, catalog) -> dict:
    """The full, never-saved result of `command` on the stored package (valid or not)."""
    proposal = _propose(stored, command, catalog)
    names = for_package(catalog, stored.package, proposal.proposed_package)
    target = _target(command)
    base = {
        "package_id": stored.id,
        "base_version": command.base_version,
        "kind": command.kind,
        "target_item_id": target,
        **_route_metadata(proposal),
    }
    budget = stored.package.budget
    violations = [violation_view(v, names) for v in proposal.violations]
    if not proposal.valid or proposal.proposed_package is None:
        return {
            "valid": False,
            **base,
            "message": headline(proposal.violations, names),
            "proposed_package": None,
            "old_total_inr": proposal.old_total,
            "new_total_inr": None,
            "price_difference_inr": None,
            "budget_inr": budget,
            "budget_remaining_inr": None,
            "over_budget_inr": None,
            "changed_items": [],
            "automatic_repairs": [],
            "warnings": list(proposal.warnings),
            "violations": violations,
            "broken_preferences": [],
            "rechecked": [],
            "preview_token": None,
        }
    proposed = proposal.proposed_package
    shown = replace(
        stored,
        package=proposed,
        total_inr=proposed.total,
        validation_mode=EDITED,
    )
    remaining = budget - proposed.total
    return {
        "valid": True,
        **base,
        "message": _valid_message(proposal, catalog, batch_headline(command, proposal.changed_items)),
        "proposed_package": present_package(shown, names),
        "old_total_inr": proposal.old_total,
        "new_total_inr": proposal.new_total,
        "price_difference_inr": proposal.price_difference,
        "budget_inr": budget,
        "budget_remaining_inr": max(remaining, 0),
        "over_budget_inr": max(-remaining, 0),
        "changed_items": _views(proposal.changed_items, names),
        "automatic_repairs": _views(proposal.automatic_repairs, names),
        "warnings": list(proposal.warnings),
        "violations": violations,
        "broken_preferences": broken_preferences(saved_preferences(stored.request), stored.package, proposed, names),
        "rechecked": _rechecked(stored.package, command),
        "preview_token": preview_token(command.base_version, proposed),
    }


def _rechecked(package, command) -> list[str]:
    if command.kind == "CHANGE_CITY_PLAN":
        return ["city sequence", "night allocation", "flights", "hotels", "transfers", "attractions", "pricing"]
    impact = dependency_impact(package, command)
    return list(impact.recheck) if impact is not None else []


def split_token(body: Any) -> tuple[Any, Any]:
    """(body without preview_token, the token or None)."""
    if isinstance(body, dict) and "preview_token" in body:
        rest = {k: v for k, v in body.items() if k != "preview_token"}
        return rest, body["preview_token"]
    return body, None


def apply(package_id: str, command, token: str | None, catalog):
    """Recompute and save inside one transaction. Returns (saved StoredPackage, change summary).

    Raises PackageNotFound / PackageLocked / VersionConflict (from the repository), PreviewOutdated
    when `token` is given and differs, ChangeInvalid when the change breaks a rule.
    """
    outcome: dict = {}

    def change_fn(stored):
        if (command.kind == "CHANGE_CITY_PLAN" or _tickets(command) or _is_live_flight(command)) and not token:
            raise PreviewOutdated()
        proposal = _propose(stored, command, catalog)
        if not proposal.valid or proposal.proposed_package is None:
            failed = for_package(catalog, stored.package)
            raise ChangeInvalid(
                headline(proposal.violations, failed),
                [violation_view(v, failed) for v in proposal.violations],
            )
        if token is not None and token != preview_token(
            command.base_version, proposal.proposed_package
        ):
            raise PreviewOutdated()
        outcome["proposal"] = proposal
        outcome["names"] = for_package(catalog, stored.package, proposal.proposed_package)
        return proposal.proposed_package

    saved = repo.modify_package(package_id, command.base_version, change_fn)
    proposal = outcome["proposal"]
    names = outcome["names"]
    change = {
        "kind": command.kind,
        "target_item_id": _target(command),
        "previous_version": command.base_version,
        "version": saved.version,
        "old_total_inr": proposal.old_total,
        "new_total_inr": proposal.new_total,
        "price_difference_inr": proposal.price_difference,
        "changed_items": _views(proposal.changed_items, names),
        "automatic_repairs": _views(proposal.automatic_repairs, names),
        "warnings": list(proposal.warnings),
        **_route_metadata(proposal),
    }
    return saved, change


def check_day(pkg, catalog, attraction_id: str, date: str, tickets: list[dict]) -> None:
    """Mark the tickets that cannot fit the day, even when its other visits move to make room."""
    day = parse_date(date)
    records = catalog.indexes.attractions_by_id
    blocks = transfer_blocks(pkg.plan, pkg.arrival_transfer, pkg.intercity, pkg.departure_transfer)
    others = [(records[v.attraction_id], v.start) for v in pkg.visits if v.start.date() == day and v.attraction_id != attraction_id]
    taken = blocks + [(v.start, v.end) for v in pkg.visits if v.attraction_id != attraction_id]
    for ticket in tickets:
        rec = catalog.indexes.attractions_by_id.get(attraction_id) or tour_record(attraction_id, ticket)
        visit = dict(rec, visit_minutes=ticket["duration_minutes"], open_from=ticket["open_from"], open_until=ticket["open_until"])
        ticket["moves_others"] = not ticket["unavailable_reason"] and find_start(visit, day, taken) is None
        if ticket["moves_others"] and make_room(visit, day, blocks, others) is None:
            ticket["unavailable_reason"] = "This tour does not fit your day."


def tour_days(stored, catalog) -> dict[str, list[str]]:
    """Each supplier ticket that can join this holiday, with the days it fits.
    First the days that move no other visit, then the least busy ones."""
    pkg = stored.package
    if stored.status != repo.PLANNED:
        return {}
    catalog = for_package(catalog, pkg)
    party = Party(pkg.adults, tuple(pkg.child_ages))
    visits = Counter(v.start.date() for v in pkg.visits)
    held = {(v.offer_details or {}).get("offer_id") for v in pkg.visits}
    days = [(day, s.city) for s in pkg.plan.stays for day in date_range(s.check_in, s.nights)]
    found: dict[str, list[tuple]] = {}
    for day, city in days:
        for aid, tickets in offers_for(catalog, city, day.isoformat(), party).items():
            check_day(pkg, catalog, aid, day.isoformat(), tickets)
            for ticket in tickets:
                if not ticket["unavailable_reason"] and ticket["offer_id"] not in held:
                    found.setdefault(ticket["offer_id"], []).append((ticket["moves_others"], visits[day], day.isoformat()))
    return {offer_id: [day for *_, day in sorted(fits)] for offer_id, fits in found.items()}


def options(stored, query: dict, catalog) -> dict:
    """The alternatives body for a GET /options query. Raises alt.OptionsRequestError."""
    kind = query.get("kind")
    if kind not in alt.OPTION_KINDS:
        raise alt.OptionsRequestError(
            "kind", "kind must be one of: " + ", ".join(alt.OPTION_KINDS) + "."
        )
    catalog = for_package(catalog, stored.package)
    target = query.get("stay_id") if kind == "hotel" else query.get("item_id")
    if stay := next((s for s in stored.package.plan.stays if kind == "hotel" and s.stay_id == target), None):
        catalog = with_city_rooms(catalog, stay.city, stay.check_in, stay.nights)
    body = alt.options_response(
        stored.package, kind, target, catalog, query.get("date"), stay_preference=saved_preferences(stored.request).stay
    )
    if kind == "attraction" and body["alternatives"]:
        pkg = stored.package
        party = Party(pkg.adults, tuple(pkg.child_ages))
        city = body["alternatives"][0]["details"]["city"]
        choices = offers_for(catalog, city, body["date"], party)
        for aid, tickets in choices.items():
            if aid.startswith("PRISM-") and tickets:
                body["alternatives"].append(asdict(alt.Alternative(
                    catalog_id=aid, name=tickets[0]["landmark"], valid=False,
                    item_price_inr=None, proposed_total_inr=None,
                    package_price_difference_inr=None, budget_remaining_inr=None,
                    details={"city": city, "date": body["date"], "category": tickets[0]["category"],
                             "supplier_only": True, "image_url": sightseeing_photo_url(tickets[0]["landmark"])},
                    command={"kind": "ADD_ATTRACTION", "date": body["date"], "attraction_id": aid},
                )))
        planned = {v.attraction_id: v for v in pkg.visits}
        for option in body["alternatives"]:
            own = planned.get(option["catalog_id"])
            held = (own.offer_details or {}).get("offer_id") if own and own.start.date().isoformat() == body["date"] else None
            tickets = choices[option["catalog_id"]]
            check_day(pkg, catalog, option["catalog_id"], body["date"], tickets)
            for ticket in tickets:
                if ticket["offer_id"] == held:
                    ticket["unavailable_reason"] = "Already in this holiday."
            tickets.sort(key=lambda t: bool(t["unavailable_reason"]))
            if tickets and not tickets[0]["unavailable_reason"]:
                body["message"] = None
            if option["details"].get("supplier_only") and tickets and all(t["unavailable_reason"] for t in tickets):
                option["reasons"] = [tickets[0]["unavailable_reason"]]
            option["details"]["supplier_offers"] = tickets

        def supplier_rank(option):
            prices = [t["price_inr"] for t in option["details"]["supplier_offers"] if not t["unavailable_reason"]]
            return (not prices, min(prices) if prices else 0, option["name"])

        catalogue = [o for o in body["alternatives"] if not o["details"].get("supplier_only")]
        supplier = [o for o in body["alternatives"] if o["details"].get("supplier_only")]
        body["alternatives"] = catalogue + sorted(supplier, key=supplier_rank)
    return {"package_id": stored.id, "version": stored.version, **body}
