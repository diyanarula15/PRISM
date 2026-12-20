"""Trip-scoped preferences and the destination choices offered on the results page."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.rules.request import resolve_country


class TripPreferences(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, str_strip_whitespace=True)

    style: Literal["BALANCED", "BACKPACKING", "RELAXED"] = "BALANCED"
    city_count: int | None = Field(default=None, gt=0)
    must_visit_id: str | None = Field(default=None, min_length=1, max_length=200)
    stay: Literal["ANY", "VALUE", "HOSTEL", "COMFORT"] = "ANY"


def matches_stay(hotel: dict, stay: str) -> bool:
    if stay == "HOSTEL":
        # This catalog has no property-type field. Never infer a hostel from its price or stars.
        return bool(re.search(r"\bhostel\b", hotel.get("name") or "", re.I))
    if stay == "COMFORT":
        stars = hotel.get("stars")
        return type(stars) in (int, float) and stars >= 4
    return stay in ("ANY", "VALUE")


def _destination(trip, catalog):
    country = resolve_country(trip.destination_country, catalog)
    cities = [city["name"] for city in country["cities"]]
    minimum = catalog.catalog.destinations["rules"]["min_nights_per_city"]
    return cities, min(len(cities), trip.nights // minimum)


def _hostel_cities(cities, catalog):
    return [city for city in cities if any(
        matches_stay(hotel, "HOSTEL") for hotel in catalog.indexes.hotels_by_city.get(city, ())
    )]


def parse_preferences(raw, trip, catalog) -> TripPreferences | None:
    if raw is None:
        return None
    try:
        prefs = TripPreferences.model_validate(raw)
    except ValidationError as exc:
        raise ValueError("Choose a travel style, city count, attraction and stay from the available options.") from exc
    if prefs == TripPreferences():
        return None
    cities, maximum = _destination(trip, catalog)
    if prefs.city_count and prefs.city_count > maximum:
        raise ValueError(f"Choose up to {maximum} {'city' if maximum == 1 else 'cities'} for this trip.")
    attraction = catalog.indexes.attractions_by_id.get(prefs.must_visit_id)
    if prefs.must_visit_id and (not attraction or attraction["city"] not in cities):
        raise ValueError("Choose an attraction in your destination.")
    if prefs.stay == "HOSTEL":
        available = _hostel_cities(cities, catalog)
        if len(available) < (prefs.city_count or 1) or (attraction and attraction["city"] not in available):
            raise ValueError("There aren't hostel listings in enough of these cities. Try a value stay.")
    return prefs


def personalization_settings(trip, catalog, preferences) -> dict:
    cities, maximum = _destination(trip, catalog)
    return {
        "max_cities": maximum,
        "hostel_cities": _hostel_cities(cities, catalog),
        "attractions": [
            {"attraction_id": a["attraction_id"], "name": a["name"], "city": city}
            for city in cities
            for a in sorted(catalog.indexes.attractions_by_city.get(city, ()), key=lambda a: a["name"])
        ],
        "applied": preferences.model_dump() if preferences else None,
    }
