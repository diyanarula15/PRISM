import { request } from './apiClient.js';

function clientTimezone() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
}

/** Read a holiday description into reviewable or live-fill request fields. Never creates a plan. */
export function parseQuickRequest(text, { signal, currentForm, mode } = {}) {
  const body = {
    text,
    timezone: clientTimezone(),
    ...(currentForm ? { current_form: currentForm } : {}),
    ...(mode ? { mode } : {}),
  };
  return request('/api/parse-trip-request', { method: 'POST', body, signal });
}

/** Parse a spoken or typed sightseeing request into listing filter changes. Never searches. */
export function parseSightseeingRequest(text, { signal, ...context } = {}) {
  return request('/api/prism/sightseeing/parse-request', { method: 'POST', body: { text, timezone: clientTimezone(), ...context }, signal });
}

/** Parse a spoken or typed PRISM preference description into live PRISM form updates. Never triggers discovery. */
export function parsePrismRequest(text, { signal, currentForm, availableDestinations, supportedDateRange } = {}) {
  const cleanDateRange = supportedDateRange && typeof supportedDateRange === 'object'
    ? {
        ...(typeof supportedDateRange.min_date === 'string' ? { min_date: supportedDateRange.min_date } : {}),
        ...(typeof supportedDateRange.max_date === 'string' ? { max_date: supportedDateRange.max_date } : {}),
      }
    : null;
  const body = {
    text,
    timezone: clientTimezone(),
    ...(currentForm ? { current_form: currentForm } : {}),
    ...(availableDestinations?.length ? { available_destinations: availableDestinations } : {}),
    ...(cleanDateRange && Object.keys(cleanDateRange).length ? { supported_date_range: cleanDateRange } : {}),
  };
  return request('/api/prism/parse-request', { method: 'POST', body, signal });
}
