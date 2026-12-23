/**
 * services/prismApi.js - HTTP client for PRISM discovery, ripple, ingestion & catalogue persistence.
 * Reuses the shared apiClient.js transport and error normalization used across Build My Holiday.
 */

import { request } from './apiClient.js';

/** JSON.stringify with object keys sorted recursively, so equal values always produce identical strings (stable ETags). */
export function stableStringify(value) {
  const sortKeys = (node) => {
    if (Array.isArray(node)) return node.map(sortKeys);
    if (node && typeof node === 'object') {
      return Object.fromEntries(Object.keys(node).sort().map((key) => [key, sortKeys(node[key])]));
    }
    return node;
  };
  return JSON.stringify(sortKeys(value));
}

/**
 * Compact discovery responses carry a summary `recommended` (`ref: 'plans'`: id, selection, metrics) plus
 * `recommended_plan_id`. Re-attach the full recommended plan from `plans`. No-op for full responses.
 */
export function rehydrateRecommended(data) {
  if (!data?.recommended_plan_id) return data;
  if (data.recommended && data.recommended.ref !== 'plans' && data.recommended.schedule) return data;
  return {
    ...data,
    recommended: data.plans?.find((plan) => plan.id === data.recommended_plan_id) ?? data.recommended ?? null,
  };
}

export function getPrismDemo({ signal, compact = true } = {}) {
  return request('/api/prism/demo', {
    query: compact ? { compact: 'true' } : undefined,
    signal,
  }).then(rehydrateRecommended);
}

export async function discoverPrismTrips(preferences, { signal, compact = true, refreshStays = false } = {}) {
  let check;
  const discovery = await request('/api/prism/discover', {
    method: 'POST',
    ...(refreshStays && {
      headers: { 'X-PRISM-Search': '1' },
      onHeaders(headers) {
        check = {
          source: headers?.get?.('X-PRISM-Stay-Source') || 'local',
          checkedAt: headers?.get?.('X-PRISM-Stay-Checked-At'),
        };
      },
    }),
    query: compact ? { compact: 'true' } : undefined,
    body: preferences,
    signal,
  });
  const data = rehydrateRecommended(discovery);
  return check ? { ...data, stayCheck: check } : data;
}

export function getPrismGroupOffers(groupId, { kind = 'hotel', preferences = {}, signal } = {}) {
  const hasTravelDna =
    preferences?.travel_dna && typeof preferences.travel_dna === 'object' &&
    !Array.isArray(preferences.travel_dna) && Object.keys(preferences.travel_dna).length > 0;
  const query = {
    kind,
    destination: preferences?.destination,
    start_date: preferences?.start_date,
    days: preferences?.days,
    adults: preferences?.adults,
    budget: preferences?.budget,
    pace: preferences?.pace,
    flexible_cancellation: preferences?.flexible_cancellation,
    min_quality: preferences?.min_quality,
    // apiClient omits empty strings. Keep an explicit empty list distinct from backend defaults.
    interests: Array.isArray(preferences?.interests) ? preferences.interests.join(',') || '[]' : undefined,
    required_amenities: preferences?.required_amenities?.join(','),
    travel_dna: hasTravelDna ? stableStringify(preferences.travel_dna) : undefined,
  };
  return request(`/api/prism/groups/${encodeURIComponent(groupId)}/offers`, { query, signal });
}

export function previewPrismRipple(body, { signal } = {}) {
  return request('/api/prism/ripple', { method: 'POST', body, signal });
}

export function getPrismCatalogueStatus({ signal } = {}) {
  return request('/api/prism/catalogue/status', { signal });
}

export function getPrismIngestionRuns({ limit, runId, signal, headers } = {}) {
  return request('/api/prism/catalogue/ingestion-runs', {
    query: { limit, run_id: runId },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function getPrismOfferVersions(offerId, { signal, headers } = {}) {
  return request(`/api/prism/offers/${encodeURIComponent(offerId)}/versions`, {
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

// Explicit local demonstration mode operator headers (production requires authenticated SSO/RBAC).
// Only sent in dev builds or when VITE_PRISM_DEMO_OPERATOR=true; production builds send none.
const DEMO_OPERATOR_HEADERS = import.meta.env.DEV || import.meta.env.VITE_PRISM_DEMO_OPERATOR === 'true'
  ? {
    'X-PRISM-Operator-Role': 'inventory_operator',
    'X-PRISM-Operator-Actor': 'demo-operator',
  }
  : {};

export function ingestPrismFeed(payload, { signal, headers } = {}) {
  return request('/api/prism/ingest', {
    method: 'POST',
    body: payload,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function resetPrismDemoCatalogue({ signal, headers } = {}) {
  return request('/api/prism/demo/reset', {
    method: 'POST',
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function getPrismTravelerProfiles({ limit = 20, signal } = {}) {
  return request('/api/prism/traveler-profiles', { query: { limit }, signal });
}

export function getPrismTravelerProfile(profileId, { signal } = {}) {
  return request(`/api/prism/traveler-profiles/${encodeURIComponent(profileId)}`, { signal });
}

export function savePrismTravelerProfile(body, { signal } = {}) {
  return request('/api/prism/traveler-profiles', { method: 'POST', body, signal });
}

export function updatePrismTravelerProfile(profileId, body, { signal } = {}) {
  return request(`/api/prism/traveler-profiles/${encodeURIComponent(profileId)}`, {
    method: 'PATCH',
    body,
    signal,
  });
}

export function resetPrismTravelerProfile(profileId, body = {}, { signal } = {}) {
  return request(`/api/prism/traveler-profiles/${encodeURIComponent(profileId)}/reset`, {
    method: 'POST',
    body,
    signal,
  });
}

export function simulatePrismWhatIf(body, { signal } = {}) {
  return request('/api/prism/what-if', { method: 'POST', body, signal });
}

export function applyPrismWhatIf(body, { signal } = {}) {
  return request('/api/prism/what-if/apply', { method: 'POST', body, signal });
}

// ------------------------------------------------------------------ Feature #07: Lazy Content Enrichment & Verified Amenity Search
export function getPrismHotelContent(canonicalId, { signal } = {}) {
  return request(`/api/prism/content/hotels/${encodeURIComponent(canonicalId)}`, { signal });
}

export function getPrismExperienceContent(experienceGroupId, { signal } = {}) {
  return request(`/api/prism/content/experiences/${encodeURIComponent(experienceGroupId)}`, { signal });
}

export function searchPrismCatalogueHotels(filters = {}, { signal } = {}) {
  return request('/api/prism/catalogue/hotels', { query: filters, signal });
}

export function getSightseeing(filters, { signal } = {}) {
  return request('/api/prism/sightseeing', { query: filters, signal });
}

export function getSightseeingCalendar(filters, { signal } = {}) {
  return request('/api/prism/sightseeing/calendar', { query: filters, signal });
}

export function getExperienceFacets(destination, { signal, catalogueOnly } = {}) {
  return request('/api/prism/catalogue/experiences/facets', { query: { destination, catalogue_only: catalogueOnly || undefined }, signal });
}

export function searchPrismCatalogueExperiences(filters = {}, { signal } = {}) {
  return request('/api/prism/catalogue/experiences', { query: filters, signal });
}

export function resolveOperatorContent(body, { signal, headers } = {}) {
  return request('/api/prism/operator/content/resolve', {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function savePrismItinerary(body, { signal } = {}) {
  return request('/api/prism/itineraries', { method: 'POST', body, signal });
}

export function listPrismItineraries({ signal } = {}) {
  return request('/api/prism/itineraries', { signal });
}

export function getPrismItinerary(itineraryId, { signal } = {}) {
  return request(`/api/prism/itineraries/${encodeURIComponent(itineraryId)}`, { signal });
}

export function updatePrismItinerary(itineraryId, body, { signal } = {}) {
  return request(`/api/prism/itineraries/${encodeURIComponent(itineraryId)}`, {
    method: 'PATCH',
    body,
    signal,
  });
}

export function getPrismDestinations({ signal } = {}) {
  return request('/api/prism/destinations', { signal });
}

export function getPrismSupplierTrust({ destination, signal, headers } = {}) {
  return request('/api/prism/suppliers/trust', {
    query: { destination },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function getPrismSupplierTrustEvents(supplierId, { destination, event_type, limit = 40, signal, headers } = {}) {
  return request(`/api/prism/suppliers/trust/${encodeURIComponent(supplierId)}/events`, {
    query: { destination, event_type, limit },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function revalidatePrismItinerary(itineraryId, { signal } = {}) {
  return request(`/api/prism/itineraries/${encodeURIComponent(itineraryId)}/revalidate`, {
    method: 'POST',
    signal,
  });
}

export function revertPrismItinerary(itineraryId, body, { signal } = {}) {
  return request(`/api/prism/itineraries/${encodeURIComponent(itineraryId)}/revert`, {
    method: 'POST',
    body,
    signal,
  });
}

export function confirmPrismItinerary(itineraryId, body = {}, { signal } = {}) {
  return request(`/api/prism/itineraries/${encodeURIComponent(itineraryId)}/confirm`, {
    method: 'POST',
    body,
    signal,
  });
}

export function getPrismReservation(reference, { signal } = {}) {
  return request(`/api/prism/reservations/${encodeURIComponent(reference)}`, { signal });
}

// ------------------------------------------------------------------ Feature #16: Inventory Operator Console APIs
export function getOperatorOverview({ signal, headers } = {}) {
  return request('/api/prism/operator/overview', { headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function getMatchReviewQueue(filters = {}, { signal, headers } = {}) {
  return request('/api/prism/match-review', { query: filters, headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function getMatchReviewDetail(reviewId, { signal, headers } = {}) {
  return request(`/api/prism/match-review/${encodeURIComponent(reviewId)}`, { headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function resolveMatchReview(reviewId, body, { signal, headers } = {}) {
  return request(`/api/prism/match-review/${encodeURIComponent(reviewId)}/resolve`, {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function getOperatorEntities(filters = {}, { signal, headers } = {}) {
  return request('/api/prism/operator/entities', { query: filters, headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function mergeOperatorEntities(body, { signal, headers } = {}) {
  return request('/api/prism/operator/merge', {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function splitOperatorEntity(body, { signal, headers } = {}) {
  return request('/api/prism/operator/split', {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function relinkOperatorRecord(body, { signal, headers } = {}) {
  return request('/api/prism/operator/relink', {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function getOperatorHistory({ limit = 30, offset = 0, signal, headers } = {}) {
  return request('/api/prism/operator/history', { query: { limit, offset }, headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function reverseOperatorDecision(auditId, body, { signal, headers } = {}) {
  return request(`/api/prism/operator/history/${encodeURIComponent(auditId)}/reverse`, {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

// ------------------------------------------------------------------ Feature #18: Supplier Intelligence Lab

export function getLabOverview({ signal, headers } = {}) {
  return request('/api/prism/lab/overview', { headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function getLabRuns({ suite, limit = 25, signal, headers } = {}) {
  return request('/api/prism/lab/runs', {
    query: { suite, limit },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function runLabEvaluationSuite(body = { suite: 'full', reps: 2 }, { signal, headers } = {}) {
  return request('/api/prism/lab/runs', {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

// ------------------------------------------------------------------ Feature #24: ML Ranking Rollout

export function getMlRankingState({ signal, headers } = {}) {
  return request('/api/prism/lab/ml-ranking', { headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function setMlRankingMode(rankingMode, { signal, headers } = {}) {
  return request('/api/prism/lab/ml-ranking/mode', {
    method: 'POST',
    body: { ranking_mode: rankingMode },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

// ------------------------------------------------------------------ Feature #25: Consent-Based Preference Learning

export function updateTravelerConsent(profileId, body, { signal } = {}) {
  return request(`/api/prism/traveler-profiles/${encodeURIComponent(profileId)}/consent`, {
    method: 'POST',
    body,
    signal,
  });
}

export function recordPreferenceFeedback(profileId, body, { signal } = {}) {
  return request(`/api/prism/traveler-profiles/${encodeURIComponent(profileId)}/feedback`, {
    method: 'POST',
    body,
    signal,
  });
}

export function getPreferenceSuggestions(profileId, { signal } = {}) {
  return request(`/api/prism/traveler-profiles/${encodeURIComponent(profileId)}/suggestions`, { signal });
}

// ------------------------------------------------------------------ Feature #26: Multi-Supplier Connectivity

export function listSupplierConnectors({ signal, headers } = {}) {
  return request('/api/prism/connectors', { headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function syncSupplierConnector(connectorId, body = {}, { signal, headers } = {}) {
  return request(`/api/prism/connectors/${encodeURIComponent(connectorId)}/sync`, {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function resetSupplierConnectorCircuit(connectorId, { signal, headers } = {}) {
  return request(`/api/prism/connectors/${encodeURIComponent(connectorId)}/reset-circuit`, {
    method: 'POST',
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function getConnectorQuota(connectorId, { signal, headers } = {}) {
  return request(`/api/prism/connectors/${encodeURIComponent(connectorId)}/quota`, { headers: { ...DEMO_OPERATOR_HEADERS, ...headers }, signal });
}

export function getConnectorReplayCache(connectorId, { limit = 50, signal, headers } = {}) {
  return request(`/api/prism/connectors/${encodeURIComponent(connectorId)}/replay-cache`, {
    query: { limit },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function clearConnectorReplayCache(connectorId, { includeFixtures = false, signal, headers } = {}) {
  return request(`/api/prism/connectors/${encodeURIComponent(connectorId)}/replay-cache`, {
    method: 'DELETE',
    query: { include_fixtures: includeFixtures ? 'true' : 'false' },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

// ------------------------------------------------------------------ Feature #01: Dead-Letter Quarantine Triage

export function listPrismQuarantine({ status = 'open', runId, kind, limit = 50, offset = 0, signal, headers } = {}) {
  return request('/api/prism/quarantine', {
    query: { status, run_id: runId, kind, limit, offset },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function replayPrismQuarantine(quarantineId, body = {}, { signal, headers } = {}) {
  return request(`/api/prism/quarantine/${encodeURIComponent(quarantineId)}/replay`, {
    method: 'POST',
    body,
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

export function dismissPrismQuarantine(quarantineId, reason, { signal, headers } = {}) {
  return request(`/api/prism/quarantine/${encodeURIComponent(quarantineId)}/dismiss`, {
    method: 'POST',
    body: { reason },
    headers: { ...DEMO_OPERATOR_HEADERS, ...headers },
    signal,
  });
}

// ------------------------------------------------------------------ Feature #29: Travel Knowledge Graph

export function getKnowledgeGraphNeighborhood({ entity_type, entity_id, limit = 45 }, { signal } = {}) {
  return request('/api/prism/knowledge-graph/neighborhood', {
    query: { entity_type, entity_id, limit },
    signal,
  });
}

export function queryKnowledgeGraphPaths({ destination, interests, refundable_only = true, max_minutes = 35, min_attractions = 2, limit = 12 } = {}, { signal } = {}) {
  return request('/api/prism/knowledge-graph/paths', {
    query: {
      destination,
      interests: Array.isArray(interests) ? interests.join(',') : interests,
      refundable_only,
      max_minutes,
      min_attractions,
      limit,
    },
    signal,
  });
}

export function getSightseeingListing(id, { signal } = {}) {
  return request(`/api/prism/sightseeing/listings/${encodeURIComponent(id)}`, { signal });
}

export function bookSightseeing(body) {
  return request('/api/prism/sightseeing/bookings', { method: 'POST', body });
}

export function getSightseeingBooking(reference) {
  return request(`/api/prism/sightseeing/bookings/${encodeURIComponent(reference)}`);
}
