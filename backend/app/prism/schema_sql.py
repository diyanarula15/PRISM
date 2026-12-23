"""Isolated SQLite DDL for PRISM multi-supplier travel intelligence and inventory persistence.

Design principles:
  1. Preserves strict layer separation:
       RAW SUPPLIER RECORDS -> NORMALIZED SUPPLIER PRODUCTS -> CANONICAL INVENTORY
       -> BOOKABLE OFFERS (RATE PLANS & DATED QUOTES) -> OPTIMIZED VERSIONED TRIPS
  2. Executed atomically inside backend/app/db.py:create_tables() via prism/migrations.py
     within a single BEGIN IMMEDIATE transaction alongside legacy Wanderline tables.
  3. Zero additional SQLite triggers (legacy trigger count remains exactly 4); all domain
     invariants are enforced with PRIMARY KEY, composite FOREIGN KEY, UNIQUE, and CHECK
     constraints.
  4. Travel Knowledge Graph is exposed as a read-only derived SQLite VIEW over canonical
     tables so it can never diverge into a contradictory second source of truth.
"""

from __future__ import annotations

# ------------------------------------------------------------------ V1: Core legacy-compatible PRISM tables

PRISM_V1_TABLES = (
    """CREATE TABLE IF NOT EXISTS prism_schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_catalogue_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_dataset_manifests (
    profile TEXT PRIMARY KEY
        CHECK (profile IN ('fixture', 'demo', 'full', 'stress')),
    dataset_version TEXT NOT NULL,
    seed_value INTEGER NOT NULL,
    generator_version TEXT NOT NULL,
    reference_date TEXT NOT NULL,
    counts_json TEXT NOT NULL,
    generated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_destinations (
    destination_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    country_code TEXT NOT NULL CHECK (length(country_code) = 2),
    city_or_region TEXT NOT NULL,
    latitude REAL NOT NULL CHECK (latitude >= -90 AND latitude <= 90),
    longitude REAL NOT NULL CHECK (longitude >= -180 AND longitude <= 180),
    timezone TEXT NOT NULL,
    default_currency TEXT NOT NULL CHECK (length(default_currency) = 3),
    description TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_locations (
    location_id TEXT PRIMARY KEY,
    destination_id TEXT NOT NULL REFERENCES prism_destinations(destination_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    location_type TEXT NOT NULL CHECK (location_type IN (
        'hotel', 'attraction', 'meeting_point', 'activity_venue',
        'airport', 'transfer_point', 'neighborhood'
    )),
    address TEXT,
    neighborhood TEXT,
    latitude REAL CHECK (latitude IS NULL OR (latitude >= -90 AND latitude <= 90)),
    longitude REAL CHECK (longitude IS NULL OR (longitude >= -180 AND longitude <= 180)),
    coordinate_source TEXT NOT NULL DEFAULT 'synthetic'
        CHECK (coordinate_source IN ('verified_public', 'supplier_reported', 'synthetic', 'unknown')),
    coordinate_precision TEXT NOT NULL DEFAULT 'neighborhood'
        CHECK (coordinate_precision IN ('rooftop', 'street', 'neighborhood', 'city', 'unknown')),
    accessibility_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_suppliers (
    supplier_id TEXT PRIMARY KEY,
    supplier_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    adapter_name TEXT NOT NULL,
    supported_categories_json TEXT NOT NULL DEFAULT '["hotel","experience"]',
    supported_destinations_json TEXT NOT NULL DEFAULT '[]',
    integration_type TEXT NOT NULL DEFAULT 'simulated_feed'
        CHECK (integration_type IN ('simulated_feed', 'fixture', 'rest_api', 'gds', 'direct_connect')),
    data_source_type TEXT NOT NULL DEFAULT 'synthetic'
        CHECK (data_source_type IN ('sample_fixture', 'synthetic', 'authorized_live')),
    default_currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(default_currency) = 3),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    last_synced_at TEXT,
    config_metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_ingestion_runs (
    run_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    adapter_name TEXT NOT NULL,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('sample_fixture', 'sample_feed', 'synthetic', 'live')),
    policy TEXT NOT NULL CHECK (policy IN ('strict', 'fixture_compat')),
    source_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('COMPLETED', 'FAILED')),
    total_records INTEGER NOT NULL CHECK (total_records >= 0),
    inserted_count INTEGER NOT NULL CHECK (inserted_count >= 0),
    updated_count INTEGER NOT NULL CHECK (updated_count >= 0),
    unchanged_count INTEGER NOT NULL CHECK (unchanged_count >= 0),
    quarantined_count INTEGER NOT NULL CHECK (quarantined_count >= 0),
    conflict_count INTEGER NOT NULL CHECK (conflict_count >= 0),
    reason_counts_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    supplier_id TEXT REFERENCES prism_suppliers(supplier_id) ON DELETE SET NULL,
    batch_profile TEXT DEFAULT 'fixture',
    started_at TEXT,
    completed_at TEXT,
    duplicate_count INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
    adapter_version TEXT NOT NULL DEFAULT '1.0',
    failure_summary TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_raw_records (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES prism_ingestion_runs(run_id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('hotel', 'experience')),
    supplier TEXT NOT NULL,
    external_id TEXT NOT NULL,
    supplier_entity_id TEXT NOT NULL,
    raw_hash TEXT NOT NULL,
    record_version INTEGER NOT NULL CHECK (record_version >= 1),
    raw_json TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    source_timestamp TEXT,
    processing_status TEXT NOT NULL DEFAULT 'normalized'
        CHECK (processing_status IN ('received', 'normalized', 'quarantined', 'duplicate')),
    UNIQUE (kind, supplier, external_id, record_version)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_quarantine (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES prism_ingestion_runs(run_id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('hotel', 'experience', 'unknown')),
    record_index INTEGER NOT NULL CHECK (record_index >= 0),
    external_id TEXT,
    supplier TEXT,
    disposition TEXT NOT NULL CHECK (disposition IN ('quarantined', 'sanitized')),
    reason_codes_json TEXT NOT NULL,
    messages_json TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    resolution_status TEXT NOT NULL DEFAULT 'open'
        CHECK (resolution_status IN ('open', 'replayed', 'dismissed')),
    replayed_run_id TEXT,
    resolved_at TEXT,
    resolved_by TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_cancellation_policies (
    policy_id TEXT PRIMARY KEY,
    policy_hash TEXT NOT NULL UNIQUE,
    original_text TEXT,
    classification TEXT NOT NULL CHECK (classification IN (
        'free_cancel_flexible', 'moderate_tiered', 'strict_partial', 'non_refundable', 'unknown'
    )),
    refundable_status TEXT NOT NULL CHECK (refundable_status IN (
        'refundable', 'partially_refundable', 'non_refundable', 'unknown'
    )),
    free_cancellation_hours INTEGER CHECK (free_cancellation_hours IS NULL OR free_cancellation_hours >= 0),
    applicable_timezone TEXT NOT NULL DEFAULT 'UTC',
    penalty_tiers_json TEXT NOT NULL DEFAULT '[]',
    policy_version INTEGER NOT NULL DEFAULT 1 CHECK (policy_version >= 1),
    interpretation_confidence REAL NOT NULL DEFAULT 1.0
        CHECK (interpretation_confidence >= 0 AND interpretation_confidence <= 1),
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_payment_policies (
    policy_id TEXT PRIMARY KEY,
    policy_hash TEXT NOT NULL UNIQUE,
    payment_type TEXT NOT NULL CHECK (payment_type IN (
        'prepaid', 'pay_at_property', 'partial_deposit', 'pay_later', 'unknown'
    )),
    deposit_percent INTEGER CHECK (deposit_percent IS NULL OR (deposit_percent >= 0 AND deposit_percent <= 100)),
    payment_deadline_hours INTEGER CHECK (payment_deadline_hours IS NULL OR payment_deadline_hours >= 0),
    original_text TEXT,
    restrictions_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_exchange_rates (
    id INTEGER PRIMARY KEY,
    source_currency TEXT NOT NULL CHECK (length(source_currency) = 3),
    target_currency TEXT NOT NULL CHECK (length(target_currency) = 3),
    rate_micros INTEGER NOT NULL CHECK (rate_micros > 0),
    effective_at TEXT NOT NULL,
    source TEXT NOT NULL,
    data_origin TEXT NOT NULL DEFAULT 'sample_fixture'
        CHECK (data_origin IN ('sample_fixture', 'synthetic', 'live')),
    UNIQUE (source_currency, target_currency, effective_at, source)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_canonical_properties (
    canonical_id TEXT PRIMARY KEY,
    destination TEXT NOT NULL DEFAULT 'Bali',
    canonical_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    address TEXT,
    normalized_address TEXT,
    lat REAL CHECK (lat IS NULL OR (lat >= -90 AND lat <= 90)),
    lng REAL CHECK (lng IS NULL OR (lng >= -180 AND lng <= 180)),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    evidence_json TEXT NOT NULL,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('sample_fixture', 'sample_feed', 'synthetic', 'live')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    location_id TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL,
    property_type TEXT NOT NULL DEFAULT 'hotel' CHECK (property_type IN (
        'budget', 'boutique', 'business', 'mid_range', 'luxury', 'resort', 'family', 'apartment', 'hotel'
    )),
    star_category INTEGER CHECK (star_category IS NULL OR (star_category >= 1 AND star_category <= 5)),
    description TEXT,
    check_in_time TEXT DEFAULT '15:00',
    check_out_time TEXT DEFAULT '11:00',
    quality_rating REAL CHECK (quality_rating IS NULL OR (quality_rating >= 0 AND quality_rating <= 5)),
    rating_count INTEGER CHECK (rating_count IS NULL OR rating_count >= 0),
    rating_source TEXT DEFAULT 'synthetic',
    active_status TEXT NOT NULL DEFAULT 'active' CHECK (active_status IN ('active', 'inactive', 'merged')),
    dataset_profile TEXT NOT NULL DEFAULT 'fixture',
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    traveler_explanation TEXT,
    room_explanations_json TEXT NOT NULL DEFAULT '{}'
    )""",

    """CREATE TABLE IF NOT EXISTS prism_hotel_aliases (
    id INTEGER PRIMARY KEY,
    canonical_property_id TEXT NOT NULL REFERENCES prism_canonical_properties(canonical_id) ON DELETE CASCADE,
    alternate_name TEXT NOT NULL,
    normalized_alternate_name TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    source TEXT NOT NULL DEFAULT 'supplier_feed',
    confidence REAL NOT NULL DEFAULT 0.95 CHECK (confidence >= 0 AND confidence <= 1),
    review_status TEXT NOT NULL DEFAULT 'approved'
        CHECK (review_status IN ('approved', 'pending', 'rejected')),
    created_at TEXT NOT NULL,
    UNIQUE (canonical_property_id, normalized_alternate_name)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_supplier_hotel_mappings (
    mapping_id TEXT PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES prism_suppliers(supplier_id) ON DELETE RESTRICT,
    external_hotel_id TEXT NOT NULL,
    canonical_property_id TEXT NOT NULL REFERENCES prism_canonical_properties(canonical_id) ON DELETE CASCADE,
    original_name TEXT NOT NULL,
    original_address TEXT,
    supplier_lat REAL CHECK (supplier_lat IS NULL OR (supplier_lat >= -90 AND supplier_lat <= 90)),
    supplier_lng REAL CHECK (supplier_lng IS NULL OR (supplier_lng >= -180 AND supplier_lng <= 180)),
    match_confidence REAL NOT NULL CHECK (match_confidence >= 0 AND match_confidence <= 1),
    match_evidence_json TEXT NOT NULL DEFAULT '[]',
    mapping_status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (mapping_status IN ('confirmed', 'uncertain', 'operator_override', 'manual_split', 'rejected')),
    locked_by_operator INTEGER NOT NULL DEFAULT 0 CHECK (locked_by_operator IN (0, 1)),
    mapping_version INTEGER NOT NULL DEFAULT 1 CHECK (mapping_version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (supplier_id, external_hotel_id),
    UNIQUE (mapping_id, canonical_property_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_hotel_amenities (
    id INTEGER PRIMARY KEY,
    canonical_property_id TEXT NOT NULL REFERENCES prism_canonical_properties(canonical_id) ON DELETE CASCADE,
    amenity_code TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('available', 'unavailable', 'unknown')),
    evidence_source TEXT NOT NULL DEFAULT 'supplier_feed',
    updated_at TEXT NOT NULL,
    UNIQUE (canonical_property_id, amenity_code)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_hotel_media (
    media_id TEXT PRIMARY KEY,
    canonical_property_id TEXT NOT NULL REFERENCES prism_canonical_properties(canonical_id) ON DELETE CASCADE,
    media_url TEXT NOT NULL,
    media_type TEXT NOT NULL DEFAULT 'photo' CHECK (media_type IN ('photo', 'floorplan', 'thumbnail')),
    original_source TEXT NOT NULL DEFAULT 'local_catalog_asset',
    license_info TEXT NOT NULL DEFAULT 'project_demo_attribution',
    attribution TEXT,
    verification_status TEXT NOT NULL DEFAULT 'verified'
        CHECK (verification_status IN ('verified', 'unverified', 'placeholder')),
    content_hash TEXT,
    display_order INTEGER NOT NULL DEFAULT 0 CHECK (display_order >= 0),
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_room_groups (
    room_group_id TEXT PRIMARY KEY,
    canonical_property_id TEXT NOT NULL REFERENCES prism_canonical_properties(canonical_id) ON DELETE CASCADE,
    category TEXT,
    normalized_bed TEXT,
    occupancy INTEGER CHECK (occupancy IS NULL OR occupancy > 0),
    size_sqm REAL CHECK (size_sqm IS NULL OR size_sqm > 0),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    canonical_room_name TEXT,
    max_adults INTEGER CHECK (max_adults IS NULL OR max_adults > 0),
    max_children INTEGER CHECK (max_children IS NULL OR max_children >= 0),
    room_size_unit TEXT NOT NULL DEFAULT 'sqm' CHECK (room_size_unit IN ('sqm', 'sqft')),
    view_type TEXT,
    smoking_policy TEXT DEFAULT 'non_smoking'
        CHECK (smoking_policy IS NULL OR smoking_policy IN ('non_smoking', 'smoking', 'mixed', 'unknown')),
    accessibility_json TEXT NOT NULL DEFAULT '{}',
    amenities_json TEXT NOT NULL DEFAULT '[]',
    active_status TEXT NOT NULL DEFAULT 'active' CHECK (active_status IN ('active', 'inactive')),
    UNIQUE (room_group_id, canonical_property_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_supplier_room_mappings (
    mapping_id TEXT PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES prism_suppliers(supplier_id) ON DELETE RESTRICT,
    supplier_hotel_mapping_id TEXT NOT NULL,
    canonical_property_id TEXT NOT NULL,
    external_room_id TEXT NOT NULL,
    room_group_id TEXT NOT NULL,
    original_room_label TEXT NOT NULL,
    supplier_room_attributes_json TEXT NOT NULL DEFAULT '{}',
    match_confidence REAL NOT NULL CHECK (match_confidence >= 0 AND match_confidence <= 1),
    match_evidence_json TEXT NOT NULL DEFAULT '[]',
    mapping_status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (mapping_status IN ('confirmed', 'uncertain', 'operator_override', 'manual_split', 'rejected')),
    mapping_version INTEGER NOT NULL DEFAULT 1 CHECK (mapping_version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (supplier_id, supplier_hotel_mapping_id, external_room_id),
    FOREIGN KEY (supplier_hotel_mapping_id, canonical_property_id)
        REFERENCES prism_supplier_hotel_mappings(mapping_id, canonical_property_id) ON DELETE CASCADE,
    FOREIGN KEY (room_group_id, canonical_property_id)
        REFERENCES prism_room_groups(room_group_id, canonical_property_id) ON DELETE CASCADE
    )""",

    """CREATE TABLE IF NOT EXISTS prism_experience_groups (
    experience_group_id TEXT PRIMARY KEY,
    destination TEXT NOT NULL DEFAULT 'Bali',
    canonical_name TEXT NOT NULL,
    normalized_attraction TEXT NOT NULL,
    anchor_offer_id TEXT NOT NULL,
    lat REAL CHECK (lat IS NULL OR (lat >= -90 AND lat <= 90)),
    lng REAL CHECK (lng IS NULL OR (lng >= -180 AND lng <= 180)),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    evidence_json TEXT NOT NULL,
    relations_json TEXT NOT NULL,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('sample_fixture', 'sample_feed', 'synthetic', 'live')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    location_id TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL,
    experience_category TEXT NOT NULL DEFAULT 'cultural_tour',
    description TEXT,
    interest_tags_json TEXT NOT NULL DEFAULT '[]',
    accessibility_json TEXT NOT NULL DEFAULT '{}',
    physical_intensity TEXT DEFAULT 'moderate'
        CHECK (physical_intensity IS NULL OR physical_intensity IN ('low', 'moderate', 'high', 'unknown')),
    indoor_outdoor_type TEXT DEFAULT 'outdoor'
        CHECK (indoor_outdoor_type IS NULL OR indoor_outdoor_type IN ('indoor', 'outdoor', 'mixed', 'unknown')),
    weather_sensitivity TEXT DEFAULT 'moderate'
        CHECK (weather_sensitivity IS NULL OR weather_sensitivity IN ('low', 'moderate', 'high', 'unknown')),
    quality_rating REAL CHECK (quality_rating IS NULL OR (quality_rating >= 0 AND quality_rating <= 5)),
    active_status TEXT NOT NULL DEFAULT 'active' CHECK (active_status IN ('active', 'inactive')),
    dataset_profile TEXT NOT NULL DEFAULT 'fixture',
    traveler_explanation TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_experience_variants (
    variant_id TEXT PRIMARY KEY,
    experience_group_id TEXT NOT NULL REFERENCES prism_experience_groups(experience_group_id) ON DELETE CASCADE,
    variant_name TEXT NOT NULL,
    access_type TEXT NOT NULL DEFAULT 'standard',
    duration_minutes INTEGER CHECK (duration_minutes IS NULL OR duration_minutes > 0),
    guide_type TEXT NOT NULL DEFAULT 'self_guided'
        CHECK (guide_type IN ('self_guided', 'audio_guide', 'group_guide', 'private_guide', 'unknown')),
    activity_type TEXT NOT NULL DEFAULT 'group_excursion',
    transfer_included INTEGER CHECK (transfer_included IS NULL OR transfer_included IN (0, 1)),
    meals_included TEXT,
    equipment_included_json TEXT NOT NULL DEFAULT '[]',
    pickup_conditions TEXT,
    group_size_min INTEGER CHECK (group_size_min IS NULL OR group_size_min > 0),
    group_size_max INTEGER CHECK (group_size_max IS NULL OR group_size_max > 0),
    language_options_json TEXT NOT NULL DEFAULT '["en"]',
    minimum_age INTEGER CHECK (minimum_age IS NULL OR minimum_age >= 0),
    physical_requirements_json TEXT NOT NULL DEFAULT '{}',
    additional_inclusions_json TEXT NOT NULL DEFAULT '[]',
    active_status TEXT NOT NULL DEFAULT 'active' CHECK (active_status IN ('active', 'inactive')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_experience_inclusions (
    id INTEGER PRIMARY KEY,
    variant_id TEXT NOT NULL REFERENCES prism_experience_variants(variant_id) ON DELETE CASCADE,
    inclusion_type TEXT NOT NULL CHECK (inclusion_type IN (
        'admission', 'hotel_pickup', 'return_transfer', 'guide',
        'lunch', 'dinner', 'breakfast', 'equipment', 'photography', 'priority_access'
    )),
    status TEXT NOT NULL CHECK (status IN ('included', 'excluded', 'optional_paid', 'unknown')),
    details TEXT,
    extra_cost_minor INTEGER CHECK (extra_cost_minor IS NULL OR extra_cost_minor >= 0),
    currency TEXT CHECK (currency IS NULL OR length(currency) = 3),
    UNIQUE (variant_id, inclusion_type)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_experience_static_facts (
    offer_id TEXT PRIMARY KEY REFERENCES prism_offers(offer_id) ON DELETE CASCADE,
    experience_group_id TEXT,
    destination TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    free_cancellation INTEGER CHECK (free_cancellation IS NULL OR free_cancellation IN (0, 1)),
    free_cancel_hours INTEGER CHECK (free_cancel_hours IS NULL OR free_cancel_hours >= 0),
    transfer_included INTEGER CHECK (transfer_included IS NULL OR transfer_included IN (0, 1)),
    guided INTEGER CHECK (guided IS NULL OR guided IN (0, 1)),
    guide_mode TEXT,
    languages_json TEXT NOT NULL DEFAULT '[]',
    meal_included INTEGER CHECK (meal_included IS NULL OR meal_included IN (0, 1)),
    meals_json TEXT NOT NULL DEFAULT '[]',
    duration_minutes INTEGER CHECK (duration_minutes IS NULL OR duration_minutes > 0),
    group_mode TEXT,
    access_tier TEXT,
    extracted_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_activity_requirements (
    id INTEGER PRIMARY KEY,
    experience_group_id TEXT NOT NULL REFERENCES prism_experience_groups(experience_group_id) ON DELETE CASCADE,
    variant_id TEXT REFERENCES prism_experience_variants(variant_id) ON DELETE CASCADE,
    physical_intensity TEXT NOT NULL DEFAULT 'moderate'
        CHECK (physical_intensity IN ('low', 'moderate', 'high', 'unknown')),
    walking_distance_m INTEGER CHECK (walking_distance_m IS NULL OR walking_distance_m >= 0),
    stair_requirement TEXT NOT NULL DEFAULT 'unknown'
        CHECK (stair_requirement IN ('none', 'minimal', 'moderate', 'steep', 'unknown')),
    wheelchair_accessible INTEGER CHECK (wheelchair_accessible IS NULL OR wheelchair_accessible IN (0, 1)),
    outdoor_exposure TEXT NOT NULL DEFAULT 'mixed'
        CHECK (outdoor_exposure IN ('indoor', 'shaded', 'full_outdoor', 'mixed', 'unknown')),
    minimum_age INTEGER CHECK (minimum_age IS NULL OR minimum_age >= 0),
    equipment_required_json TEXT NOT NULL DEFAULT '[]',
    rest_guidance TEXT,
    notes TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_experience_departures (
    departure_id TEXT PRIMARY KEY,
    variant_id TEXT NOT NULL REFERENCES prism_experience_variants(variant_id) ON DELETE CASCADE,
    departure_date TEXT NOT NULL,
    local_start_minute INTEGER NOT NULL CHECK (local_start_minute >= 0 AND local_start_minute < 1440),
    local_end_minute INTEGER NOT NULL CHECK (local_end_minute > local_start_minute AND local_end_minute <= 1440),
    meeting_location_id TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL,
    capacity INTEGER NOT NULL CHECK (capacity >= 0),
    remaining_capacity INTEGER NOT NULL CHECK (remaining_capacity >= 0 AND remaining_capacity <= capacity),
    booking_cutoff_minutes INTEGER NOT NULL DEFAULT 120 CHECK (booking_cutoff_minutes >= 0),
    operating_status TEXT NOT NULL DEFAULT 'open'
        CHECK (operating_status IN ('open', 'limited', 'sold_out', 'closed', 'cancelled')),
    timezone TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_offers (
    offer_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('hotel', 'experience')),
    destination TEXT NOT NULL DEFAULT 'Bali',
    supplier TEXT NOT NULL,
    supplier_entity_id TEXT NOT NULL,
    canonical_id TEXT NOT NULL,
    room_group_id TEXT REFERENCES prism_room_groups(room_group_id) ON DELETE SET NULL,
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    payload_hash TEXT NOT NULL,
    identity_hash TEXT NOT NULL,
    commercial_hash TEXT NOT NULL,
    normalized_json TEXT NOT NULL,
    normalized_index_json TEXT NOT NULL,
    currency TEXT,
    base_price INTEGER CHECK (base_price IS NULL OR base_price >= 0),
    taxes INTEGER CHECK (taxes IS NULL OR taxes >= 0),
    mandatory_fees INTEGER CHECK (mandatory_fees IS NULL OR mandatory_fees >= 0),
    total_price INTEGER CHECK (total_price IS NULL OR total_price >= 0),
    tax_inclusive INTEGER CHECK (tax_inclusive IS NULL OR tax_inclusive IN (0, 1)),
    fee_basis TEXT,
    available INTEGER CHECK (available IS NULL OR available IN (0, 1)),
    valid_from TEXT,
    valid_until TEXT,
    verified_at TEXT,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('sample_fixture', 'sample_feed', 'synthetic', 'live')),
    source_run_id TEXT NOT NULL REFERENCES prism_ingestion_runs(run_id) ON DELETE RESTRICT,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    supplier_id TEXT REFERENCES prism_suppliers(supplier_id) ON DELETE SET NULL,
    rate_plan_id TEXT,
    variant_id TEXT REFERENCES prism_experience_variants(variant_id) ON DELETE SET NULL,
    dataset_profile TEXT NOT NULL DEFAULT 'fixture'
    )""",

    """CREATE TABLE IF NOT EXISTS prism_offer_versions (
    offer_id TEXT NOT NULL REFERENCES prism_offers(offer_id) ON DELETE RESTRICT,
    version INTEGER NOT NULL CHECK (version >= 1),
    run_id TEXT NOT NULL REFERENCES prism_ingestion_runs(run_id) ON DELETE RESTRICT,
    payload_hash TEXT NOT NULL,
    identity_hash TEXT NOT NULL,
    commercial_hash TEXT NOT NULL,
    currency TEXT,
    base_price INTEGER CHECK (base_price IS NULL OR base_price >= 0),
    taxes INTEGER CHECK (taxes IS NULL OR taxes >= 0),
    mandatory_fees INTEGER CHECK (mandatory_fees IS NULL OR mandatory_fees >= 0),
    total_price INTEGER CHECK (total_price IS NULL OR total_price >= 0),
    normalized_json TEXT NOT NULL,
    change_summary TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (offer_id, version)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_supplier_links (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('hotel', 'experience')),
    supplier TEXT NOT NULL,
    supplier_entity_id TEXT NOT NULL,
    offer_id TEXT NOT NULL REFERENCES prism_offers(offer_id) ON DELETE CASCADE,
    canonical_id TEXT NOT NULL,
    room_group_id TEXT REFERENCES prism_room_groups(room_group_id) ON DELETE SET NULL,
    match_status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (match_status IN ('confirmed', 'uncertain', 'operator_override', 'manual_split')),
    locked_by_operator INTEGER NOT NULL DEFAULT 0 CHECK (locked_by_operator IN (0, 1)),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    evidence_json TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (kind, offer_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_blocking_keys (
    kind TEXT NOT NULL CHECK (kind IN ('hotel', 'experience')),
    block_key TEXT NOT NULL,
    offer_id TEXT NOT NULL REFERENCES prism_offers(offer_id) ON DELETE CASCADE,
    PRIMARY KEY (kind, block_key, offer_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_hotel_rate_plans (
    rate_plan_id TEXT PRIMARY KEY,
    offer_id TEXT UNIQUE REFERENCES prism_offers(offer_id) ON DELETE CASCADE,
    supplier_room_mapping_id TEXT NOT NULL REFERENCES prism_supplier_room_mappings(mapping_id) ON DELETE CASCADE,
    external_rate_plan_id TEXT NOT NULL,
    meal_plan TEXT,
    cancellation_policy_id TEXT REFERENCES prism_cancellation_policies(policy_id) ON DELETE SET NULL,
    payment_policy_id TEXT REFERENCES prism_payment_policies(policy_id) ON DELETE SET NULL,
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    minimum_stay INTEGER NOT NULL DEFAULT 1 CHECK (minimum_stay >= 1),
    maximum_stay INTEGER NOT NULL DEFAULT 30 CHECK (maximum_stay >= minimum_stay),
    occupancy_conditions_json TEXT NOT NULL DEFAULT '{}',
    refundable_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (refundable_status IN ('refundable', 'partially_refundable', 'non_refundable', 'unknown')),
    booking_conditions_json TEXT NOT NULL DEFAULT '{}',
    active_status TEXT NOT NULL DEFAULT 'active' CHECK (active_status IN ('active', 'inactive')),
    source_version INTEGER NOT NULL DEFAULT 1 CHECK (source_version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (supplier_room_mapping_id, external_rate_plan_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_hotel_rate_quotes (
    id INTEGER PRIMARY KEY,
    rate_plan_id TEXT NOT NULL REFERENCES prism_hotel_rate_plans(rate_plan_id) ON DELETE CASCADE,
    stay_date TEXT NOT NULL,
    checkout_date TEXT,
    guest_occupancy INTEGER NOT NULL DEFAULT 2 CHECK (guest_occupancy > 0),
    pricing_unit TEXT NOT NULL DEFAULT 'per_room_night'
        CHECK (pricing_unit IN ('per_room_night', 'full_stay')),
    base_amount INTEGER CHECK (base_amount IS NULL OR base_amount >= 0),
    mandatory_taxes INTEGER CHECK (mandatory_taxes IS NULL OR mandatory_taxes >= 0),
    mandatory_fees INTEGER CHECK (mandatory_fees IS NULL OR mandatory_fees >= 0),
    discount_amount INTEGER NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    total_payable_amount INTEGER CHECK (total_payable_amount IS NULL OR total_payable_amount >= 0),
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    available_inventory INTEGER NOT NULL DEFAULT 0 CHECK (available_inventory >= 0),
    availability_status TEXT NOT NULL DEFAULT 'available'
        CHECK (availability_status IN ('available', 'limited', 'sold_out', 'closed_to_arrival', 'expired', 'unknown')),
    restrictions_json TEXT NOT NULL DEFAULT '{}',
    quoted_at TEXT NOT NULL,
    expires_at TEXT,
    source_type TEXT NOT NULL DEFAULT 'synthetic'
        CHECK (source_type IN ('sample_fixture', 'synthetic', 'live')),
    quote_version INTEGER NOT NULL DEFAULT 1 CHECK (quote_version >= 1),
    UNIQUE (rate_plan_id, stay_date, guest_occupancy, quote_version)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_supplier_experience_mappings (
    mapping_id TEXT PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES prism_suppliers(supplier_id) ON DELETE RESTRICT,
    external_product_id TEXT NOT NULL,
    experience_group_id TEXT NOT NULL REFERENCES prism_experience_groups(experience_group_id) ON DELETE CASCADE,
    variant_id TEXT REFERENCES prism_experience_variants(variant_id) ON DELETE SET NULL,
    offer_id TEXT UNIQUE REFERENCES prism_offers(offer_id) ON DELETE CASCADE,
    original_name TEXT NOT NULL,
    original_description TEXT,
    equivalence_class TEXT NOT NULL DEFAULT 'equivalent' CHECK (equivalence_class IN (
        'equivalent', 'different_inclusions', 'related', 'different', 'insufficient_evidence'
    )),
    match_confidence REAL NOT NULL CHECK (match_confidence >= 0 AND match_confidence <= 1),
    match_evidence_json TEXT NOT NULL DEFAULT '[]',
    mapping_status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (mapping_status IN ('confirmed', 'uncertain', 'operator_override', 'manual_split', 'rejected')),
    locked_by_operator INTEGER NOT NULL DEFAULT 0 CHECK (locked_by_operator IN (0, 1)),
    mapping_version INTEGER NOT NULL DEFAULT 1 CHECK (mapping_version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (supplier_id, external_product_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_experience_quotes (
    id INTEGER PRIMARY KEY,
    supplier_experience_mapping_id TEXT NOT NULL
        REFERENCES prism_supplier_experience_mappings(mapping_id) ON DELETE CASCADE,
    departure_id TEXT REFERENCES prism_experience_departures(departure_id) ON DELETE CASCADE,
    applicable_date TEXT NOT NULL,
    pricing_unit TEXT NOT NULL DEFAULT 'per_person'
        CHECK (pricing_unit IN ('per_person', 'per_group', 'tiered_group')),
    base_amount INTEGER CHECK (base_amount IS NULL OR base_amount >= 0),
    child_amount INTEGER CHECK (child_amount IS NULL OR child_amount >= 0),
    mandatory_taxes INTEGER CHECK (mandatory_taxes IS NULL OR mandatory_taxes >= 0),
    mandatory_fees INTEGER CHECK (mandatory_fees IS NULL OR mandatory_fees >= 0),
    discount_amount INTEGER NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    total_payable_amount INTEGER CHECK (total_payable_amount IS NULL OR total_payable_amount >= 0),
    group_pricing_json TEXT NOT NULL DEFAULT '{}',
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    cancellation_policy_id TEXT REFERENCES prism_cancellation_policies(policy_id) ON DELETE SET NULL,
    payment_policy_id TEXT REFERENCES prism_payment_policies(policy_id) ON DELETE SET NULL,
    available_spots INTEGER NOT NULL DEFAULT 0 CHECK (available_spots >= 0),
    availability_status TEXT NOT NULL DEFAULT 'available'
        CHECK (availability_status IN ('available', 'limited', 'sold_out', 'closed', 'expired', 'unknown')),
    quoted_at TEXT NOT NULL,
    expires_at TEXT,
    source_type TEXT NOT NULL DEFAULT 'synthetic'
        CHECK (source_type IN ('sample_fixture', 'synthetic', 'live')),
    quote_version INTEGER NOT NULL DEFAULT 1 CHECK (quote_version >= 1),
    UNIQUE (supplier_experience_mapping_id, applicable_date, quote_version)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_price_components (
    id INTEGER PRIMARY KEY,
    offer_kind TEXT NOT NULL CHECK (offer_kind IN ('hotel_rate_plan', 'experience_offer')),
    offer_ref_id TEXT NOT NULL,
    component_type TEXT NOT NULL CHECK (component_type IN (
        'base_price', 'tax', 'mandatory_resort_fee', 'service_charge',
        'booking_fee', 'mandatory_equipment_fee', 'discount', 'optional_extra'
    )),
    amount_minor INTEGER NOT NULL CHECK (
        (component_type = 'discount' AND amount_minor <= 0)
        OR (component_type != 'discount' AND amount_minor >= 0)
    ),
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    payment_timing TEXT NOT NULL DEFAULT 'included' CHECK (payment_timing IN (
        'included', 'payable_separately', 'payable_at_property', 'unknown'
    )),
    obligation TEXT NOT NULL DEFAULT 'mandatory' CHECK (obligation IN ('mandatory', 'optional', 'unknown')),
    description TEXT
    )""",

    # ------------------------------------------------------------------ Entity resolution & review workflow

    """CREATE TABLE IF NOT EXISTS prism_match_candidates (
    candidate_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('hotel', 'room', 'experience')),
    left_record_id TEXT NOT NULL,
    right_record_id TEXT NOT NULL,
    generation_method TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'evaluated'
        CHECK (status IN ('pending', 'evaluated', 'reviewed', 'dismissed')),
    created_at TEXT NOT NULL,
    UNIQUE (entity_type, left_record_id, right_record_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_match_evidence (
    id INTEGER PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES prism_match_candidates(candidate_id) ON DELETE CASCADE,
    name_similarity REAL CHECK (name_similarity IS NULL OR (name_similarity >= 0 AND name_similarity <= 1)),
    address_similarity REAL CHECK (address_similarity IS NULL OR (address_similarity >= 0 AND address_similarity <= 1)),
    geo_distance_m REAL CHECK (geo_distance_m IS NULL OR geo_distance_m >= 0),
    room_category_compatible INTEGER CHECK (room_category_compatible IS NULL OR room_category_compatible IN (0, 1)),
    occupancy_compatible INTEGER CHECK (occupancy_compatible IS NULL OR occupancy_compatible IN (0, 1)),
    bed_compatible INTEGER CHECK (bed_compatible IS NULL OR bed_compatible IN (0, 1)),
    inclusion_compatible INTEGER CHECK (inclusion_compatible IS NULL OR inclusion_compatible IN (0, 1)),
    duration_diff_min INTEGER CHECK (duration_diff_min IS NULL OR duration_diff_min >= 0),
    conflicting_evidence_json TEXT NOT NULL DEFAULT '[]',
    evidence_details_json TEXT NOT NULL DEFAULT '[]',
    algorithm_version TEXT NOT NULL DEFAULT 'prism-match-v2',
    decision_score REAL NOT NULL CHECK (decision_score >= 0 AND decision_score <= 1),
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_entity_match_decisions (
    decision_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES prism_match_candidates(candidate_id) ON DELETE CASCADE,
    match_classification TEXT NOT NULL CHECK (match_classification IN (
        'merge', 'separate', 'uncertain', 'equivalent',
        'different_inclusions', 'related', 'different', 'insufficient_evidence'
    )),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    decision_source TEXT NOT NULL CHECK (decision_source IN ('algorithm', 'human_reviewer')),
    reviewer_id TEXT,
    decision_version INTEGER NOT NULL DEFAULT 1 CHECK (decision_version >= 1),
    decided_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_match_review_queue (
    review_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES prism_match_candidates(candidate_id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('hotel', 'room', 'experience')),
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high')),
    review_reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'merged', 'split')),
    reviewer_notes TEXT,
    resolution_action TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_entity_mapping_history (
    id INTEGER PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('hotel', 'room', 'experience')),
    supplier_id TEXT REFERENCES prism_suppliers(supplier_id) ON DELETE SET NULL,
    external_id TEXT NOT NULL,
    previous_canonical_id TEXT,
    new_canonical_id TEXT NOT NULL,
    change_type TEXT NOT NULL CHECK (change_type IN (
        'initial_link', 'relinked', 'manual_merge', 'manual_split', 'operator_override', 'reverted'
    )),
    actor TEXT NOT NULL DEFAULT 'system',
    reason TEXT,
    changed_at TEXT NOT NULL
    )""",

    # ------------------------------------------------------------------ Travel DNA & preferences

    """CREATE TABLE IF NOT EXISTS prism_traveler_profiles (
    profile_id TEXT PRIMARY KEY,
    profile_owner_id TEXT,
    profile_name TEXT NOT NULL,
    archetype TEXT NOT NULL,
    preferred_currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(preferred_currency) = 3),
    budget_min_inr INTEGER NOT NULL CHECK (budget_min_inr >= 0),
    budget_max_inr INTEGER NOT NULL CHECK (budget_max_inr >= budget_min_inr),
    travel_pace TEXT NOT NULL DEFAULT 'balanced' CHECK (travel_pace IN ('relaxed', 'balanced', 'active')),
    flexibility_preference REAL NOT NULL DEFAULT 0.5
        CHECK (flexibility_preference >= 0 AND flexibility_preference <= 1),
    comfort_preference REAL NOT NULL DEFAULT 0.5
        CHECK (comfort_preference >= 0 AND comfort_preference <= 1),
    walking_tolerance REAL NOT NULL DEFAULT 0.5
        CHECK (walking_tolerance >= 0 AND walking_tolerance <= 1),
    crowd_tolerance REAL NOT NULL DEFAULT 0.5
        CHECK (crowd_tolerance >= 0 AND crowd_tolerance <= 1),
    adventure_preference REAL NOT NULL DEFAULT 0.5
        CHECK (adventure_preference >= 0 AND adventure_preference <= 1),
    cultural_interest REAL NOT NULL DEFAULT 0.5
        CHECK (cultural_interest >= 0 AND cultural_interest <= 1),
    relaxation_preference REAL NOT NULL DEFAULT 0.5
        CHECK (relaxation_preference >= 0 AND relaxation_preference <= 1),
    food_interest REAL NOT NULL DEFAULT 0.5
        CHECK (food_interest >= 0 AND food_interest <= 1),
    accessibility_requirements_json TEXT NOT NULL DEFAULT '{}',
    hard_constraints_json TEXT NOT NULL DEFAULT '{}',
    profile_version INTEGER NOT NULL DEFAULT 1 CHECK (profile_version >= 1),
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    learning_consent INTEGER NOT NULL DEFAULT 0 CHECK (learning_consent IN (0, 1)),
    consent_updated_at TEXT,
    retention_policy TEXT NOT NULL DEFAULT 'session_only'
        CHECK (retention_policy IN ('session_only', 'profile_retained', 'delete_requested')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_traveler_interest_weights (
    profile_id TEXT NOT NULL REFERENCES prism_traveler_profiles(profile_id) ON DELETE CASCADE,
    interest_category TEXT NOT NULL CHECK (interest_category IN (
        'nature', 'adventure', 'food', 'history', 'culture',
        'shopping', 'relaxation', 'nightlife', 'family', 'architecture', 'wellness'
    )),
    weight REAL NOT NULL CHECK (weight >= 0 AND weight <= 1),
    explicit_override INTEGER NOT NULL DEFAULT 1 CHECK (explicit_override IN (0, 1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, interest_category)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_preference_feedback (
    id INTEGER PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES prism_traveler_profiles(profile_id) ON DELETE CASCADE,
    signal_type TEXT NOT NULL CHECK (signal_type IN (
        'explicit_like', 'explicit_dislike', 'rejected_recommendation',
        'preference_correction', 'chosen_objective'
    )),
    target_entity_type TEXT,
    target_entity_id TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
    )""",

    # ------------------------------------------------------------------ Stay Gravity & travel logistics

    """CREATE TABLE IF NOT EXISTS prism_route_estimates (
    id INTEGER PRIMARY KEY,
    origin_location_id TEXT NOT NULL REFERENCES prism_locations(location_id) ON DELETE CASCADE,
    destination_location_id TEXT NOT NULL REFERENCES prism_locations(location_id) ON DELETE CASCADE,
    transport_mode TEXT NOT NULL DEFAULT 'car_taxi'
        CHECK (transport_mode IN ('walking', 'car_taxi', 'transit', 'shuttle', 'boat', 'auto_rickshaw')),
    distance_meters INTEGER NOT NULL CHECK (distance_meters >= 0),
    estimated_duration_minutes INTEGER NOT NULL CHECK (estimated_duration_minutes >= 0),
    estimated_cost_inr INTEGER CHECK (estimated_cost_inr IS NULL OR estimated_cost_inr >= 0),
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    applicable_time_window TEXT NOT NULL DEFAULT 'daytime'
        CHECK (applicable_time_window IN ('all_day', 'morning_peak', 'daytime', 'evening_peak', 'night')),
    estimation_method TEXT NOT NULL DEFAULT 'haversine_road_uplift',
    source TEXT NOT NULL DEFAULT 'prism_estimator',
    is_estimated INTEGER NOT NULL DEFAULT 1 CHECK (is_estimated IN (0, 1)),
    observed_at TEXT NOT NULL,
    expires_at TEXT,
    uncertainty_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (origin_location_id, destination_location_id, transport_mode, applicable_time_window)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_operating_hours (
    id INTEGER PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('location', 'experience_group', 'experience_variant')),
    entity_id TEXT NOT NULL,
    weekday INTEGER CHECK (weekday IS NULL OR (weekday >= 0 AND weekday <= 6)),
    open_minute INTEGER CHECK (open_minute IS NULL OR (open_minute >= 0 AND open_minute < 1440)),
    close_minute INTEGER CHECK (close_minute IS NULL OR (close_minute > 0 AND close_minute <= 1440)),
    is_closed INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
    exception_date TEXT,
    seasonal_note TEXT,
    timezone TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_transport_options (
    option_id TEXT PRIMARY KEY,
    destination_id TEXT NOT NULL REFERENCES prism_destinations(destination_id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('walking', 'car_taxi', 'transit', 'shuttle', 'boat', 'auto_rickshaw')),
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    pricing_structure TEXT NOT NULL CHECK (pricing_structure IN ('distance_based', 'fixed', 'hybrid', 'free')),
    base_fare_inr INTEGER NOT NULL DEFAULT 0 CHECK (base_fare_inr >= 0),
    per_km_inr INTEGER NOT NULL DEFAULT 0 CHECK (per_km_inr >= 0),
    fixed_cost_inr INTEGER CHECK (fixed_cost_inr IS NULL OR fixed_cost_inr >= 0),
    service_start_minute INTEGER NOT NULL DEFAULT 0 CHECK (service_start_minute >= 0 AND service_start_minute < 1440),
    service_end_minute INTEGER NOT NULL DEFAULT 1440 CHECK (service_end_minute > service_start_minute AND service_end_minute <= 1440),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
    )""",

    # ------------------------------------------------------------------ Search, optimization, saved trips & ripple impact

    """CREATE TABLE IF NOT EXISTS prism_search_requests (
    search_id TEXT PRIMARY KEY,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    destination_name TEXT NOT NULL,
    travel_start_date TEXT NOT NULL,
    travel_end_date TEXT NOT NULL,
    traveler_count INTEGER NOT NULL CHECK (traveler_count > 0),
    room_count INTEGER NOT NULL DEFAULT 1 CHECK (room_count > 0),
    budget_inr INTEGER NOT NULL CHECK (budget_inr > 0),
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    profile_id TEXT REFERENCES prism_traveler_profiles(profile_id) ON DELETE SET NULL,
    preferences_snapshot_json TEXT NOT NULL,
    hard_constraints_json TEXT NOT NULL DEFAULT '{}',
    soft_preferences_json TEXT NOT NULL DEFAULT '{}',
    objective_config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_optimization_runs (
    run_id TEXT PRIMARY KEY,
    search_id TEXT NOT NULL REFERENCES prism_search_requests(search_id) ON DELETE CASCADE,
    algorithm_version TEXT NOT NULL,
    objective_config_json TEXT NOT NULL DEFAULT '{}',
    candidate_count INTEGER NOT NULL CHECK (candidate_count >= 0),
    feasible_count INTEGER NOT NULL CHECK (feasible_count >= 0),
    pruned_count INTEGER NOT NULL DEFAULT 0 CHECK (pruned_count >= 0),
    runtime_ms REAL NOT NULL CHECK (runtime_ms >= 0),
    completion_status TEXT NOT NULL CHECK (completion_status IN ('FOUND', 'INFEASIBLE', 'SEARCH_INCOMPLETE', 'TIMEOUT')),
    optimality_scope TEXT NOT NULL DEFAULT 'exact'
        CHECK (optimality_scope IN ('exact', 'restricted_candidate_set', 'approximate', 'timeout_limited')),
    solve_mode TEXT NOT NULL DEFAULT 'full'
        CHECK (solve_mode IN ('full', 'incremental', 'fallback_full')),
    input_fingerprint TEXT,
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_itineraries (
    itinerary_id TEXT PRIMARY KEY,
    name TEXT,
    destination TEXT NOT NULL DEFAULT 'Bali',
    status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SAVED')),
    is_demo INTEGER NOT NULL DEFAULT 1 CHECK (is_demo IN (0, 1)),
    current_revision INTEGER NOT NULL DEFAULT 1 CHECK (current_revision >= 1),
    preferences_json TEXT NOT NULL,
    selection_json TEXT NOT NULL,
    plan_snapshot_json TEXT NOT NULL,
    total_inr INTEGER CHECK (total_inr IS NULL OR total_inr >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    owner_profile_id TEXT REFERENCES prism_traveler_profiles(profile_id) ON DELETE SET NULL,
    lifecycle_status TEXT NOT NULL DEFAULT 'accepted'
        CHECK (lifecycle_status IN ('draft', 'accepted', 'archived')),
    dataset_profile TEXT NOT NULL DEFAULT 'fixture'
    )""",

    """CREATE TABLE IF NOT EXISTS prism_reservations (
    reference TEXT PRIMARY KEY,
    itinerary_id TEXT NOT NULL UNIQUE REFERENCES prism_itineraries(itinerary_id) ON DELETE RESTRICT,
    confirmed_revision INTEGER NOT NULL CHECK (confirmed_revision >= 1),
    destination TEXT NOT NULL,
    traveler_name TEXT,
    status TEXT NOT NULL DEFAULT 'BOOKED' CHECK (status IN ('BOOKED')),
    total_inr INTEGER NOT NULL CHECK (total_inr >= 0),
    budget_inr INTEGER CHECK (budget_inr IS NULL OR budget_inr >= 0),
    over_budget_acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (over_budget_acknowledged IN (0, 1)),
    snapshot_json TEXT NOT NULL,
    revalidation_json TEXT NOT NULL,
    confirmed_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_itinerary_revisions (
    itinerary_id TEXT NOT NULL REFERENCES prism_itineraries(itinerary_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    selection_json TEXT NOT NULL,
    offer_versions_json TEXT NOT NULL,
    plan_snapshot_json TEXT NOT NULL,
    total_inr INTEGER CHECK (total_inr IS NULL OR total_inr >= 0),
    change_reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    parent_revision INTEGER CHECK (parent_revision IS NULL OR parent_revision >= 1),
    selected_objective TEXT DEFAULT 'Balanced',
    preferences_snapshot_json TEXT,
    budget_inr INTEGER CHECK (budget_inr IS NULL OR budget_inr >= 0),
    estimated_transport_minutes INTEGER CHECK (estimated_transport_minutes IS NULL OR estimated_transport_minutes >= 0),
    feasible INTEGER NOT NULL DEFAULT 1 CHECK (feasible IN (0, 1)),
    version_status TEXT NOT NULL DEFAULT 'accepted'
        CHECK (version_status IN ('draft', 'accepted', 'preview', 'rejected', 'reverted')),
    PRIMARY KEY (itinerary_id, revision)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_itinerary_alternatives (
    alternative_id TEXT PRIMARY KEY,
    optimization_run_id TEXT NOT NULL REFERENCES prism_optimization_runs(run_id) ON DELETE CASCADE,
    objective_label TEXT NOT NULL,
    itinerary_id TEXT REFERENCES prism_itineraries(itinerary_id) ON DELETE SET NULL,
    revision INTEGER,
    total_price_inr INTEGER CHECK (total_price_inr IS NULL OR total_price_inr >= 0),
    total_transport_minutes INTEGER CHECK (total_transport_minutes IS NULL OR total_transport_minutes >= 0),
    preference_fit REAL CHECK (preference_fit IS NULL OR (preference_fit >= 0 AND preference_fit <= 100)),
    feasible INTEGER NOT NULL CHECK (feasible IN (0, 1)),
    tradeoff_explanation TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_itinerary_days (
    id INTEGER PRIMARY KEY,
    itinerary_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    day_number INTEGER NOT NULL CHECK (day_number >= 1),
    calendar_date TEXT NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (itinerary_id, revision, day_number),
    FOREIGN KEY (itinerary_id, revision)
        REFERENCES prism_itinerary_revisions(itinerary_id, revision) ON DELETE CASCADE
    )""",

    """CREATE TABLE IF NOT EXISTS prism_itinerary_items (
    id INTEGER PRIMARY KEY,
    itinerary_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    stable_item_id TEXT NOT NULL,
    day_number INTEGER CHECK (day_number IS NULL OR day_number >= 1),
    item_type TEXT NOT NULL CHECK (item_type IN ('hotel', 'experience', 'transfer')),
    product_ref_id TEXT NOT NULL,
    offer_ref_id TEXT NOT NULL,
    offer_version INTEGER NOT NULL DEFAULT 1 CHECK (offer_version >= 1),
    start_minute INTEGER CHECK (start_minute IS NULL OR (start_minute >= 0 AND start_minute < 1440)),
    end_minute INTEGER CHECK (end_minute IS NULL OR (end_minute >= 0 AND end_minute <= 1440)),
    location_id TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    snapshot_price_inr INTEGER CHECK (snapshot_price_inr IS NULL OR snapshot_price_inr >= 0),
    locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    commercial_terms_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (itinerary_id, revision)
        REFERENCES prism_itinerary_revisions(itinerary_id, revision) ON DELETE CASCADE
    )""",

    """CREATE TABLE IF NOT EXISTS prism_itinerary_transport_legs (
    id INTEGER PRIMARY KEY,
    itinerary_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    day_number INTEGER NOT NULL CHECK (day_number >= 1),
    from_item_id TEXT NOT NULL,
    to_item_id TEXT NOT NULL,
    route_estimate_id INTEGER REFERENCES prism_route_estimates(id) ON DELETE SET NULL,
    transport_mode TEXT NOT NULL DEFAULT 'car_taxi',
    distance_meters INTEGER CHECK (distance_meters IS NULL OR distance_meters >= 0),
    duration_minutes INTEGER CHECK (duration_minutes IS NULL OR duration_minutes >= 0),
    estimated_cost_inr INTEGER CHECK (estimated_cost_inr IS NULL OR estimated_cost_inr >= 0),
    included_in_offer INTEGER NOT NULL DEFAULT 0 CHECK (included_in_offer IN (0, 1)),
    FOREIGN KEY (itinerary_id, revision)
        REFERENCES prism_itinerary_revisions(itinerary_id, revision) ON DELETE CASCADE
    )""",

    """CREATE TABLE IF NOT EXISTS prism_change_requests (
    change_id TEXT PRIMARY KEY,
    itinerary_id TEXT REFERENCES prism_itineraries(itinerary_id) ON DELETE CASCADE,
    base_revision INTEGER CHECK (base_revision IS NULL OR base_revision >= 1),
    changed_entity_type TEXT NOT NULL CHECK (changed_entity_type IN ('hotel', 'experience', 'budget', 'dates', 'lock')),
    old_selection_id TEXT,
    proposed_selection_id TEXT NOT NULL,
    change_type TEXT NOT NULL CHECK (change_type IN ('replace', 'add', 'remove', 'supplier_switch', 'reoptimize')),
    locked_constraints_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'previewed' CHECK (status IN ('previewed', 'applied', 'rejected', 'expired')),
    requested_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_impact_previews (
    preview_id TEXT PRIMARY KEY,
    change_id TEXT NOT NULL REFERENCES prism_change_requests(change_id) ON DELETE CASCADE,
    base_revision INTEGER CHECK (base_revision IS NULL OR base_revision >= 1),
    proposed_snapshot_json TEXT NOT NULL,
    cost_delta_inr INTEGER,
    transport_cost_delta_inr INTEGER,
    travel_minutes_delta INTEGER,
    fit_delta REAL,
    before_feasible INTEGER NOT NULL CHECK (before_feasible IN (0, 1)),
    after_feasible INTEGER NOT NULL CHECK (after_feasible IN (0, 1)),
    affected_entity_count INTEGER NOT NULL DEFAULT 0 CHECK (affected_entity_count >= 0),
    computation_version TEXT NOT NULL DEFAULT 'prism-ripple-v2',
    created_at TEXT NOT NULL,
    expires_at TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_impact_deltas (
    id INTEGER PRIMARY KEY,
    preview_id TEXT NOT NULL REFERENCES prism_impact_previews(preview_id) ON DELETE CASCADE,
    stable_entity_id TEXT NOT NULL,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('hotel', 'experience', 'transport', 'budget', 'schedule', 'policy', 'constraint')),
    delta_category TEXT NOT NULL CHECK (delta_category IN (
        'accommodation_changed', 'supplier_changed', 'activity_rescheduled',
        'activity_replaced', 'activity_added', 'transport_cost_changed',
        'transport_duration_changed', 'budget_remaining_changed',
        'policy_changed', 'constraint_violation_introduced', 'constraint_violation_resolved'
    )),
    field_name TEXT NOT NULL,
    previous_value TEXT,
    updated_value TEXT,
    unit TEXT,
    numeric_delta REAL,
    severity TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info', 'positive', 'warning', 'blocking')),
    reason_code TEXT NOT NULL
    )""",

    # ------------------------------------------------------------------ Supplier Trust Radar & Reality Check

    """CREATE TABLE IF NOT EXISTS prism_supplier_operational_events (
    id INTEGER PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES prism_suppliers(supplier_id) ON DELETE CASCADE,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'search_succeeded', 'search_failed', 'quote_returned',
        'price_changed_revalidation', 'availability_changed',
        'cancellation_policy_discrepancy', 'booking_confirmation_succeeded',
        'booking_confirmation_failed', 'timeout', 'malformed_response'
    )),
    offer_id TEXT,
    latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    price_delta_inr INTEGER,
    status_code TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    occurred_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_quote_revalidation_events (
    id INTEGER PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES prism_suppliers(supplier_id) ON DELETE CASCADE,
    offer_id TEXT NOT NULL,
    original_quote_version INTEGER NOT NULL CHECK (original_quote_version >= 1),
    revalidated_quote_version INTEGER CHECK (revalidated_quote_version IS NULL OR revalidated_quote_version >= 1),
    original_price_inr INTEGER CHECK (original_price_inr IS NULL OR original_price_inr >= 0),
    updated_price_inr INTEGER CHECK (updated_price_inr IS NULL OR updated_price_inr >= 0),
    availability_result TEXT NOT NULL CHECK (availability_result IN ('available', 'sold_out', 'restricted', 'unknown')),
    policy_changed INTEGER NOT NULL DEFAULT 0 CHECK (policy_changed IN (0, 1)),
    outcome_class TEXT NOT NULL CHECK (outcome_class IN (
        'confirmed_unchanged', 'price_increased', 'price_decreased',
        'unavailable', 'policy_changed', 'expired', 'error'
    )),
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    revalidated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_supplier_reliability_snapshots (
    id INTEGER PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES prism_suppliers(supplier_id) ON DELETE CASCADE,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    observation_count INTEGER NOT NULL CHECK (observation_count >= 0),
    quote_accuracy REAL CHECK (quote_accuracy IS NULL OR (quote_accuracy >= 0 AND quote_accuracy <= 1)),
    availability_accuracy REAL CHECK (availability_accuracy IS NULL OR (availability_accuracy >= 0 AND availability_accuracy <= 1)),
    error_rate REAL CHECK (error_rate IS NULL OR (error_rate >= 0 AND error_rate <= 1)),
    timeout_rate REAL CHECK (timeout_rate IS NULL OR (timeout_rate >= 0 AND timeout_rate <= 1)),
    confirmation_success_rate REAL CHECK (confirmation_success_rate IS NULL OR (confirmation_success_rate >= 0 AND confirmation_success_rate <= 1)),
    policy_discrepancy_rate REAL CHECK (policy_discrepancy_rate IS NULL OR (policy_discrepancy_rate >= 0 AND policy_discrepancy_rate <= 1)),
    trust_score REAL NOT NULL CHECK (trust_score >= 0 AND trust_score <= 1),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    algorithm_version TEXT NOT NULL DEFAULT 'trust-radar-bayesian-v1',
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    computed_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_contextual_observations (
    id INTEGER PRIMARY KEY,
    destination_id TEXT NOT NULL REFERENCES prism_destinations(destination_id) ON DELETE CASCADE,
    location_id TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL,
    experience_group_id TEXT REFERENCES prism_experience_groups(experience_group_id) ON DELETE SET NULL,
    observation_type TEXT NOT NULL CHECK (observation_type IN (
        'weather_forecast', 'crowd_estimate', 'seasonal_condition',
        'opening_hour_change', 'accessibility_notice', 'temporary_closure', 'transport_disruption'
    )),
    valid_from TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info', 'moderate', 'high')),
    value_json TEXT NOT NULL,
    source TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    observed_at TEXT NOT NULL,
    expires_at TEXT
    )""",

    # ------------------------------------------------------------------ Isolated Evaluation / Supplier Intelligence Lab

    """CREATE TABLE IF NOT EXISTS prism_eval_match_examples (
    example_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('hotel', 'room', 'experience')),
    left_record_id TEXT NOT NULL,
    right_record_id TEXT NOT NULL,
    expected_class TEXT NOT NULL CHECK (expected_class IN (
        'merge', 'separate', 'equivalent', 'different_inclusions', 'related', 'different', 'ambiguous'
    )),
    ground_truth_source TEXT NOT NULL DEFAULT 'synthetic_generator',
    difficulty_category TEXT NOT NULL CHECK (difficulty_category IN (
        'exact_match', 'typo_or_abbrev', 'word_order', 'transliteration',
        'hard_negative_similar_name', 'missing_or_rounded_coords',
        'conflicting_coords', 'transitive_trap', 'room_occupancy_trap',
        'room_bed_trap', 'experience_variant', 'experience_bundle', 'ambiguous'
    )),
    dataset_split TEXT NOT NULL CHECK (dataset_split IN ('train', 'validation', 'test', 'held_out_destination', 'held_out_supplier')),
    destination_slug TEXT,
    held_out_group TEXT,
    labeling_notes TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (entity_type, left_record_id, right_record_id)
    )""",

    """CREATE TABLE IF NOT EXISTS prism_eval_runs (
    eval_run_id TEXT PRIMARY KEY,
    dataset_version TEXT NOT NULL,
    algorithm_version TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    executed_at TEXT NOT NULL,
    runtime_ms REAL NOT NULL CHECK (runtime_ms >= 0),
    precision_score REAL CHECK (precision_score IS NULL OR (precision_score >= 0 AND precision_score <= 1)),
    recall_score REAL CHECK (recall_score IS NULL OR (recall_score >= 0 AND recall_score <= 1)),
    f1_score REAL CHECK (f1_score IS NULL OR (f1_score >= 0 AND f1_score <= 1)),
    false_positives INTEGER NOT NULL DEFAULT 0 CHECK (false_positives >= 0),
    false_negatives INTEGER NOT NULL DEFAULT 0 CHECK (false_negatives >= 0),
    metrics_json TEXT NOT NULL DEFAULT '{}'
    )""",

    """CREATE TABLE IF NOT EXISTS prism_eval_ranking_cases (
    case_id TEXT PRIMARY KEY,
    destination_id TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL,
    search_context_json TEXT NOT NULL,
    candidate_ids_json TEXT NOT NULL,
    relevance_judgments_json TEXT NOT NULL,
    objective TEXT NOT NULL,
    dataset_split TEXT NOT NULL CHECK (dataset_split IN ('train', 'validation', 'test')),
    created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_eval_experiment_results (
    id INTEGER PRIMARY KEY,
    eval_run_id TEXT NOT NULL REFERENCES prism_eval_runs(eval_run_id) ON DELETE CASCADE,
    experiment_type TEXT NOT NULL CHECK (experiment_type IN (
        'matching_quality', 'duplicate_exposure', 'ranking_quality',
        'search_latency', 'optimization_runtime', 'price_competitiveness', 'revalidation_accuracy'
    )),
    metric_name TEXT NOT NULL,
    metric_value REAL NOT NULL,
    unit TEXT NOT NULL,
    notes TEXT,
    recorded_at TEXT NOT NULL
    )""",

    # ------------------------------------------------------------------ Audit trail

    """CREATE TABLE IF NOT EXISTS prism_audit_log (
    id INTEGER PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
    )""",

    # ------------------------------------------------------------------ V6 Transactional outbox for async/chunked Tier-2 work

    """CREATE TABLE IF NOT EXISTS prism_jobs (
    job_id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL CHECK (job_type IN (
        'recluster_hotels', 'recluster_experiences', 'rebuild_kg', 'recompute_trust'
    )),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    error_message TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
    )""",

    # ------------------------------------------------------------------ V7 Materialized KG edges, per-destination revisions & hot current quotes

    """CREATE TABLE IF NOT EXISTS prism_kg_edges (
    edge_id INTEGER PRIMARY KEY,
    source_entity_type TEXT NOT NULL,
    source_entity_id TEXT NOT NULL,
    relationship_type TEXT NOT NULL,
    target_entity_type TEXT NOT NULL,
    target_entity_id TEXT NOT NULL,
    provenance TEXT NOT NULL,
    confidence REAL,
    destination_id TEXT
    )""",

    """CREATE TABLE IF NOT EXISTS prism_destination_revisions (
    destination_key TEXT PRIMARY KEY,
    destination_name TEXT NOT NULL,
    structural_rev INTEGER NOT NULL DEFAULT 1 CHECK (structural_rev >= 1),
    price_rev INTEGER NOT NULL DEFAULT 1 CHECK (price_rev >= 1),
    updated_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS prism_hotel_rate_quotes_current (
    rate_plan_id TEXT NOT NULL REFERENCES prism_hotel_rate_plans(rate_plan_id) ON DELETE CASCADE,
    stay_date TEXT NOT NULL,
    checkout_date TEXT,
    guest_occupancy INTEGER NOT NULL DEFAULT 2 CHECK (guest_occupancy > 0),
    pricing_unit TEXT NOT NULL DEFAULT 'per_room_night'
        CHECK (pricing_unit IN ('per_room_night', 'full_stay')),
    base_amount INTEGER CHECK (base_amount IS NULL OR base_amount >= 0),
    mandatory_taxes INTEGER CHECK (mandatory_taxes IS NULL OR mandatory_taxes >= 0),
    mandatory_fees INTEGER CHECK (mandatory_fees IS NULL OR mandatory_fees >= 0),
    discount_amount INTEGER NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    total_payable_amount INTEGER CHECK (total_payable_amount IS NULL OR total_payable_amount >= 0),
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (length(currency) = 3),
    available_inventory INTEGER NOT NULL DEFAULT 0 CHECK (available_inventory >= 0),
    availability_status TEXT NOT NULL DEFAULT 'available'
        CHECK (availability_status IN ('available', 'limited', 'sold_out', 'closed_to_arrival', 'expired', 'unknown')),
    restrictions_json TEXT NOT NULL DEFAULT '{}',
    quoted_at TEXT NOT NULL,
    expires_at TEXT,
    source_type TEXT NOT NULL DEFAULT 'synthetic'
        CHECK (source_type IN ('sample_fixture', 'synthetic', 'live')),
    quote_version INTEGER NOT NULL DEFAULT 1 CHECK (quote_version >= 1),
    PRIMARY KEY (rate_plan_id, stay_date, guest_occupancy)
    )""",

    # ------------------------------------------------------------------ V8 TBO Staging Replay Cache & Hard Call-Quota Ledger

    """CREATE TABLE IF NOT EXISTS prism_connector_replay_cache (
    cache_key TEXT PRIMARY KEY,
    connector_id TEXT NOT NULL,
    endpoint_name TEXT NOT NULL,
    request_params_json TEXT NOT NULL,
    http_status INTEGER NOT NULL CHECK (http_status >= 100 AND http_status <= 599),
    response_headers_json TEXT NOT NULL DEFAULT '{}',
    response_body_gzip BLOB NOT NULL,
    raw_bytes INTEGER NOT NULL CHECK (raw_bytes >= 0),
    compressed_bytes INTEGER NOT NULL CHECK (compressed_bytes >= 0),
    latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
    recorded_at TEXT NOT NULL,
    expires_at TEXT,
    hit_count INTEGER NOT NULL DEFAULT 0 CHECK (hit_count >= 0),
    last_replayed_at TEXT,
    is_fixture_seed INTEGER NOT NULL DEFAULT 0 CHECK (is_fixture_seed IN (0, 1))
    )""",

    """CREATE TABLE IF NOT EXISTS prism_connector_quota_ledger (
    id INTEGER PRIMARY KEY,
    connector_id TEXT NOT NULL,
    quota_window TEXT NOT NULL,
    endpoint_name TEXT NOT NULL,
    calls_used INTEGER NOT NULL DEFAULT 0 CHECK (calls_used >= 0),
    calls_limit INTEGER NOT NULL CHECK (calls_limit > 0),
    replay_hits INTEGER NOT NULL DEFAULT 0 CHECK (replay_hits >= 0),
    blocked_calls INTEGER NOT NULL DEFAULT 0 CHECK (blocked_calls >= 0),
    updated_at TEXT NOT NULL,
    UNIQUE (connector_id, quota_window, endpoint_name)
    )""",

    # Deliberately no foreign keys to replaceable catalogues. Receipts are append-only.
    """CREATE TABLE IF NOT EXISTS prism_sightseeing_bookings (
    reference TEXT PRIMARY KEY NOT NULL,
    request_id TEXT NOT NULL UNIQUE,
    offer_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('snapshot', 'catalogue')),
    destination TEXT NOT NULL,
    date TEXT NOT NULL,
    name TEXT NOT NULL,
    supplier TEXT NOT NULL,
    price_inr INTEGER NOT NULL CHECK (price_inr >= 0),
    confirmed_at TEXT NOT NULL,
    travelers INTEGER NOT NULL DEFAULT 1 CHECK (travelers >= 1)
    )""",
)

# Backward-compatible export name used by db.py / docs
PRISM_TABLES = PRISM_V1_TABLES

# ------------------------------------------------------------------ Derived Travel Knowledge Graph VIEW (Section 19)

PRISM_VIEWS = (
    """CREATE VIEW IF NOT EXISTS prism_knowledge_graph_edges AS
    -- Supplier OFFERS hotel
    SELECT
        'supplier' AS source_entity_type,
        m.supplier_id AS source_entity_id,
        'OFFERS' AS relationship_type,
        'hotel' AS target_entity_type,
        m.canonical_property_id AS target_entity_id,
        'prism_supplier_hotel_mappings' AS provenance,
        m.match_confidence AS confidence
    FROM prism_supplier_hotel_mappings m
    WHERE m.mapping_status != 'rejected'
    UNION ALL
    -- Hotel HAS_ROOM room_type
    SELECT
        'hotel', r.canonical_property_id, 'HAS_ROOM', 'room_type', r.room_group_id,
        'prism_room_groups', 1.0
    FROM prism_room_groups r
    WHERE r.active_status = 'active'
    UNION ALL
    -- Rate plan BOOKS room_type
    SELECT
        'rate_plan', rp.rate_plan_id, 'BOOKS', 'room_type', srm.room_group_id,
        'prism_hotel_rate_plans', srm.match_confidence
    FROM prism_hotel_rate_plans rp
    JOIN prism_supplier_room_mappings srm ON srm.mapping_id = rp.supplier_room_mapping_id
    WHERE rp.active_status = 'active'
    UNION ALL
    -- Hotel LOCATED_IN destination
    SELECT
        'hotel', p.canonical_id, 'LOCATED_IN', 'destination', p.destination_id,
        'prism_canonical_properties', p.confidence
    FROM prism_canonical_properties p
    WHERE p.destination_id IS NOT NULL AND p.active_status = 'active'
    UNION ALL
    -- Experience HAS_VARIANT experience_variant
    SELECT
        'experience', v.experience_group_id, 'HAS_VARIANT', 'experience_variant', v.variant_id,
        'prism_experience_variants', 1.0
    FROM prism_experience_variants v
    WHERE v.active_status = 'active'
    UNION ALL
    -- Experience variant INCLUDES inclusion
    SELECT
        'experience_variant', inc.variant_id, 'INCLUDES', 'inclusion', inc.inclusion_type,
        'prism_experience_inclusions', 1.0
    FROM prism_experience_inclusions inc
    WHERE inc.status = 'included'
    UNION ALL
    -- Location NEAR location (derived from cached route estimates <= 5km)
    SELECT
        'location', re.origin_location_id, 'NEAR', 'location', re.destination_location_id,
        'prism_route_estimates', CASE WHEN re.is_estimated = 1 THEN 0.85 ELSE 1.0 END
    FROM prism_route_estimates re
    WHERE re.distance_meters <= 5000
    UNION ALL
    -- Experience REQUIRES activity requirement
    SELECT
        'experience', ar.experience_group_id, 'REQUIRES', 'activity_requirement', CAST(ar.id AS TEXT),
        'prism_activity_requirements', 1.0
    FROM prism_activity_requirements ar
    UNION ALL
    -- Offer/rate plan HAS_POLICY cancellation_policy
    SELECT
        'rate_plan', rp.rate_plan_id, 'HAS_POLICY', 'cancellation_policy', rp.cancellation_policy_id,
        'prism_hotel_rate_plans', 1.0
    FROM prism_hotel_rate_plans rp
    WHERE rp.cancellation_policy_id IS NOT NULL
    UNION ALL
    -- Traveler PREFERS interest
    SELECT
        'traveler_profile', tw.profile_id, 'PREFERS', 'interest', tw.interest_category,
        'prism_traveler_interest_weights', tw.weight
    FROM prism_traveler_interest_weights tw
    WHERE tw.weight > 0
    UNION ALL
    -- Itinerary CONTAINS item
    SELECT
        'itinerary', it.itinerary_id, 'CONTAINS', it.item_type, it.product_ref_id,
        'prism_itinerary_items', 1.0
    FROM prism_itinerary_items it
    """,
)

# ------------------------------------------------------------------ Composite indexes aligned with actual query plans

PRISM_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_facts_group ON prism_experience_static_facts(experience_group_id, free_cancellation, transfer_included, guided)",
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_facts_destination ON prism_experience_static_facts(destination)",
    # Existing core indexes
    "CREATE INDEX IF NOT EXISTS idx_prism_raw_lookup ON prism_raw_records(kind, supplier, external_id, raw_hash)",
    "CREATE INDEX IF NOT EXISTS idx_prism_quarantine_run ON prism_quarantine(run_id, disposition)",
    "CREATE INDEX IF NOT EXISTS idx_prism_props_dest_name ON prism_canonical_properties(destination, normalized_name)",
    "CREATE INDEX IF NOT EXISTS idx_prism_props_dest_id ON prism_canonical_properties(destination_id, active_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_rooms_prop ON prism_room_groups(canonical_property_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_dest_attr ON prism_experience_groups(destination, normalized_attraction)",
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_dest_id ON prism_experience_groups(destination_id, active_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_offers_active ON prism_offers(kind, destination, active)",
    "CREATE INDEX IF NOT EXISTS idx_prism_offers_dest_id ON prism_offers(destination_id, kind, active, available)",
    "CREATE INDEX IF NOT EXISTS idx_prism_offers_supplier ON prism_offers(supplier, supplier_entity_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_offers_canonical ON prism_offers(kind, canonical_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_links_supplier ON prism_supplier_links(kind, supplier, supplier_entity_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_links_canonical ON prism_supplier_links(kind, canonical_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_blocks_lookup ON prism_blocking_keys(kind, block_key)",
    "CREATE INDEX IF NOT EXISTS idx_prism_blocks_offer ON prism_blocking_keys(offer_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_itins_demo ON prism_itineraries(is_demo, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_prism_audit_entity ON prism_audit_log(entity_type, entity_id)",
    # Geography & suppliers
    "CREATE INDEX IF NOT EXISTS idx_prism_locations_dest_type ON prism_locations(destination_id, location_type, neighborhood)",
    "CREATE INDEX IF NOT EXISTS idx_prism_hotel_aliases_norm ON prism_hotel_aliases(normalized_alternate_name)",
    "CREATE INDEX IF NOT EXISTS idx_prism_sup_hotel_map_canon ON prism_supplier_hotel_mappings(canonical_property_id, mapping_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_sup_room_map_group ON prism_supplier_room_mappings(room_group_id, mapping_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_hotel_media_prop ON prism_hotel_media(canonical_property_id, display_order)",
    # Rate plans & high-volume dated quotes (crucial for FULL & 1M-row STRESS queries!)
    "CREATE INDEX IF NOT EXISTS idx_prism_rate_plans_room ON prism_hotel_rate_plans(supplier_room_mapping_id, active_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_rate_plans_offer ON prism_hotel_rate_plans(offer_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_hotel_quotes_plan_date ON prism_hotel_rate_quotes(rate_plan_id, stay_date, availability_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_hotel_quotes_date_avail ON prism_hotel_rate_quotes(stay_date, availability_status, guest_occupancy, total_payable_amount)",
    "CREATE INDEX IF NOT EXISTS idx_prism_hotel_quotes_expires ON prism_hotel_rate_quotes(expires_at)",
    # Experience variants, departures & dated quotes
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_variants_group ON prism_experience_variants(experience_group_id, active_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_sup_exp_map_group ON prism_supplier_experience_mappings(experience_group_id, variant_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_sup_exp_map_offer ON prism_supplier_experience_mappings(offer_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_departures_var_date ON prism_experience_departures(variant_id, departure_date, operating_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_quotes_map_date ON prism_experience_quotes(supplier_experience_mapping_id, applicable_date, availability_status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_exp_quotes_date_avail ON prism_experience_quotes(applicable_date, availability_status, total_payable_amount)",
    "CREATE INDEX IF NOT EXISTS idx_prism_price_comp_ref ON prism_price_components(offer_kind, offer_ref_id)",
    # Entity resolution & review queue
    "CREATE INDEX IF NOT EXISTS idx_prism_match_cand_status ON prism_match_candidates(entity_type, status)",
    "CREATE INDEX IF NOT EXISTS idx_prism_match_ev_cand ON prism_match_evidence(candidate_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_match_dec_cand ON prism_entity_match_decisions(candidate_id, decided_at)",
    "CREATE INDEX IF NOT EXISTS idx_prism_review_queue_status ON prism_match_review_queue(status, priority, entity_type)",
    "CREATE INDEX IF NOT EXISTS idx_prism_map_hist_entity ON prism_entity_mapping_history(entity_type, supplier_id, external_id)",
    # Logistics, itineraries, ripple & trust radar
    "CREATE INDEX IF NOT EXISTS idx_prism_routes_od ON prism_route_estimates(origin_location_id, destination_location_id, transport_mode)",
    "CREATE INDEX IF NOT EXISTS idx_prism_op_hours_entity ON prism_operating_hours(entity_type, entity_id, weekday)",
    "CREATE INDEX IF NOT EXISTS idx_prism_itin_items_rev ON prism_itinerary_items(itinerary_id, revision, day_number)",
    # Ripple / operator "which saved itineraries use these offers?" seeks by offer (covering: no table lookups).
    "CREATE INDEX IF NOT EXISTS idx_prism_itin_items_offer ON prism_itinerary_items(offer_ref_id, itinerary_id, revision)",
    "CREATE INDEX IF NOT EXISTS idx_prism_itin_legs_rev ON prism_itinerary_transport_legs(itinerary_id, revision, day_number)",
    "CREATE INDEX IF NOT EXISTS idx_prism_change_req_itin ON prism_change_requests(itinerary_id, requested_at)",
    "CREATE INDEX IF NOT EXISTS idx_prism_impact_deltas_prev ON prism_impact_deltas(preview_id, delta_category)",
    "CREATE INDEX IF NOT EXISTS idx_prism_op_events_sup_time ON prism_supplier_operational_events(supplier_id, occurred_at)",
    "CREATE INDEX IF NOT EXISTS idx_prism_op_events_sup_dest ON prism_supplier_operational_events(supplier_id, destination_id, event_type)",
    "CREATE INDEX IF NOT EXISTS idx_prism_reval_sup_time ON prism_quote_revalidation_events(supplier_id, revalidated_at)",
    "CREATE INDEX IF NOT EXISTS idx_prism_trust_snap_sup ON prism_supplier_reliability_snapshots(supplier_id, destination_id, computed_at)",
    "CREATE INDEX IF NOT EXISTS idx_prism_context_obs_dest ON prism_contextual_observations(destination_id, observation_type, valid_from, valid_until)",
    "CREATE INDEX IF NOT EXISTS idx_prism_eval_match_split ON prism_eval_match_examples(entity_type, dataset_split, difficulty_category)",
    "CREATE INDEX IF NOT EXISTS idx_prism_jobs_status_created ON prism_jobs(status, created_at)",
    # V7: Materialized KG edge seeks & hot current hotel quote lookups
    "CREATE INDEX IF NOT EXISTS idx_prism_kg_edges_src ON prism_kg_edges(source_entity_id, source_entity_type, relationship_type)",
    "CREATE INDEX IF NOT EXISTS idx_prism_kg_edges_dst ON prism_kg_edges(target_entity_id, target_entity_type, relationship_type)",
    "CREATE INDEX IF NOT EXISTS idx_prism_kg_edges_rel_dest ON prism_kg_edges(relationship_type, destination_id)",
    "CREATE INDEX IF NOT EXISTS idx_prism_kg_edges_type_rel ON prism_kg_edges(source_entity_type, relationship_type)",
    "CREATE INDEX IF NOT EXISTS idx_prism_hotel_quotes_cur_date ON prism_hotel_rate_quotes_current(stay_date, availability_status, guest_occupancy)",
    # V8: TBO staging replay cache, hard quota ledger & dead-letter quarantine triage
    "CREATE INDEX IF NOT EXISTS idx_prism_replay_conn_ep ON prism_connector_replay_cache(connector_id, endpoint_name, recorded_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_prism_quota_conn_win ON prism_connector_quota_ledger(connector_id, quota_window)",
    "CREATE INDEX IF NOT EXISTS idx_prism_quarantine_status ON prism_quarantine(resolution_status, created_at DESC)",
    # V10: PRISM hotel-only / ground booking confirmations
    "CREATE INDEX IF NOT EXISTS idx_prism_res_itinerary ON prism_reservations(itinerary_id, confirmed_at DESC)",
)

# Additive columns applied cleanly when upgrading pre-existing PRISM tables from an older checkout.
ADDITIVE_COLUMN_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    # Legacy table upgrades
    ("packages", "catalog_fingerprint", "TEXT"),
    ("packages", "proven_minimum", "INTEGER NOT NULL DEFAULT 0 CHECK (proven_minimum IN (0, 1))"),
    # Pre-existing PRISM V1 -> V2/V4 column upgrades
    ("prism_ingestion_runs", "supplier_id", "TEXT REFERENCES prism_suppliers(supplier_id) ON DELETE SET NULL"),
    ("prism_ingestion_runs", "batch_profile", "TEXT DEFAULT 'fixture'"),
    ("prism_ingestion_runs", "started_at", "TEXT"),
    ("prism_ingestion_runs", "completed_at", "TEXT"),
    ("prism_ingestion_runs", "duplicate_count", "INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0)"),
    ("prism_ingestion_runs", "adapter_version", "TEXT NOT NULL DEFAULT '1.0'"),
    ("prism_ingestion_runs", "failure_summary", "TEXT"),
    ("prism_raw_records", "source_timestamp", "TEXT"),
    ("prism_raw_records", "processing_status", "TEXT NOT NULL DEFAULT 'normalized'"),
    ("prism_canonical_properties", "destination_id", "TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL"),
    ("prism_canonical_properties", "location_id", "TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL"),
    ("prism_canonical_properties", "property_type", "TEXT NOT NULL DEFAULT 'hotel'"),
    ("prism_canonical_properties", "star_category", "INTEGER"),
    ("prism_canonical_properties", "description", "TEXT"),
    ("prism_canonical_properties", "check_in_time", "TEXT DEFAULT '15:00'"),
    ("prism_canonical_properties", "check_out_time", "TEXT DEFAULT '11:00'"),
    ("prism_canonical_properties", "quality_rating", "REAL"),
    ("prism_canonical_properties", "rating_count", "INTEGER"),
    ("prism_canonical_properties", "rating_source", "TEXT DEFAULT 'synthetic'"),
    ("prism_canonical_properties", "active_status", "TEXT NOT NULL DEFAULT 'active'"),
    ("prism_canonical_properties", "dataset_profile", "TEXT NOT NULL DEFAULT 'fixture'"),
    ("prism_room_groups", "canonical_room_name", "TEXT"),
    ("prism_room_groups", "max_adults", "INTEGER"),
    ("prism_room_groups", "max_children", "INTEGER"),
    ("prism_room_groups", "room_size_unit", "TEXT NOT NULL DEFAULT 'sqm'"),
    ("prism_room_groups", "view_type", "TEXT"),
    ("prism_room_groups", "smoking_policy", "TEXT DEFAULT 'non_smoking'"),
    ("prism_room_groups", "accessibility_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("prism_room_groups", "amenities_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("prism_room_groups", "active_status", "TEXT NOT NULL DEFAULT 'active'"),
    ("prism_experience_groups", "destination_id", "TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL"),
    ("prism_experience_groups", "location_id", "TEXT REFERENCES prism_locations(location_id) ON DELETE SET NULL"),
    ("prism_experience_groups", "experience_category", "TEXT NOT NULL DEFAULT 'cultural_tour'"),
    ("prism_experience_groups", "description", "TEXT"),
    ("prism_experience_groups", "interest_tags_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("prism_experience_groups", "accessibility_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("prism_experience_groups", "physical_intensity", "TEXT DEFAULT 'moderate'"),
    ("prism_experience_groups", "indoor_outdoor_type", "TEXT DEFAULT 'outdoor'"),
    ("prism_experience_groups", "weather_sensitivity", "TEXT DEFAULT 'moderate'"),
    ("prism_experience_groups", "quality_rating", "REAL"),
    ("prism_experience_groups", "active_status", "TEXT NOT NULL DEFAULT 'active'"),
    ("prism_experience_groups", "dataset_profile", "TEXT NOT NULL DEFAULT 'fixture'"),
    ("prism_offers", "destination_id", "TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL"),
    ("prism_offers", "supplier_id", "TEXT REFERENCES prism_suppliers(supplier_id) ON DELETE SET NULL"),
    ("prism_offers", "rate_plan_id", "TEXT"),
    ("prism_offers", "variant_id", "TEXT REFERENCES prism_experience_variants(variant_id) ON DELETE SET NULL"),
    ("prism_offers", "dataset_profile", "TEXT NOT NULL DEFAULT 'fixture'"),
    ("prism_itineraries", "destination_id", "TEXT REFERENCES prism_destinations(destination_id) ON DELETE SET NULL"),
    ("prism_itineraries", "owner_profile_id", "TEXT REFERENCES prism_traveler_profiles(profile_id) ON DELETE SET NULL"),
    ("prism_itineraries", "lifecycle_status", "TEXT NOT NULL DEFAULT 'accepted'"),
    ("prism_itineraries", "dataset_profile", "TEXT NOT NULL DEFAULT 'fixture'"),
    ("prism_itinerary_revisions", "parent_revision", "INTEGER"),
    ("prism_itinerary_revisions", "selected_objective", "TEXT DEFAULT 'Balanced'"),
    ("prism_itinerary_revisions", "preferences_snapshot_json", "TEXT"),
    ("prism_itinerary_revisions", "budget_inr", "INTEGER"),
    ("prism_itinerary_revisions", "estimated_transport_minutes", "INTEGER"),
    ("prism_itinerary_revisions", "feasible", "INTEGER NOT NULL DEFAULT 1"),
    ("prism_itinerary_revisions", "version_status", "TEXT NOT NULL DEFAULT 'accepted'"),
    # V5: Consent-based preference learning (#25) & change-aware reoptimization observability (#28)
    ("prism_traveler_profiles", "learning_consent", "INTEGER NOT NULL DEFAULT 0 CHECK (learning_consent IN (0, 1))"),
    ("prism_traveler_profiles", "consent_updated_at", "TEXT"),
    ("prism_traveler_profiles", "retention_policy", "TEXT NOT NULL DEFAULT 'session_only'"),
    ("prism_optimization_runs", "solve_mode", "TEXT NOT NULL DEFAULT 'full'"),
    ("prism_optimization_runs", "input_fingerprint", "TEXT"),
    # V6: Write-time canonical group matching explanations (zero O(N^2) matching on cold snapshot reads)
    ("prism_canonical_properties", "reason_codes_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("prism_canonical_properties", "traveler_explanation", "TEXT"),
    ("prism_canonical_properties", "room_explanations_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("prism_experience_groups", "traveler_explanation", "TEXT"),
    # V8: Dead-letter quarantine triage & replay tracking (#01)
    ("prism_quarantine", "resolution_status", "TEXT NOT NULL DEFAULT 'open'"),
    ("prism_quarantine", "replayed_run_id", "TEXT"),
    ("prism_quarantine", "resolved_at", "TEXT"),
    ("prism_quarantine", "resolved_by", "TEXT"),
    # V12: tour-only bookings made before the party size was asked were for one person
    ("prism_sightseeing_bookings", "travelers", "INTEGER NOT NULL DEFAULT 1 CHECK (travelers >= 1)"),
)
