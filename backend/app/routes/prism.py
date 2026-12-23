"""PRISM multi-supplier discovery, ingestion, catalogue persistence, intelligence, and ground-trip impact routes."""

import json
import logging
import os
import threading
import time
from collections import OrderedDict
from datetime import date as calendar_date

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from hashlib import sha256

from app.db import db_path
from app.lib.catalog_identity import canonical_json
from app.lib.time import parse_date
from app.prism.explanations import RANKING_VERSION
from app.prism import fx
from app.prism.inventory import InventoryUnavailable
from app.prism.ml_ranking import get_active_ml_ranking, get_ml_ranking_state, set_ml_ranking_state
from app.prism.planning import discover, evaluate, rank_single_group, ripple
from app.prism.reoptimization import DiscoveryBusy, REOPT_CACHE, compute_input_fingerprint
from app.prism.telemetry import prism_span
from app.prism.schemas import (
    ConnectorSyncRequest,
    FxRatesUpsertRequest,
    IngestRequest,
    MlRankingModeRequest,
    OperatorContentResolveRequest,
    OperatorMergeRequest,
    OperatorRelinkRequest,
    OperatorReverseRequest,
    OperatorSplitRequest,
    PreferenceFeedbackRequest,
    Preferences,
    QuarantineDismissRequest,
    QuarantineReplayRequest,
    ResetTravelerProfileRequest,
    ConfirmPrismItineraryRequest,
    RevertItineraryRequest,
    ReviewResolutionRequest,
    RippleRequest,
    RunEvalSuiteRequest,
    SaveItineraryRequest,
    SightseeingBookingRequest,
    SaveTravelerProfileRequest,
    TravelerConsentRequest,
    UpdateItineraryRequest,
    UpdateTravelerProfileRequest,
    WhatIfApplyRequest,
    WhatIfRequest,
)
from app.repositories import prism_catalogue as repo
from app.repositories.prism_catalogue import (
    DemoResetForbidden,
    ItineraryNotFound,
    ItineraryRevisionConflict,
    OfferNotFound,
)
from app.repositories import prism_intelligence as intel
from app.services import prism_auto_inventory, prism_connectivity as connectivity
from app.services import prism_enrichment as enrichment
from app.services import prism_eval_lab as eval_lab
from app.services import prism_knowledge_graph as kg_service
from app.services import prism_operator as operator
from app.services import prism_what_if as what_if
from app.services.prism_enrichment import ContentValidationError
from app.services.prism_operator import (
    OperatorConflict,
    OperatorForbidden,
    OperatorUnauthorized,
    OperatorValidationError,
)
from app.services.prism_what_if import WhatIfApplyBlocked
from app.services.prism_sightseeing import (
    SightseeingConflict, book_sightseeing, browse_sightseeing, sightseeing_calendar,
    sightseeing_facets, sightseeing_receipt,
)
from app.services import photos as photo_service, supplier_tours
from app.services.prism_ingestion import (
    dismiss_quarantine_record,
    ensure_demo_catalogue_synced,
    ingest_batch,
    load_synced_snapshot,
    replay_quarantine_record,
    reset_demo_catalogue,
)


log = logging.getLogger(__name__)


def _invalid(message):
    return JSONResponse(status_code=422, content={'message': message})


class PrismRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def with_prism_errors(request: Request):
            try:
                return await handle(request)
            except (RequestValidationError, ValidationError) as error:
                messages = []
                for entry in error.errors():
                    if entry['type'] == 'json_invalid':
                        return _invalid('Use a valid JSON request body.')
                    parts = entry['loc']
                    location = '.'.join(str(part) for part in parts if part != 'body')
                    if location and entry['type'] != 'extra_forbidden':
                        messages.append(f"{location}: {entry['msg']}")
                    else:
                        messages.append(entry['msg'])
                return _invalid(' / '.join(messages))
            except HTTPException as error:
                if error.status_code != 400:
                    raise
                return _invalid('Use a valid JSON request body.')
            except InventoryUnavailable:
                log.exception('Could not load the PRISM sample inventory')
                return JSONResponse(status_code=503, content={
                    'message': 'The PRISM sample inventory is temporarily unavailable.',
                })
            except DemoResetForbidden as error:
                return JSONResponse(status_code=403, content={'message': str(error)})
            except OperatorUnauthorized as error:
                return JSONResponse(status_code=401, content={'message': str(error)})
            except OperatorForbidden as error:
                return JSONResponse(status_code=403, content={'message': str(error)})
            except (OperatorValidationError, ContentValidationError) as error:
                return _invalid(str(error))
            except WhatIfApplyBlocked as error:
                return JSONResponse(status_code=422, content={
                    'message': str(error),
                    'violations': error.violations,
                })
            except (OfferNotFound, ItineraryNotFound, LookupError) as error:
                return JSONResponse(status_code=404, content={'message': str(error)})
            except OperatorConflict as error:
                return JSONResponse(status_code=409, content={
                    'message': str(error),
                    'current_revision': error.current_revision,
                })
            except ItineraryRevisionConflict as error:
                return JSONResponse(status_code=409, content={
                    'message': str(error),
                    'current_revision': error.current,
                })

        return with_prism_errors


router = APIRouter(prefix='/prism', tags=['PRISM multi-supplier travel intelligence'], route_class=PrismRoute)


def _attach_available_destinations(result: dict) -> dict:
    dests = [d['name'] for d in intel.list_destinations() if d['counts']['canonical_hotels'] > 0]
    if dests:
        result['available_destinations'] = dests
    result['supported_date_range'] = repo.get_supported_date_range()
    return result


def _client_host(request: Request) -> str | None:
    # Behind a reverse proxy the TCP peer is loopback; report a non-loopback sentinel so operator auth fails closed.
    if operator.has_proxy_forwarding_headers(request.headers):
        return operator.PROXIED_CLIENT_HOST
    return request.client.host if request.client is not None else None


def require_operator_read(
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
) -> dict[str, str]:
    """Guard for GET endpoints that expose operator data: same RBAC and host checks as the write endpoints."""
    return operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )


def _serve_discovery_response(
    request: Request,
    prefs: dict,
    *,
    compact: bool = False,
    background_tasks: BackgroundTasks | None = None,
    source: str = "discover",
) -> Response:
    """Wave 2 O1 + Wave 3 B4/O7: Per-destination HTTP gzip cache BEFORE dated-quote SQL + OTel spans + live telemetry."""
    t0 = time.perf_counter()
    with prism_span(
        "prism.http.discover",
        {"prism.destination": prefs.get("destination"), "prism.compact": bool(compact), "prism.source": source},
    ) as span:
        ensure_demo_catalogue_synced()
        dest_rev = repo.dated_revision_token(prefs.get("destination"))
        active_ml_mode, active_ml_model = get_active_ml_ranking()
        active_ml_fp = (
            active_ml_model.artifact_fingerprint
            if (active_ml_mode != "deterministic" and active_ml_model is not None)
            else None
        )
        http_fp = compute_input_fingerprint(
            db_key=str(db_path()),
            catalogue_revision=dest_rev,
            preferences=prefs,
            ranking_version=RANKING_VERSION,
            ranking_mode=active_ml_mode,
            ml_artifact_fingerprint=active_ml_fp,
            compact=compact,
        )
        accepts_gzip = "gzip" in (request.headers.get("accept-encoding") or "").lower()

        def build() -> dict:
            snapshot = load_synced_snapshot(
                destination=prefs['destination'],
                start_date=prefs['start_date'],
                days=prefs['days'],
                adults=prefs['adults'],
            )
            return _attach_available_destinations(discover(prefs, snapshot, compact=compact))

        try:
            (raw_bytes, gz_bytes, meta), status = REOPT_CACHE.resolve_http_discovery(
                http_fp, prefs["destination"], build,
            )
        except DiscoveryBusy:
            return JSONResponse(
                status_code=503, headers={"Retry-After": "1"},
                content={"message": "Search is busy. Please retry in a moment."},
            )

        span.set_attribute("prism.http_cache_hit", status == "HIT")
        span.set_attribute("prism.http_coalesced", status == "COALESCED")
        if background_tasks is not None:
            background_tasks.add_task(
                intel.record_optimization_telemetry,
                prefs,
                meta,
                source=source,
                solve_mode_override="incremental" if status != "MISS" else None,
                runtime_ms=(time.perf_counter() - t0) * 1000.0,
            )
        headers = {"Vary": "Accept-Encoding", "X-PRISM-Cache": status}
        if accepts_gzip:
            headers["Content-Encoding"] = "gzip"
        return Response(
            content=gz_bytes if accepts_gzip else raw_bytes,
            media_type="application/json",
            headers=headers,
        )


@router.get('/demo')
def demo(request: Request, background_tasks: BackgroundTasks, compact: bool = Query(default=False)):
    """Deterministic Bali baseline and reset target backed by SQLite-persisted catalogue."""
    prefs = Preferences().model_dump()
    return _serve_discovery_response(
        request,
        prefs,
        compact=compact,
        background_tasks=background_tasks,
        source="demo",
    )


@router.post('/discover')
def discovery(
    request: Request,
    preferences: Preferences,
    background_tasks: BackgroundTasks,
    compact: bool = Query(default=False),
):
    prefs = preferences.model_dump()
    # Keep the per-request supplier check out of the shared, compressed plan cache.
    source, checked = "local", None
    if prism_auto_inventory.search_allowed(_client_host(request), request.headers):
        ensure_demo_catalogue_synced()
        source, checked = prism_auto_inventory.check_stays(preferences)
    response = _serve_discovery_response(
        request,
        prefs,
        compact=compact,
        background_tasks=background_tasks,
        source="discover",
    )
    response.headers["X-PRISM-Stay-Source"] = source
    if checked:
        response.headers["X-PRISM-Stay-Checked-At"] = checked
    return response


@router.get('/groups/{group_id}/offers')
def group_offers(
    group_id: str,
    kind: str = Query(default='hotel'),
    destination: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    days: int | None = Query(default=None, ge=1, le=14),
    adults: int | None = Query(default=None, ge=1, le=10),
    budget: int | None = Query(default=None, ge=1000, le=10_000_000),
    pace: str | None = Query(default=None),
    flexible_cancellation: bool | None = Query(default=None),
    min_quality: float | None = Query(default=None, ge=0, le=5),
    interests: str | None = Query(default=None),
    required_amenities: str | None = Query(default=None),
    travel_dna: str | None = Query(default=None),
    if_none_match: str | None = Header(default=None),
):
    """Wave 2 O1: Lazily return full ranked supplier offers for a single canonical hotel or experience group (ETag/304)."""
    if kind not in ('hotel', 'experience'):
        return _invalid("kind must be 'hotel' or 'experience'.")
    ensure_demo_catalogue_synced()
    resolved_dest = destination or repo.lookup_group_destination(group_id, kind=kind)
    if resolved_dest is None:
        raise LookupError(f"Unknown {kind} group '{group_id}'.")

    raw_prefs: dict = {'destination': resolved_dest}
    if travel_dna is not None:
        try:
            raw_prefs['travel_dna'] = json.loads(travel_dna)
        except ValueError:
            return _invalid('travel_dna must be a valid JSON object.')
    if start_date is not None:
        raw_prefs['start_date'] = start_date
    if days is not None:
        raw_prefs['days'] = days
    if adults is not None:
        raw_prefs['adults'] = adults
    if budget is not None:
        raw_prefs['budget'] = budget
    if pace is not None:
        raw_prefs['pace'] = pace
    if flexible_cancellation is not None:
        raw_prefs['flexible_cancellation'] = flexible_cancellation
    if min_quality is not None:
        raw_prefs['min_quality'] = min_quality
    if interests is not None:
        # An absent parameter selects defaults. An explicit [] means the traveler cleared every interest.
        raw_prefs['interests'] = [] if interests == '[]' else [tok.strip() for tok in interests.split(',') if tok.strip()]
    if required_amenities is not None:
        raw_prefs['required_amenities'] = required_amenities.split(',')

    prefs = Preferences.model_validate(raw_prefs).model_dump()
    cat_rev = repo.dated_revision_token(prefs.get('destination'))
    active_ml_mode, active_ml_model = get_active_ml_ranking()
    active_ml_fp = (
        active_ml_model.artifact_fingerprint
        if (active_ml_mode != "deterministic" and active_ml_model is not None)
        else None
    )
    etag_seed = canonical_json({
        'rev': cat_rev,
        'gid': group_id,
        'kind': kind,
        'prefs': prefs,
        'rv': RANKING_VERSION,
        'rm': active_ml_mode,
        'ml_fp': active_ml_fp,
    })
    etag = f'"prism-grp-{sha256(etag_seed.encode("utf-8")).hexdigest()[:16]}"'
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers={'ETag': etag, 'Cache-Control': 'private, max-age=30'})

    snapshot = load_synced_snapshot(
        destination=prefs['destination'],
        start_date=prefs['start_date'],
        days=prefs['days'],
        adults=prefs['adults'],
    )
    payload = rank_single_group(prefs, snapshot, group_id=group_id, kind=kind)
    return JSONResponse(content=payload, headers={'ETag': etag, 'Cache-Control': 'private, max-age=30'})


RIPPLE_CACHE_DEFAULT_MAX = 256


def _ripple_cache_max_entries() -> int:
    raw = (os.environ.get('PRISM_RIPPLE_CACHE_MAX') or '').strip()
    if not raw:
        return RIPPLE_CACHE_DEFAULT_MAX
    try:
        return max(0, int(raw))
    except ValueError:
        return RIPPLE_CACHE_DEFAULT_MAX


class _RippleResponseCache:
    """Bounded thread-safe LRU of encoded successful /ripple bodies (immutable bytes, so hits cannot be mutated)."""

    def __init__(self) -> None:
        self._entries: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            body = self._entries.get(key)
            if body is not None:
                self._entries.move_to_end(key)
            return body

    def put(self, key: str, body: bytes) -> None:
        limit = _ripple_cache_max_entries()
        if limit <= 0:
            return
        with self._lock:
            self._entries[key] = body
            self._entries.move_to_end(key)
            while len(self._entries) > limit:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


RIPPLE_CACHE = _RippleResponseCache()


def clear_ripple_cache() -> None:
    """Drop every cached /ripple response (used by tests and after catalogue resets)."""
    RIPPLE_CACHE.clear()


@router.post('/ripple')
def impact(request: RippleRequest):
    ensure_demo_catalogue_synced()
    prefs = request.preferences.model_dump()
    active_ml_mode, active_ml_model = get_active_ml_ranking()
    active_ml_fp = (
        active_ml_model.artifact_fingerprint
        if (active_ml_mode != "deterministic" and active_ml_model is not None)
        else None
    )
    cache_key = canonical_json({
        'db': str(db_path()),
        'rev': repo.dated_revision_token(prefs.get('destination')),
        'req': request.model_dump(),
        'rv': RANKING_VERSION,
        'rm': active_ml_mode,
        'ml_fp': active_ml_fp,
    })
    cached = RIPPLE_CACHE.get(cache_key)
    if cached is not None:
        return Response(content=cached, media_type='application/json', headers={'X-PRISM-Cache': 'HIT'})

    snapshot = load_synced_snapshot(
        destination=prefs['destination'],
        start_date=prefs['start_date'],
        days=prefs['days'],
        adults=prefs['adults'],
    )
    try:
        result = ripple(request.model_dump(), snapshot)
    except ValidationError:
        raise
    except ValueError as error:
        return _invalid(str(error))
    response = JSONResponse(content=jsonable_encoder(result), headers={'X-PRISM-Cache': 'MISS'})
    RIPPLE_CACHE.put(cache_key, bytes(response.body))
    return response


@router.post('/what-if')
def simulate_what_if_scenario(request: WhatIfRequest, background_tasks: BackgroundTasks):
    """Feature #23: Non-destructive multi-axis What-If simulation against immutable baseline."""
    t0 = time.perf_counter()
    try:
        res = what_if.simulate_what_if(request)
    except ValidationError:
        raise
    except ValueError as error:
        return _invalid(str(error))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    sc_prefs = (res.get('scenario') or {}).get('preferences') or request.baseline_preferences.model_dump()
    background_tasks.add_task(
        intel.record_optimization_telemetry,
        sc_prefs,
        res,
        source='what_if',
        solve_mode_override=(res.get('reoptimization') or {}).get('solve_mode'),
        runtime_ms=elapsed_ms,
    )
    return res


@router.post('/what-if/apply')
def apply_what_if_scenario(request: WhatIfApplyRequest):
    """Feature #23: Explicit validated commit of a simulated scenario with live quote & revision checks."""
    result = what_if.apply_what_if(request)
    result['discovery'] = _attach_available_destinations(result['discovery'])
    return result


# ------------------------------------------------------------------ Multi-destination & Paginated Catalogue

@router.get('/destinations')
def destinations():
    """List active PRISM destinations with timezone, default currency, neighborhoods, offer counts, and supported date window."""
    ensure_demo_catalogue_synced()
    existing = intel.list_destinations()
    return {
        'destinations': existing,
        'sightseeing_destinations': supplier_tours.sightseeing_destinations(existing),
        'supported_date_range': repo.get_supported_date_range(),
    }


@router.get('/catalogue/hotels')
def search_hotels(
    destination: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    ids_only: bool = Query(default=False),
    min_quality: float | None = Query(default=None, ge=0, le=5),
    property_type: str | None = Query(default=None),
    refundable: bool | None = Query(default=None),
    amenity: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """Paginated indexed canonical hotel directory across destinations (alias & verified amenity search)."""
    ensure_demo_catalogue_synced()
    return intel.query_paginated_hotels(
        destination=destination,
        q=q,
        ids_only=ids_only,
        min_quality=min_quality,
        property_type=property_type,
        refundable=refundable,
        amenity=amenity,
        limit=limit,
        offset=offset,
    )


# ------------------------------------------------------------------ Feature #07: Lazy Content Enrichment & Licensed Media

@router.get('/content/hotels/{canonical_id}')
def hotel_content_enrichment(
    canonical_id: str,
    if_none_match: str | None = Header(default=None),
):
    """Lazy canonical hotel enrichment: deduplicated licensed media, tri-state/conflicting property amenities,
    strictly separate room-specific attributes, aliases, and fact-grounded summary (ETag + 304)."""
    ensure_demo_catalogue_synced()
    payload, etag = enrichment.get_hotel_enrichment(canonical_id)
    headers = {'ETag': etag, 'Cache-Control': 'private, must-revalidate'}
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)
    return JSONResponse(content=payload, headers=headers)


@router.get('/content/experiences/{experience_group_id}')
def experience_content_enrichment(
    experience_group_id: str,
    if_none_match: str | None = Header(default=None),
):
    """Lazy canonical experience enrichment: structured variants, inclusions, physical requirements & operating hours."""
    ensure_demo_catalogue_synced()
    payload, etag = enrichment.get_experience_enrichment(experience_group_id)
    headers = {'ETag': etag, 'Cache-Control': 'private, must-revalidate'}
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)
    return JSONResponse(content=payload, headers=headers)


@router.get('/media/{media_id}/image')
def serve_prism_media(
    media_id: str,
    if_none_match: str | None = Header(default=None),
):
    """Serve a verified local licensed project media asset (strictly confined to images/, never scrapes external URLs)."""
    ensure_demo_catalogue_synced()
    path, etag = enrichment.resolve_media_file(media_id)
    headers = {'ETag': etag, 'Cache-Control': 'public, max-age=86400'}
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)
    media_type = 'image/png' if path.suffix.lower() == '.png' else 'image/webp' if path.suffix.lower() == '.webp' else 'image/jpeg'
    return FileResponse(path, media_type=media_type, headers=headers)


@router.post('/operator/content/resolve')
def operator_resolve_content(
    request: OperatorContentResolveRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized operator workflow to resolve conflicting amenities, verify/reject media, or update canonical copy."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return enrichment.resolve_operator_content(request, actor=auth['actor'])


def _sightseeing_filters(
    catalogue_only: bool = Query(default=False),
    destination: str = Query(default="Dubai", min_length=1, max_length=100, pattern=r".*\S.*"),
    q: str | None = Query(default=None, max_length=200),
    country: str | None = Query(default=None, max_length=100),
    supplier: str | None = Query(default=None, pattern=r"^Supplier[AB]$"),
    meal_type: str | None = Query(default=None, pattern=r"^(breakfast|lunch|dinner|brunch)$"),
    refundable: bool | None = Query(default=None),
    category: str | None = Query(default=None, max_length=100),
    group_id: str | None = Query(default=None, max_length=256),
    free_cancellation: bool | None = Query(default=None),
    transfer: bool | None = Query(default=None),
    guided: bool | None = Query(default=None),
    language: str | None = Query(default=None, max_length=32),
    meal: bool | None = Query(default=None),
    max_duration_minutes: int | None = Query(default=None, ge=1, le=1440),
    max_price_inr: int | None = Query(default=None, ge=1, le=10_000_000),
    sort: str | None = Query(default=None, pattern=r"^price$"),
):
    return dict(
        destination=destination, q=q, country=country, supplier=supplier, refundable=refundable, catalogue_only=catalogue_only,
        meal_type=meal_type, category=category, group_id=group_id,
        free_cancellation=free_cancellation, transfer=transfer, guided=guided, language=language, meal=meal,
        max_duration_minutes=max_duration_minutes, max_price_inr=max_price_inr, sort=sort,
    )


@router.get('/sightseeing')
def sightseeing(
    filters: dict = Depends(_sightseeing_filters),
    date: calendar_date | None = Query(default=None),
    limit: int = Query(default=12, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """Compare supplier variants, optionally restricted to exact stored quotes on a single date."""
    ensure_demo_catalogue_synced()
    return browse_sightseeing(date=date.isoformat() if date else None, limit=limit, offset=offset, **filters)


@router.get('/sightseeing/calendar')
def calendar_for_sightseeing(
    start: str = Query(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
    days: int = Query(default=7, ge=1, le=31),
    filters: dict = Depends(_sightseeing_filters),
):
    """Summarize exact stored quotes for every date in the requested interval."""
    try:
        first_day = parse_date(start)
    except ValueError:
        return _invalid("Enter a valid calendar start date in YYYY-MM-DD format")
    if (calendar_date.max - first_day).days < days - 1:
        return _invalid("Calendar exceeds the supported date range")
    ensure_demo_catalogue_synced()
    return sightseeing_calendar(start=first_day, days=days, **filters)


@router.get('/catalogue/experiences')
def search_experiences(
    destination: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    ids_only: bool = Query(default=False),
    interest: str | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    free_cancellation: bool | None = Query(default=None),
    transfer: bool | None = Query(default=None),
    guided: bool | None = Query(default=None),
    language: str | None = Query(default=None, max_length=32),
    meal: bool | None = Query(default=None),
    max_duration_minutes: int | None = Query(default=None, ge=1, le=1440),
):
    """Paginated indexed canonical experience directory across destinations.

    The inclusion filters are answered from static facts stored per supplier listing, never a supplier call.
    """
    ensure_demo_catalogue_synced()
    return intel.query_paginated_experiences(
        destination=destination,
        q=q,
        ids_only=ids_only,
        interest=interest,
        category=category,
        limit=limit,
        offset=offset,
        free_cancellation=free_cancellation,
        transfer=transfer,
        guided=guided,
        language=language,
        meal=meal,
        max_duration_minutes=max_duration_minutes,
    )


@router.get('/catalogue/experiences/facets')
def experience_facets(destination: str | None = Query(default=None), catalogue_only: bool = False):
    """Counts behind each listing filter, plus how many records the last refresh had to re-extract."""
    ensure_demo_catalogue_synced()
    return sightseeing_facets(destination, catalogue_only)


@router.post('/sightseeing/bookings')
def confirm_sightseeing(request: SightseeingBookingRequest):
    """Record one simulated tour booking without payment or supplier reservation."""
    try:
        return book_sightseeing(request)
    except SightseeingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get('/sightseeing/bookings/{reference}')
def lookup_sightseeing(reference: str):
    """Retrieve a standalone demo receipt independent of the current catalogue."""
    receipt = sightseeing_receipt(reference)
    if receipt is None:
        raise HTTPException(status_code=404, detail="Sightseeing booking not found.")
    return receipt


@router.get('/sightseeing/listings/{listing_id}')
def sightseeing_listing(listing_id: str):
    """Expanded supplier content and the exact recorded starting prices."""
    detail = supplier_tours.listing_details(listing_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Tour listing not found")
    return detail


@router.get('/sightseeing/photos/{slug}')
def sightseeing_photo(
    slug: str,
    w: int | None = Query(default=640, ge=80, le=720),
    if_none_match: str | None = Header(default=None),
):
    """Serve a verified local Wikimedia Commons photo for a sample-catalogue sightseeing attraction."""
    path = photo_service.sightseeing_photo_path(slug)
    if path is None:
        raise HTTPException(status_code=404, detail="Sightseeing photo not found.")
    data, etag = photo_service.cached_image_bytes(path, width=w)
    headers = {'ETag': etag, 'Cache-Control': 'public, max-age=86400'}
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type='image/jpeg', headers=headers)


# ------------------------------------------------------------------ Feature #01: Supplier Ingestion

@router.post('/ingest')
def ingest_supplier_feed(
    request: IngestRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized supplier feed ingestion with per-row quarantine & version history."""
    operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    if request.payload is not None:
        payload = request.payload
    else:
        payload = {'hotels': request.hotels, 'experiences': request.experiences}
        if request.records:
            payload['records'] = request.records
    return ingest_batch(
        payload,
        source_name=request.source_name,
        adapter_name=request.adapter,
        data_mode=request.data_mode,
        policy=request.policy,
    )


# ------------------------------------------------------------------ Feature #10: Catalogue Persistence & Provenance

# Catalogue status fields any traveler may see (the plan view's "Catalogue provenance" panel); manifests,
# fixture fingerprint and the latest ingestion run (source names, run ids) are operator-only.
_PUBLIC_CATALOGUE_STATUS_KEYS = ('storage', 'catalogue_revision', 'data_modes', 'counts', 'supported_date_range')


@router.get('/catalogue/status')
def catalogue_status(
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Persisted catalogue counts and data modes; operators also get manifests and the latest ingestion run."""
    ensure_demo_catalogue_synced()
    status = repo.get_catalogue_status()
    if x_prism_operator_role or x_prism_operator_token:
        operator.authorize_operator(
            role_header=x_prism_operator_role,
            token_header=x_prism_operator_token,
            actor_header=x_prism_operator_actor,
            client_host=_client_host(http_request),
        )
        return status
    return {key: status[key] for key in _PUBLIC_CATALOGUE_STATUS_KEYS if key in status}


@router.get('/catalogue/ingestion-runs')
def ingestion_runs(
    limit: int = Query(default=25, ge=1, le=100),
    run_id: str | None = Query(default=None),
    _auth: dict = Depends(require_operator_read),
):
    """List ingestion run history and individual quarantined records."""
    ensure_demo_catalogue_synced()
    return repo.list_ingestion_runs(limit=limit, run_id=run_id)


@router.get('/offers/{offer_id}/versions')
def offer_versions(offer_id: str, _auth: dict = Depends(require_operator_read)):
    """Inspect traceable offer/quote version history, canonical link, and raw source provenance."""
    ensure_demo_catalogue_synced()
    return repo.get_offer_history(offer_id)


@router.post('/demo/reset')
def reset_demo(
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized isolated demo reset (off by default; requires PRISM_ALLOW_DEMO_RESET=true and operator auth)."""
    operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return reset_demo_catalogue()


# ------------------------------------------------------------------ Intelligence Foundations (Trust Radar, Travel DNA, Review Queue, KG)

@router.get('/suppliers/trust')
def supplier_trust(
    destination: str | None = Query(default=None),
    _auth: dict = Depends(require_operator_read),
):
    """Dynamic Bayesian Supplier Trust Radar computed from recorded operational & revalidation events."""
    ensure_demo_catalogue_synced()
    return {
        'destination': destination,
        'suppliers': intel.compute_supplier_trust(destination=destination),
    }


@router.get('/suppliers/trust/{supplier_id}/events')
def supplier_trust_events(
    supplier_id: str,
    destination: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=100),
    _auth: dict = Depends(require_operator_read),
):
    """Feature #15 operator anomaly drill-down: deduplicated non-PII operational & revalidation events."""
    ensure_demo_catalogue_synced()
    try:
        return intel.get_supplier_trust_events(
            supplier_id, destination=destination, event_type=event_type, limit=limit
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get('/traveler-profiles')
def traveler_profiles(limit: int = Query(default=50, ge=1, le=100)):
    """List user-saved and synthetic Travel DNA profiles with provenance and explicit interest weights."""
    ensure_demo_catalogue_synced()
    return {'profiles': intel.list_traveler_profiles(limit=limit)}


@router.get('/traveler-profiles/{profile_id}')
def traveler_profile_detail(profile_id: str):
    """Inspect a single Travel DNA profile with soft preference provenance and hard constraints."""
    ensure_demo_catalogue_synced()
    return intel.get_traveler_profile(profile_id)


@router.post('/traveler-profiles', status_code=201)
def create_traveler_profile_route(request: SaveTravelerProfileRequest):
    """Persist a custom user-owned Travel DNA profile (Feature #12)."""
    ensure_demo_catalogue_synced()
    try:
        return intel.create_traveler_profile(request.model_dump())
    except ValueError as error:
        return _invalid(str(error))


@router.patch('/traveler-profiles/{profile_id}')
def update_traveler_profile_route(profile_id: str, request: UpdateTravelerProfileRequest):
    """Update explicit overrides, soft preferences, or hard constraints on a Travel DNA profile (Feature #12)."""
    ensure_demo_catalogue_synced()
    patch = request.model_dump(exclude_unset=True)
    try:
        return intel.update_traveler_profile(profile_id, patch)
    except ValueError as error:
        return _invalid(str(error))


@router.post('/traveler-profiles/{profile_id}/reset')
def reset_traveler_profile_route(profile_id: str, request: ResetTravelerProfileRequest | None = None):
    """Reset inferred/preset/explicit Travel DNA overrides back to transparent neutral defaults (AC-12.03)."""
    ensure_demo_catalogue_synced()
    body = request or ResetTravelerProfileRequest()
    return intel.reset_traveler_profile(
        profile_id,
        fields=body.fields,
        clear_hard_constraints=body.clear_hard_constraints,
        clear_interest_weights=body.clear_interest_weights,
    )


# ------------------------------------------------------------------ Feature #25: Consent-Based Preference Learning

@router.post('/traveler-profiles/{profile_id}/consent')
def update_traveler_consent_route(profile_id: str, request: TravelerConsentRequest):
    """Toggle opt-in preference learning consent & retention policy (AC-25.01)."""
    ensure_demo_catalogue_synced()
    return intel.update_learning_consent(
        profile_id,
        learning_consent=request.learning_consent,
        retention_policy=request.retention_policy,
        purge_learned_on_opt_out=request.purge_learned_on_opt_out,
    )


@router.post('/traveler-profiles/{profile_id}/feedback')
def submit_preference_feedback_route(profile_id: str, request: PreferenceFeedbackRequest):
    """Record explicit preference signal ONLY when learning_consent is active (FR-25.01, AC-25.01)."""
    ensure_demo_catalogue_synced()
    return intel.record_preference_feedback(
        profile_id,
        signal_type=request.signal_type,
        target_entity_type=request.target_entity_type,
        target_entity_id=request.target_entity_id,
        payload=request.payload,
    )


@router.get('/traveler-profiles/{profile_id}/suggestions')
def traveler_learning_suggestions_route(profile_id: str):
    """Compute transparent bounded soft suggestions honoring consent & explicit override priority (FR-25.02, AC-25.02)."""
    ensure_demo_catalogue_synced()
    return intel.get_preference_learning_suggestions(profile_id)


# ------------------------------------------------------------------ Feature #16 & #17: Inventory Operator Console & Match Review

@router.get('/operator/overview')
def operator_overview(
    _auth: dict = Depends(require_operator_read),
):
    """Persisted overview counts, data-quality indicators, quarantine list, and auth mode for the Operator Console."""
    ensure_demo_catalogue_synced()
    return operator.get_operator_overview()


@router.get('/match-review')
def match_review_queue(
    destination: str | None = Query(default=None),
    supplier: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    status: str | None = Query(default='pending'),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
    max_confidence: float | None = Query(default=None, ge=0, le=1),
    contradiction_type: str | None = Query(default=None),
    data_quality_issue: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth: dict = Depends(require_operator_read),
):
    """Filterable, paginated operator review queue of uncertain or conflicting matches."""
    ensure_demo_catalogue_synced()
    return operator.list_review_queue(
        destination=destination,
        supplier=supplier,
        entity_type=entity_type,
        status=status,
        min_confidence=min_confidence,
        max_confidence=max_confidence,
        contradiction_type=contradiction_type,
        data_quality_issue=data_quality_issue,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get('/match-review/{review_id}')
def match_review_detail(
    review_id: str,
    _auth: dict = Depends(require_operator_read),
):
    """Side-by-side Record A vs Record B inspection with live operator-facing matching evidence and history."""
    ensure_demo_catalogue_synced()
    return operator.get_review_detail(review_id)


@router.post('/match-review/{review_id}/resolve')
def resolve_match_review_item(
    review_id: str,
    request: ReviewResolutionRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized transactional resolution of a match review item (confirm, keep separate, merge, split, relink, defer)."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return operator.resolve_review(
        review_id,
        action=request.action,
        reason=request.reason or request.notes,
        expected_revision=request.expected_revision,
        actor=auth['actor'],
        target_canonical_id=request.target_canonical_id,
    )


@router.get('/operator/entities')
def operator_canonical_entities(
    entity_type: str = Query(default='hotel'),
    destination: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth: dict = Depends(require_operator_read),
):
    """List canonical hotel/experience entities with member offers for Merge, Split, and Relink actions."""
    ensure_demo_catalogue_synced()
    return operator.list_canonical_entities(
        entity_type=entity_type, destination=destination, q=q, limit=limit, offset=offset,
    )


@router.post('/operator/merge')
def operator_merge_entities(
    request: OperatorMergeRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized transactional merge of compatible canonical entities."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return operator.merge_entities(
        entity_type=request.entity_type,
        source_canonical_id=request.source_canonical_id,
        target_canonical_id=request.target_canonical_id,
        reason=request.reason,
        expected_revision=request.expected_revision,
        actor=auth['actor'],
    )


@router.post('/operator/split')
def operator_split_entity(
    request: OperatorSplitRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized transactional split of selected supplier offers into a new canonical entity."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return operator.split_entity(
        entity_type=request.entity_type,
        canonical_id=request.canonical_id,
        offer_ids=request.offer_ids,
        reason=request.reason,
        expected_revision=request.expected_revision,
        actor=auth['actor'],
        new_name=request.new_name,
    )


@router.post('/operator/relink')
def operator_relink_record(
    request: OperatorRelinkRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized transactional relink of a supplier offer to another canonical entity."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return operator.relink_supplier_record(
        entity_type=request.entity_type,
        offer_id=request.offer_id,
        target_canonical_id=request.target_canonical_id,
        target_room_group_id=request.target_room_group_id,
        reason=request.reason,
        expected_revision=request.expected_revision,
        actor=auth['actor'],
    )


@router.get('/operator/history')
def operator_decision_history(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth: dict = Depends(require_operator_read),
):
    """Retrieve immutable operator decision & mapping audit history with live reversibility status."""
    ensure_demo_catalogue_synced()
    return operator.list_decision_history(limit=limit, offset=offset)


@router.post('/operator/history/{audit_id}/reverse')
def operator_reverse_decision(
    audit_id: int,
    request: OperatorReverseRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized safe reversal of an earlier operator mapping decision."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    return operator.reverse_decision(
        audit_id,
        reason=request.reason,
        expected_revision=request.expected_revision,
        actor=auth['actor'],
    )


@router.get('/knowledge-graph')
def knowledge_graph(
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    relationship_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    """Query derived Travel Knowledge Graph edges using UNION ALL indexed lookups (Feature #29, Playbook §16)."""
    ensure_demo_catalogue_synced()
    return kg_service.query_edges(
        entity_type=entity_type,
        entity_id=entity_id,
        relationship_type=relationship_type,
        limit=limit,
    )


@router.get('/knowledge-graph/neighborhood')
def knowledge_graph_neighborhood(
    entity_type: str = Query(..., min_length=2, max_length=40),
    entity_id: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(default=45, ge=5, le=60),
):
    """Return a focused, bounded canonical entity neighborhood subgraph with provenance (FR-29.04)."""
    ensure_demo_catalogue_synced()
    return kg_service.get_entity_neighborhood(entity_type=entity_type, entity_id=entity_id, limit=limit)


@router.get('/knowledge-graph/paths')
def knowledge_graph_paths(
    destination: str = Query(default='Bali'),
    interests: str | None = Query(default=None, description='Comma-separated preferred interest tags'),
    refundable_only: bool = Query(default=True),
    max_minutes: int = Query(default=35, ge=5, le=180),
    min_attractions: int = Query(default=2, ge=1, le=10),
    limit: int = Query(default=12, ge=1, le=30),
):
    """Cross-category Knowledge Graph path query: refundable hotels near preferred attractions (FR-29.02, AC-29.01..03)."""
    ensure_demo_catalogue_synced()
    interest_list = [t.strip() for t in (interests or '').split(',') if t.strip()]
    return kg_service.query_hotels_near_preferred_attractions(
        destination=destination,
        interests=interest_list,
        refundable_only=refundable_only,
        max_minutes=max_minutes,
        min_attractions=min_attractions,
        limit=limit,
    )


# ------------------------------------------------------------------ Feature #18 & #24: Supplier Intelligence Lab & ML Ranking

@router.get('/lab/overview')
def lab_overview(_auth: dict = Depends(require_operator_read)):
    """Fast read-only overview of Supplier Intelligence Lab datasets, latest persisted runs, Trust Radar & denominators."""
    ensure_demo_catalogue_synced()
    return eval_lab.get_lab_overview()


@router.get('/lab/runs')
def lab_runs(
    suite: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    _auth: dict = Depends(require_operator_read),
):
    """List persisted evaluation runs (including failed runs) with experiment results (AC-18.02)."""
    ensure_demo_catalogue_synced()
    return eval_lab.list_eval_runs(limit=limit, suite=suite)


@router.post('/lab/runs', status_code=201)
def lab_run_suite(
    request: RunEvalSuiteRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized operator action to execute and persist a Supplier Intelligence Lab benchmark suite."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    return eval_lab.run_evaluation_suite(suite=request.suite, actor=auth['actor'], reps=request.reps)


@router.get('/lab/ml-ranking')
def lab_ml_ranking_state(_auth: dict = Depends(require_operator_read)):
    """Inspect active ML ranking rollout mode, validated model version, feature schema & effects (FR-24.04)."""
    ensure_demo_catalogue_synced()
    return get_ml_ranking_state(force_reload=True)


@router.post('/lab/ml-ranking/mode')
def lab_set_ml_ranking_mode(
    request: MlRankingModeRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized operator toggle for versioned ML ranking rollout flag (deterministic | ml_shadow | ml_rerank)."""
    operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    return set_ml_ranking_state(mode=request.ranking_mode, persist=True)


# ------------------------------------------------------------------ FX: INR exchange rates (prism_exchange_rates)

@router.get('/fx/rates')
def list_fx_rates(_auth: dict = Depends(require_operator_read)):
    """Active INR rate per currency with provenance (db row vs fixture fallback) and staleness."""
    ensure_demo_catalogue_synced()
    return {'rates': fx.list_active_rates()}


@router.post('/fx/rates')
def upsert_fx_rates(
    request: FxRatesUpsertRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Record operator-entered INR rates (all-or-nothing). Applies to offers ingested afterwards."""
    operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    try:
        micros = {code: fx.rate_to_micros(value) for code, value in request.rates.items()}
        written = fx.upsert_exchange_rates(
            micros,
            effective_at=request.effective_at or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            source=request.source,
        )
    except ValueError as err:
        return _invalid(str(err))
    return {'written': written, 'rates': fx.list_active_rates()}


@router.post('/fx/refresh')
def refresh_fx_rates(
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Pull rates from the configured `PRISM_FX_FEED_URL` provider and record them."""
    operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    try:
        return fx.refresh_rates_from_feed()
    except ValueError as err:
        return _invalid(str(err))
    except Exception as err:  # network / provider failure: report, never fall back silently
        log.warning('FX feed refresh failed: %s', type(err).__name__)
        return JSONResponse({'detail': f'FX feed unavailable ({type(err).__name__}).'}, status_code=502)


# ------------------------------------------------------------------ Feature #26: Live Multi-Supplier Connectivity Framework

@router.get('/connectors')
def list_supplier_connectors(
    _auth: dict = Depends(require_operator_read),
):
    """List registered supplier connectors, capabilities, circuit-breaker & rate-limit state without secrets (AC-26.02)."""
    ensure_demo_catalogue_synced()
    return connectivity.list_connectors()


@router.post('/connectors/{connector_id}/sync')
def sync_supplier_connector(
    connector_id: str,
    request: ConnectorSyncRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized paginated sandbox sync or fault-injection contract check (FR-26.01..04, AC-26.01..03)."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    try:
        return connectivity.sync_connector(
            connector_id,
            simulate_fault=request.simulate_fault,
            mode=request.mode,
            endpoint=request.endpoint,
            search_params=request.search_params,
            allow_finale_reserve=request.allow_finale_reserve,
            actor=auth['actor'],
            force_reingest=request.force_reingest,
        )
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)
    except ValueError as err:
        return _invalid(str(err))


@router.get('/connectors/{connector_id}/quota')
def get_supplier_connector_quota(
    connector_id: str,
    _auth: dict = Depends(require_operator_read),
):
    """Inspect atomic daily call-quota usage, finale reserve protection, and replay-cache savings (#26)."""
    ensure_demo_catalogue_synced()
    try:
        return connectivity.get_connector_quota_status(connector_id)
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)


@router.get('/connectors/{connector_id}/replay-cache')
def list_supplier_connector_replay_cache(
    connector_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    _auth: dict = Depends(require_operator_read),
):
    """List recorded/replayed SQLite cache entries for a connector (zero secrets exposed, #26)."""
    ensure_demo_catalogue_synced()
    try:
        return connectivity.list_replay_cache(connector_id, limit=limit)
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)


@router.delete('/connectors/{connector_id}/replay-cache')
def delete_supplier_connector_replay_cache(
    connector_id: str,
    http_request: Request,
    include_fixtures: bool = Query(default=False),
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized purge of a connector's SQLite replay cache (preserves fixture seeds by default, #26)."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    try:
        return connectivity.clear_replay_cache(
            connector_id,
            include_fixtures=include_fixtures,
            actor=auth['actor'],
        )
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)


# ------------------------------------------------------------------ Feature #01: Dead-Letter Quarantine Triage & Replay

@router.get('/quarantine')
def list_quarantine(
    status: str | None = Query(default='open', description="Filter by open, replayed, dismissed, or all"),
    run_id: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    supplier: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth: dict = Depends(require_operator_read),
):
    """Inspect quarantined malformed supplier records with structured validation errors and triage status (#01)."""
    ensure_demo_catalogue_synced()
    return repo.list_quarantine_records(
        resolution_status=status,
        run_id=run_id,
        kind=kind,
        supplier=supplier,
        reason_code=reason_code,
        limit=limit,
        offset=offset,
    )


@router.post('/quarantine/{quarantine_id}/replay')
def replay_quarantine(
    quarantine_id: int,
    request: QuarantineReplayRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized replay of a quarantined record through the strict ingestion pipeline with optional field patch (#01)."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    try:
        return replay_quarantine_record(
            quarantine_id,
            patched_record=request.patched_record,
            adapter_name=request.adapter_name,
            actor=auth['actor'],
        )
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)


@router.post('/quarantine/{quarantine_id}/dismiss')
def dismiss_quarantine(
    quarantine_id: int,
    request: QuarantineDismissRequest,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized dismissal of an unrecoverable dead-letter quarantine record with audit trail (#01)."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    ensure_demo_catalogue_synced()
    try:
        return dismiss_quarantine_record(
            quarantine_id,
            reason=request.reason,
            actor=auth['actor'],
        )
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)


@router.post('/connectors/{connector_id}/reset-circuit')
def reset_supplier_connector_circuit(
    connector_id: str,
    http_request: Request,
    x_prism_operator_role: str | None = Header(default=None),
    x_prism_operator_token: str | None = Header(default=None),
    x_prism_operator_actor: str | None = Header(default=None),
):
    """Authorized reset of a supplier connector circuit breaker and token bucket."""
    auth = operator.authorize_operator(
        role_header=x_prism_operator_role,
        token_header=x_prism_operator_token,
        actor_header=x_prism_operator_actor,
        client_host=_client_host(http_request),
    )
    try:
        return connectivity.reset_connector_controls(connector_id, actor=auth['actor'])
    except LookupError as err:
        return JSONResponse({'detail': str(err)}, status_code=404)


# ------------------------------------------------------------------ Feature #10 & #30: Durable Itinerary Snapshots, Revalidation & Revert

@router.post('/itineraries', status_code=201)
def create_itinerary(request: SaveItineraryRequest):
    """Evaluate and persist a PRISM ground itinerary snapshot with pinned offer versions."""
    prefs = request.preferences.model_dump()
    snapshot = load_synced_snapshot(
        destination=prefs['destination'],
        start_date=prefs['start_date'],
        days=prefs['days'],
        adults=prefs['adults'],
    )
    selection = request.selection.model_dump()
    try:
        evaluated = evaluate(prefs, selection, snapshot)
    except ValueError as error:
        return _invalid(str(error))
    if not evaluated['feasible']:
        return _invalid(' '.join(evaluated['violations']) or 'Selected itinerary is not feasible.')
    return repo.save_itinerary(
        preferences=prefs,
        selection=evaluated['selection'],
        plan_snapshot=evaluated,
        name=request.name,
        is_demo=request.is_demo,
    )


@router.get('/itineraries')
def get_itineraries():
    """List durable persisted PRISM itineraries."""
    repo.ensure_schema()
    return {'itineraries': repo.list_itineraries()}


@router.get('/itineraries/{itinerary_id}')
def get_itinerary_by_id(itinerary_id: str):
    """Read a persisted PRISM itinerary snapshot with historical quoted prices & stale-offer diagnostics."""
    return repo.get_itinerary(itinerary_id)


@router.patch('/itineraries/{itinerary_id}')
def update_itinerary_by_id(itinerary_id: str, request: UpdateItineraryRequest):
    """Atomically commit a revised PRISM itinerary with optimistic revision check."""
    existing = repo.get_itinerary(itinerary_id)
    prefs = request.preferences.model_dump() if request.preferences is not None else existing['preferences']
    snapshot = load_synced_snapshot(
        destination=prefs['destination'],
        start_date=prefs['start_date'],
        days=prefs['days'],
        adults=prefs['adults'],
    )
    selection = request.selection.model_dump()
    try:
        evaluated = evaluate(prefs, selection, snapshot)
    except ValueError as error:
        return _invalid(str(error))
    if not evaluated['feasible']:
        return _invalid(' '.join(evaluated['violations']) or 'Revised itinerary is not feasible.')
    try:
        return repo.update_itinerary(
            itinerary_id,
            request.expected_revision,
            preferences=prefs,
            selection=evaluated['selection'],
            plan_snapshot=evaluated,
            change_reason=request.change_reason,
        )
    except repo.ItineraryAlreadyBooked as err:
        return JSONResponse({'error': 'ITINERARY_ALREADY_BOOKED', 'detail': str(err), 'reference': err.reference}, status_code=409)


@router.post('/itineraries/{itinerary_id}/revalidate')
def revalidate_itinerary(itinerary_id: str):
    """Explicitly revalidate pinned quotes against live catalogue without altering saved snapshots."""
    return intel.revalidate_itinerary_quotes(itinerary_id)


@router.post('/itineraries/{itinerary_id}/revert')
def revert_itinerary_version(itinerary_id: str, request: RevertItineraryRequest):
    """Revert a saved PRISM itinerary to an earlier revision atomically."""
    try:
        return intel.revert_itinerary(itinerary_id, request.expected_revision, request.target_revision)
    except repo.ItineraryAlreadyBooked as err:
        return JSONResponse({'error': 'ITINERARY_ALREADY_BOOKED', 'detail': str(err), 'reference': err.reference}, status_code=409)


@router.post('/itineraries/{itinerary_id}/confirm', status_code=201)
def confirm_itinerary_booking(itinerary_id: str, request: ConfirmPrismItineraryRequest):
    """Confirm a saved PRISM hotel/activity stay with live quote revalidation and a 10-digit reservation reference."""
    try:
        return intel.confirm_prism_itinerary(
            itinerary_id,
            expected_revision=request.expected_revision,
            acknowledge_over_budget=request.acknowledge_over_budget,
            accept_price_change=request.accept_price_change,
            traveler_name=request.traveler_name,
        )
    except repo.ItineraryNotFound as err:
        return JSONResponse({'error': 'ITINERARY_NOT_FOUND', 'detail': str(err)}, status_code=404)
    except repo.ItineraryRevisionConflict as err:
        return JSONResponse(
            {'error': 'ITINERARY_REVISION_CONFLICT', 'detail': str(err), 'current_revision': err.current},
            status_code=409,
        )
    except intel.PrismBookingConflict as err:
        return JSONResponse({'error': err.code, 'detail': err.message, **err.details}, status_code=409)


@router.get('/reservations/{reference}')
def get_prism_booking(reference: str):
    """Look up a confirmed PRISM ground reservation by its 10-digit reference."""
    try:
        return intel.get_prism_reservation(reference)
    except ValueError as err:
        return _invalid(str(err))
    except intel.PrismReservationNotFound as err:
        return JSONResponse({'error': 'RESERVATION_NOT_FOUND', 'detail': str(err)}, status_code=404)
