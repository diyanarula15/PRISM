"""Shared PRISM request contracts. All money is exact integer INR; times are destination-local minutes."""
from typing import Annotated, Any, Literal
from datetime import date
import math
import re
from pydantic import BaseModel, Field, ConfigDict, StrictInt, StringConstraints, field_validator, model_validator

from app.prism.normalize import MAX_SAFE_INTEGER, normalize_amenity


OfferId = Annotated[str, StringConstraints(min_length=1, max_length=100)]
ShortLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]

DestinationName = Literal['Bali', 'Bangkok', 'Singapore', 'Dubai', 'Kyoto', 'Jaipur']
InterestTag = Literal[
    'nature', 'culture', 'relaxation', 'adventure',
    'food', 'history', 'shopping', 'nightlife', 'family', 'architecture', 'wellness',
]
AdapterName = Literal[
    'canonical', 'heterogeneous',
    'atlas_nested', 'bazaar_flat', 'meridian_text', 'horizon_gds', 'kaleido_exp', 'nomad_direct',
    'tbo_staging', 'csv_static_hotel',
]
ProvenanceTag = Literal['explicit', 'preset', 'inferred', 'neutral_default']

TRAVEL_DNA_SOFT_KEYS = frozenset({
    'walking_tolerance',
    'crowd_tolerance',
    'convenience_priority',
    'budget_flexibility',
    'comfort_preference',
    'cancellation_importance',
})
TRAVEL_DNA_HARD_KEYS = frozenset({
    'require_refundable',
    'wheelchair_accessible_only',
    'max_walking_distance_m',
    'max_daily_travel_minutes',
})
INTEREST_TAGS = frozenset({
    'nature', 'culture', 'relaxation', 'adventure',
    'food', 'history', 'shopping', 'nightlife', 'family', 'architecture', 'wellness',
})


def _validate_iso_date(value: str) -> str:
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('Use an ISO calendar date, YYYY-MM-DD.')
    parsed = date.fromisoformat(value)
    if not 2000 <= parsed.year <= 2100:
        raise ValueError('Demo dates must be between 2000 and 2100.')
    return value


def _validate_interest_weights(weights: dict[str, float]) -> dict[str, float]:
    cleaned: dict[str, float] = {}
    for key, val in weights.items():
        if key not in INTEREST_TAGS:
            raise ValueError(f"Unknown interest weight key '{key}'.")
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError(f"Interest weight for '{key}' must be a finite number between 0 and 1.")
        if not 0.0 <= float(val) <= 1.0:
            raise ValueError(f"Interest weight for '{key}' must be between 0 and 1.")
        cleaned[key] = round(float(val), 4)
    return cleaned


def _validate_provenance(provenance: dict[str, ProvenanceTag]) -> dict[str, ProvenanceTag]:
    allowed_exact = TRAVEL_DNA_SOFT_KEYS | TRAVEL_DNA_HARD_KEYS | {'pace', 'interests', 'budget', 'flexible_cancellation'}
    for key in provenance:
        if key in allowed_exact:
            continue
        if key.startswith('interest:') and key.split(':', 1)[1] in INTEREST_TAGS:
            continue
        raise ValueError(f"Unknown Travel DNA provenance field '{key}'.")
    return provenance


class HardConstraintsInput(BaseModel):
    """Non-negotiable traveler restrictions that fit scoring can NEVER override (FR-12.03 / AC-12.02)."""
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    require_refundable: bool = False
    wheelchair_accessible_only: bool = False
    max_walking_distance_m: StrictInt | None = Field(default=None, ge=100, le=50000)
    max_daily_travel_minutes: StrictInt | None = Field(default=None, ge=30, le=600)


class TravelDnaInput(BaseModel):
    """Transparent, versioned Travel DNA profile separating soft preferences from hard constraints (Feature #12)."""
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    profile_id: OfferId | None = None
    profile_version: StrictInt | None = Field(default=None, ge=1)
    walking_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    crowd_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    convenience_priority: float | None = Field(default=None, ge=0.0, le=1.0)
    budget_flexibility: float | None = Field(default=None, ge=0.0, le=1.0)
    comfort_preference: float | None = Field(default=None, ge=0.0, le=1.0)
    cancellation_importance: float | None = Field(default=None, ge=0.0, le=1.0)
    interest_weights: dict[InterestTag, float] = Field(default_factory=dict)
    hard_constraints: HardConstraintsInput = Field(default_factory=HardConstraintsInput)
    provenance: dict[str, ProvenanceTag] = Field(default_factory=dict)
    session_only: bool = True

    @field_validator('interest_weights')
    @classmethod
    def check_interest_weights(cls, value):
        return _validate_interest_weights(value)

    @field_validator('provenance')
    @classmethod
    def check_provenance(cls, value):
        return _validate_provenance(value)


class Preferences(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    destination: DestinationName = 'Bali'
    start_date: str = '2027-04-10'
    days: int = Field(default=4, ge=3, le=7)
    adults: int = Field(default=2, ge=1, le=4)
    budget: int = Field(default=65000, ge=1000, le=10000000)
    interests: list[InterestTag] = Field(default_factory=lambda: ['nature', 'culture', 'relaxation'])
    required_amenities: list[ShortLabel] = Field(default_factory=list, max_length=16)
    pace: Literal['relaxed', 'balanced', 'active'] = 'balanced'
    flexible_cancellation: bool = True
    min_quality: float = Field(default=3.0, ge=0, le=5)
    travel_dna: TravelDnaInput | None = None

    @field_validator('required_amenities')
    @classmethod
    def canonical_amenities(cls, values):
        codes = {normalize_amenity(value) for value in values}
        if '' in codes or any(',' in value for value in values):
            raise ValueError('Each required amenity must be a single named property feature.')
        return sorted(codes)

    @field_validator('interests')
    @classmethod
    def deduplicate_interests(cls, value):
        return list(dict.fromkeys(value))

    @field_validator('start_date')
    @classmethod
    def valid_date(cls, value):
        return _validate_iso_date(value)


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hotel_offer_id: OfferId
    experience_offer_ids: list[OfferId] = Field(min_length=1, max_length=12)
    locked_offer_ids: list[OfferId] = Field(default_factory=list, max_length=13)


class RippleRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preferences: Preferences
    selection: Selection
    change_kind: Literal['hotel', 'experience']
    offer_id: OfferId
    replace_offer_id: OfferId | None = None


class IngestRequest(BaseModel):
    """Supplier feed ingestion batch (Feature #01). Individual records are validated & quarantined."""
    model_config = ConfigDict(extra='forbid')
    source_name: ShortLabel = 'supplier_feed'
    adapter: AdapterName = 'canonical'
    data_mode: Literal['sample_feed', 'sample_fixture', 'synthetic'] = 'sample_feed'
    policy: Literal['strict', 'fixture_compat'] = 'strict'
    hotels: list[Any] = Field(default_factory=list, max_length=2000)
    experiences: list[Any] = Field(default_factory=list, max_length=2000)
    records: list[Any] = Field(default_factory=list, max_length=2000)
    payload: dict[str, Any] | None = None


class SightseeingBookingRequest(BaseModel):
    """Demo tickets at the total shown for the party, with no payment or supplier call."""
    model_config = ConfigDict(extra='forbid')
    source: Literal['snapshot', 'catalogue']
    destination: ShortLabel
    offer_id: OfferId
    date: str
    travelers: StrictInt = Field(default=1, ge=1, le=20)
    expected_price_inr: StrictInt = Field(ge=0, le=MAX_SAFE_INTEGER)
    request_id: ShortLabel

    _date_check = field_validator('date')(_validate_iso_date)


class SaveItineraryRequest(BaseModel):
    """Persist a PRISM ground itinerary snapshot with pinned offer versions (Feature #10)."""
    model_config = ConfigDict(extra='forbid')
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    preferences: Preferences = Field(default_factory=Preferences)
    selection: Selection
    is_demo: bool = False


class UpdateItineraryRequest(BaseModel):
    """Atomically commit a revised PRISM itinerary with optimistic revision check (Feature #10)."""
    model_config = ConfigDict(extra='forbid')
    expected_revision: StrictInt = Field(ge=1)
    preferences: Preferences | None = None
    selection: Selection
    change_reason: ShortLabel = 'manual_update'


class RevertItineraryRequest(BaseModel):
    """Revert a saved PRISM itinerary to an earlier persisted revision."""
    model_config = ConfigDict(extra='forbid')
    expected_revision: StrictInt = Field(ge=1)
    target_revision: StrictInt = Field(ge=1)


class ConfirmPrismItineraryRequest(BaseModel):
    """Confirm a saved PRISM hotel/activity itinerary after live quote revalidation."""
    model_config = ConfigDict(extra='forbid')
    expected_revision: StrictInt = Field(ge=1)
    acknowledge_over_budget: bool = False
    accept_price_change: bool = False
    traveler_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None


class ReviewResolutionRequest(BaseModel):
    """Resolve an uncertain/conflicting match in the operator review queue (Feature #16)."""
    model_config = ConfigDict(extra='forbid')
    action: Literal[
        'confirm_equivalent', 'keep_separate', 'merge', 'split', 'relink',
        'mark_unresolved', 'defer_review',
        'approved', 'rejected', 'merged',
    ]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)] | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)] | None = None
    expected_revision: StrictInt | None = Field(default=None, ge=0)
    target_canonical_id: OfferId | None = None


class OperatorMergeRequest(BaseModel):
    """Transactionally merge two compatible canonical entities (Feature #16)."""
    model_config = ConfigDict(extra='forbid')
    entity_type: Literal['hotel', 'room', 'experience']
    source_canonical_id: OfferId
    target_canonical_id: OfferId
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    expected_revision: StrictInt = Field(ge=0)


class OperatorSplitRequest(BaseModel):
    """Transactionally split selected supplier offers out of an incorrect canonical group (Feature #16)."""
    model_config = ConfigDict(extra='forbid')
    entity_type: Literal['hotel', 'room', 'experience']
    canonical_id: OfferId
    offer_ids: list[OfferId] = Field(min_length=1, max_length=50)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    expected_revision: StrictInt = Field(ge=0)
    new_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] | None = None


class OperatorRelinkRequest(BaseModel):
    """Transactionally relink a supplier offer to a validated target canonical entity (Feature #16)."""
    model_config = ConfigDict(extra='forbid')
    entity_type: Literal['hotel', 'room', 'experience']
    offer_id: OfferId
    target_canonical_id: OfferId
    target_room_group_id: OfferId | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    expected_revision: StrictInt = Field(ge=0)


class OperatorReverseRequest(BaseModel):
    """Safely reverse a prior operator mapping decision when no conflicting later edit blocks it (Feature #16)."""
    model_config = ConfigDict(extra='forbid')
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    expected_revision: StrictInt = Field(ge=0)


# ------------------------------------------------------------------ Feature #12: Travel DNA Persistence Requests

class SaveTravelerProfileRequest(BaseModel):
    """Persist a custom user-owned Travel DNA profile with explicit consent/retention policy (Feature #12)."""
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    profile_name: ShortLabel
    archetype: ShortLabel = 'custom'
    travel_pace: Literal['relaxed', 'balanced', 'active'] = 'balanced'
    budget_min_inr: StrictInt = Field(default=15000, ge=1000, le=10000000)
    budget_max_inr: StrictInt = Field(default=65000, ge=1000, le=10000000)
    walking_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    crowd_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    convenience_priority: float | None = Field(default=None, ge=0.0, le=1.0)
    budget_flexibility: float | None = Field(default=None, ge=0.0, le=1.0)
    comfort_preference: float | None = Field(default=None, ge=0.0, le=1.0)
    cancellation_importance: float | None = Field(default=None, ge=0.0, le=1.0)
    interest_weights: dict[InterestTag, float] = Field(default_factory=dict)
    hard_constraints: HardConstraintsInput = Field(default_factory=HardConstraintsInput)
    provenance: dict[str, ProvenanceTag] = Field(default_factory=dict)
    retention_policy: Literal['session_only', 'profile_retained'] = 'profile_retained'
    learning_consent: bool = False

    @field_validator('interest_weights')
    @classmethod
    def check_interest_weights(cls, value):
        return _validate_interest_weights(value)

    @field_validator('provenance')
    @classmethod
    def check_provenance(cls, value):
        return _validate_provenance(value)

    @model_validator(mode='after')
    def check_budget_range(self):
        if self.budget_max_inr < self.budget_min_inr:
            raise ValueError('budget_max_inr must be greater than or equal to budget_min_inr.')
        return self


class UpdateTravelerProfileRequest(BaseModel):
    """Patch explicit overrides or settings on a Travel DNA profile (Feature #12)."""
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    profile_name: ShortLabel | None = None
    travel_pace: Literal['relaxed', 'balanced', 'active'] | None = None
    budget_min_inr: StrictInt | None = Field(default=None, ge=1000, le=10000000)
    budget_max_inr: StrictInt | None = Field(default=None, ge=1000, le=10000000)
    walking_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    crowd_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    convenience_priority: float | None = Field(default=None, ge=0.0, le=1.0)
    budget_flexibility: float | None = Field(default=None, ge=0.0, le=1.0)
    comfort_preference: float | None = Field(default=None, ge=0.0, le=1.0)
    cancellation_importance: float | None = Field(default=None, ge=0.0, le=1.0)
    interest_weights: dict[InterestTag, float] | None = None
    hard_constraints: HardConstraintsInput | None = None
    provenance: dict[str, ProvenanceTag] | None = None
    retention_policy: Literal['session_only', 'profile_retained'] | None = None
    learning_consent: bool | None = None
    reason: ShortLabel | None = None

    @field_validator('interest_weights')
    @classmethod
    def check_interest_weights(cls, value):
        return None if value is None else _validate_interest_weights(value)

    @field_validator('provenance')
    @classmethod
    def check_provenance(cls, value):
        return None if value is None else _validate_provenance(value)


class ResetTravelerProfileRequest(BaseModel):
    """Clear inferred/preset/explicit Travel DNA overrides back to transparent neutral defaults (AC-12.03)."""
    model_config = ConfigDict(extra='forbid')
    fields: list[ShortLabel] | None = None
    clear_hard_constraints: bool = True
    clear_interest_weights: bool = True


# ------------------------------------------------------------------ Feature #23: What-If Simulator Requests

class WhatIfOverrides(BaseModel):
    """Multi-axis hypothetical scenario overrides tested without mutating baseline state (FR-23.01)."""
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    destination: DestinationName | None = None
    start_date: str | None = None
    days: StrictInt | None = Field(default=None, ge=3, le=7)
    adults: StrictInt | None = Field(default=None, ge=1, le=4)
    budget: StrictInt | None = Field(default=None, ge=1000, le=10000000)
    interests: list[InterestTag] | None = None
    pace: Literal['relaxed', 'balanced', 'active'] | None = None
    flexible_cancellation: bool | None = None
    min_quality: float | None = Field(default=None, ge=0, le=5)
    travel_dna: TravelDnaInput | None = None
    clear_travel_dna: bool = False
    keep_locks: bool = True
    release_lock_ids: list[OfferId] = Field(default_factory=list, max_length=13)

    @field_validator('interests')
    @classmethod
    def deduplicate_interests(cls, value):
        return None if value is None else list(dict.fromkeys(value))

    @field_validator('start_date')
    @classmethod
    def valid_date(cls, value):
        return None if value is None else _validate_iso_date(value)


class WhatIfRequest(BaseModel):
    """Read-only hypothetical scenario simulation request keyed to baseline state (Feature #23)."""
    model_config = ConfigDict(extra='forbid')
    baseline_preferences: Preferences
    baseline_selection: Selection
    baseline_itinerary_id: OfferId | None = None
    baseline_revision: StrictInt | None = Field(default=None, ge=1)
    overrides: WhatIfOverrides = Field(default_factory=WhatIfOverrides)


class WhatIfApplyRequest(BaseModel):
    """Explicit validated commit of a simulated What-If scenario with live quote revalidation (AC-23.03)."""
    model_config = ConfigDict(extra='forbid')
    scenario_preferences: Preferences
    scenario_selection: Selection
    baseline_itinerary_id: OfferId | None = None
    expected_revision: StrictInt | None = Field(default=None, ge=1)
    scenario_fingerprint: ShortLabel | None = None
    change_reason: ShortLabel = 'what_if_apply'


# ------------------------------------------------------------------ Feature #07: Operator Content Curation Requests

class OperatorContentResolveRequest(BaseModel):
    """Authorized operator resolution for conflicting amenities, media verification, or canonical description (Feature #07)."""
    model_config = ConfigDict(extra='forbid')
    action: Literal['resolve_amenity', 'verify_media', 'reject_media', 'update_description']
    canonical_property_id: OfferId
    amenity_code: ShortLabel | None = None
    amenity_status: Literal['available', 'unavailable', 'unknown'] | None = None
    media_id: OfferId | None = None
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1200)] | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


# ------------------------------------------------------------------ Feature #18: Supplier Intelligence Lab Requests

class RunEvalSuiteRequest(BaseModel):
    """Authorized operator request to execute and persist a Supplier Intelligence Lab benchmark suite (Feature #18)."""
    model_config = ConfigDict(extra='forbid')
    suite: Literal['matching_synthetic', 'matching_adversarial', 'ranking', 'ml_ranking', 'optimizer', 'reoptimization', 'full'] = 'full'
    reps: StrictInt = Field(default=2, ge=1, le=5)


# ------------------------------------------------------------------ Feature #24: ML Ranking Rollout Flag

class MlRankingModeRequest(BaseModel):
    """Authorized operator toggle for versioned ML ranking rollout mode (FR-24.04)."""
    model_config = ConfigDict(extra='forbid')
    ranking_mode: Literal['deterministic', 'ml_shadow', 'ml_rerank']


# ------------------------------------------------------------------ Feature #25: Consent-Based Preference Learning

class TravelerConsentRequest(BaseModel):
    """Update explicit opt-in consent & retention policy for a traveler profile (FR-25.01, AC-25.01)."""
    model_config = ConfigDict(extra='forbid')
    learning_consent: bool
    retention_policy: Literal['session_only', 'profile_retained', 'delete_requested'] | None = None
    purge_learned_on_opt_out: bool = True


class PreferenceFeedbackRequest(BaseModel):
    """Record explicit preference signal when learning_consent is enabled (FR-25.01, FR-25.02)."""
    model_config = ConfigDict(extra='forbid')
    signal_type: Literal['explicit_like', 'explicit_dislike', 'rejected_recommendation', 'preference_correction', 'chosen_objective']
    target_entity_type: ShortLabel | None = None
    target_entity_id: OfferId | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------------ FX: INR exchange-rate writes

class FxRatesUpsertRequest(BaseModel):
    """Operator FX write: INR per 1 unit as exact decimal strings (e.g. {"USD": "84.50"})."""
    model_config = ConfigDict(extra='forbid')
    rates: dict[str, str | int | float] = Field(min_length=1, max_length=200)
    effective_at: str | None = None
    source: str = Field(min_length=1, max_length=120)


# ------------------------------------------------------------------ Feature #01 & #26: Multi-Supplier Connectivity & Quarantine Triage

class ConnectorSyncRequest(BaseModel):
    """Authorized operator trigger for sandbox sync, fault-injection contract test, or quota-guarded TBO Staging sync."""
    model_config = ConfigDict(extra='forbid')
    simulate_fault: Literal['timeout', 'rate_limit', 'partial_error'] | None = None
    mode: Literal['replay_only', 'cache_first', 'live_refresh', 'shadow_fixture'] | None = None
    endpoint: ShortLabel = 'hotel_search'
    search_params: dict[str, Any] = Field(default_factory=dict)
    allow_finale_reserve: bool = False
    force_reingest: bool = False


class QuarantineReplayRequest(BaseModel):
    """Authorized operator replay of a dead-letter quarantine record with optional field patch (#01)."""
    model_config = ConfigDict(extra='forbid')
    patched_record: dict[str, Any] | None = None
    adapter_name: AdapterName | None = None


class QuarantineDismissRequest(BaseModel):
    """Authorized operator dismissal of an unrecoverable dead-letter quarantine record (#01)."""
    model_config = ConfigDict(extra='forbid')
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
