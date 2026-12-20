/**
 * services/packageOptionsApi.js - multi-itinerary search (Phase 8B).
 *
 * POST /api/package-options accepts the trip fields and optional per-search preferences.
 * OPTIONS includes destination choices and applied filters under personalization. Invalid or
 * unmatched preferences return 422 without replacing the previous search or saving a package.
 * Successful searches return { status: 'OPTIONS', search_id, options: [...] } and save nothing.
 * Ordinary searches retain the non-OPTIONS outcomes of POST /api/packages.
 * Choosing an option saves only that one as a normal PLANNED package.
 */

import { request } from './apiClient.js';

export function searchPackageOptions(trip, options) {
  return request('/api/package-options', { method: 'POST', body: trip, ...options });
}

/** @returns {Promise<object>} the same envelope as POST /api/packages (201) for the saved package */
export function selectPackageOption(searchId, optionId, { acceptOverBudget = false, ...options } = {}) {
  // accept_over_budget: the traveler accepted the price of an option above the budget (else 409)
  return request(`/api/package-options/${encodeURIComponent(searchId)}/select`, {
    method: 'POST',
    body: acceptOverBudget ? { option_id: optionId, accept_over_budget: true } : { option_id: optionId },
    ...options,
  });
}
