"""Pydantic models. TripRequest is validated against the loaded catalog; package change commands
(Phase 5) are a strict discriminated union on `kind`."""

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    TypeAdapter,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.catalog.load import load_catalog
from app.rules.request import check_request, resolve_country


def max_travelers() -> int:
    """Largest party any flight can seat (children need seats)."""
    return max(f["seats_left"] for f in load_catalog().catalog.flights)


class TripRequest(BaseModel):
    departure_airport: str
    destination_country: str
    start_date: date
    nights: int
    adults: int = Field(ge=1)
    children_ages: list[int] = []
    budget: int = Field(gt=0)

    @model_validator(mode="after")
    def check_against_catalog(self, info: ValidationInfo):
        data = (info.context or {}).get("catalog") or load_catalog()
        self.departure_airport = self.departure_airport.strip().upper()
        country = resolve_country(self.destination_country, data)
        if country is not None:
            self.destination_country = country["code"]

        violations = check_request(
            {
                "departure_airport": self.departure_airport,
                "destination_country": self.destination_country,
                "start_date": self.start_date,
                "nights": self.nights,
                "adults": self.adults,
                "children_ages": self.children_ages,
                "budget": self.budget,
            },
            data,
        )
        if violations:
            raise ValueError("; ".join(v.message for v in violations))

        cap = max(f["seats_left"] for f in data.catalog.flights)
        if self.adults + len(self.children_ages) > cap:
            raise ValueError(f"at most {cap} travelers (every traveler needs a flight seat)")
        return self


# ------------------------------------------------------------------ package change commands (Phase 5)
#
# One strict model per kind. Every command names its target by a stable id (stay id, leg id, item
# id, or the logical flight slot implied by the kind), never by a position in a list. Unknown fields
# are refused, so a client cannot send prices, totals or availability claims: the server computes
# all of them from the catalog.

CHANGE_ARRIVAL_FLIGHT = "CHANGE_ARRIVAL_FLIGHT"
CHANGE_RETURN_FLIGHT = "CHANGE_RETURN_FLIGHT"
CHANGE_HOTEL = "CHANGE_HOTEL"
CHANGE_AIRPORT_TRANSFER = "CHANGE_AIRPORT_TRANSFER"
CHANGE_INTERCITY_TRANSFER = "CHANGE_INTERCITY_TRANSFER"
ADD_ATTRACTION = "ADD_ATTRACTION"
REMOVE_ATTRACTION = "REMOVE_ATTRACTION"
ARRIVAL_DELAY = "ARRIVAL_DELAY"   # Phase 5B: a HYPOTHETICAL later landing of the arrival flight
ADD_ATTRACTIONS = "ADD_ATTRACTIONS"        # one preview and one atomic apply for 1..8 additions
REMOVE_ATTRACTIONS = "REMOVE_ATTRACTIONS"  # one preview and one atomic apply for 1..10 removals
CHANGE_CITY_PLAN = "CHANGE_CITY_PLAN"
CHANGE_KINDS = (CHANGE_ARRIVAL_FLIGHT, CHANGE_RETURN_FLIGHT, CHANGE_HOTEL, CHANGE_AIRPORT_TRANSFER,
                CHANGE_INTERCITY_TRANSFER, ADD_ATTRACTION, REMOVE_ATTRACTION, ARRIVAL_DELAY,
                ADD_ATTRACTIONS, REMOVE_ATTRACTIONS, CHANGE_CITY_PLAN)
DELAY_MINUTES = (60, 120, 180, 240)
MAX_BATCH_ADDITIONS = 8
MAX_BATCH_REMOVALS = 10

_HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
_YMD = re.compile(r"\d{4}-\d{2}-\d{2}")


def _clock(value):
    if not isinstance(value, str) or not _HHMM.fullmatch(value.strip()):
        raise ValueError("must be a local time as HH:MM, for example 10:00")
    return value.strip()


def _calendar_day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not _YMD.fullmatch(value.strip()):
        raise ValueError("must be a date as YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError("is not a real calendar date") from None


Id = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200)]
Clock = Annotated[str, BeforeValidator(_clock)]
CalendarDay = Annotated[date, BeforeValidator(_calendar_day)]


class _Change(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    base_version: StrictInt = Field(ge=1)   # the package version the traveler is looking at


class CityPlanStop(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    # The catalog identifies cities by their exact name, not by a separate numeric ID.
    city_id: Id
    nights: StrictInt = Field(ge=1)


class ChangeCityPlan(_Change):
    kind: Literal["CHANGE_CITY_PLAN"]
    city_plan: list[CityPlanStop] = Field(min_length=1, max_length=20)


class ChangeArrivalFlight(_Change):
    kind: Literal["CHANGE_ARRIVAL_FLIGHT"]
    flight_id: Id                           # target: the arrival flight slot (flight:arrival)


class ChangeReturnFlight(_Change):
    kind: Literal["CHANGE_RETURN_FLIGHT"]
    flight_id: Id                           # target: the return flight slot (flight:return)


class ChangeHotel(_Change):
    kind: Literal["CHANGE_HOTEL"]
    stay_id: Id                             # target: stay:<city>:<check-in>:<check-out>
    hotel_id: Id
    room_id: Id


class ChangeAirportTransfer(_Change):
    kind: Literal["CHANGE_AIRPORT_TRANSFER"]
    item_id: Id                             # target: leg:arrival | leg:departure
    transfer_id: Id


class ChangeIntercityTransfer(_Change):
    kind: Literal["CHANGE_INTERCITY_TRANSFER"]
    item_id: Id                             # target: leg:<from>><to>:<date>
    transfer_id: Id
    pickup: Clock | None = None             # optional departure time; else the engine finds a slot


class AddAttraction(_Change):
    kind: Literal["ADD_ATTRACTION"]
    date: CalendarDay
    attraction_id: Id
    offer_id: Id | None = None
    preferred_start: Clock | None = None    # a preference: the visit never displaces another one


class RemoveAttraction(_Change):
    kind: Literal["REMOVE_ATTRACTION"]
    item_id: Id                             # target: visit:<attraction id>


class AttractionAddition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    attraction_id: Id
    offer_id: Id | None = None
    date: CalendarDay
    preferred_start: Clock | None = None


def _no_repeats(values, what: str):
    repeated = sorted({v for v in values if values.count(v) > 1})
    if repeated:
        raise ValueError(f"each {what} may appear once; repeated: {', '.join(repeated)}")
    return values


class AddAttractions(_Change):
    """Several attractions in one change. The engine places them in order against one set of
    constraints and refuses the whole batch if any one of them cannot be placed."""
    kind: Literal["ADD_ATTRACTIONS"]
    additions: list[AttractionAddition] = Field(min_length=1, max_length=MAX_BATCH_ADDITIONS)

    @field_validator("additions")
    @classmethod
    def _unique_attractions(cls, additions):
        _no_repeats([a.attraction_id for a in additions], "attraction")
        return additions


class RemoveAttractions(_Change):
    kind: Literal["REMOVE_ATTRACTIONS"]
    item_ids: list[Id] = Field(min_length=1, max_length=MAX_BATCH_REMOVALS)  # visit:<attraction id>

    @field_validator("item_ids")
    @classmethod
    def _unique_items(cls, item_ids):
        _no_repeats(item_ids, "visit")
        return item_ids


class ArrivalDelay(_Change):
    """Simulate the saved arrival flight landing `delay_minutes` later. Targets flight:arrival only.
    The delay itself is never saved: applying it saves only the resulting real schedule repairs."""
    kind: Literal["ARRIVAL_DELAY"]
    delay_minutes: Literal[60, 120, 180, 240]


ChangeCommand = Annotated[
    ChangeArrivalFlight | ChangeReturnFlight | ChangeHotel | ChangeAirportTransfer
    | ChangeIntercityTransfer | AddAttraction | RemoveAttraction | AddAttractions
    | RemoveAttractions | ArrivalDelay | ChangeCityPlan,
    Field(discriminator="kind"),
]
CHANGE_COMMAND = TypeAdapter(ChangeCommand)
