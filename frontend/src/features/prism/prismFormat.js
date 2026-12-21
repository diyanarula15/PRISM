import { formatDate, formatDuration, formatINR, formatSignedINR } from '../format.js';

export const MISSING = 'Not provided';

export const groundOnly = 'Sample ground trip only. Flights and meals outside the listed inclusions are excluded.';

// A selected supplier offer is more specific than the attraction or its other variants.
export function visitNote(plan, request) {
  if (!request?.offerId) return '';
  const visit = plan.experiences?.find((offer) => offer.id === request.offerId);
  if (!visit) return 'This trip does not include your selected offer.';
  const date = visit.scheduled_date || plan.schedule?.find((day) =>
    day.events?.some((event) => event.offer_id === request.offerId))?.date;
  if (!plan.feasible || !date) return 'No confirmed time for your selected offer.';
  if (request.date && request.date !== date) {
    return `Your visit moved from ${formatDate(request.date)} to ${formatDate(date)}. Check the new date and price before continuing.`;
  }
  return `Your selected offer is scheduled for ${formatDate(date)}. Check the date and price before booking.`;
}

export const amount = (value) => Number.isFinite(value) ? formatINR(value) : MISSING;
export const duration = (value) => Number.isFinite(value) ? formatDuration(value) : MISSING;

const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });

export const fit = (value) => Number.isFinite(value) ? `${number.format(value)} / 100` : MISSING;

export function clock(minutes) {
  if (!Number.isFinite(minutes)) return MISSING;
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
}

const signed = (value, format) => Number.isFinite(value)
  ? `${value > 0 ? '+' : value < 0 ? '−' : ''}${format(Math.abs(value))}`
  : MISSING;

export const signedAmount = (value) => Number.isFinite(value) ? formatSignedINR(value) : MISSING;
export const signedDuration = (value) => signed(value, duration);
export const signedFit = (value) => signed(value, (n) => `${number.format(n)} pts`);

export const metricRows = [
  ['accommodation', 'Accommodation', amount, signedAmount],
  ['activities', 'Experiences', amount, signedAmount],
  ['transport', 'Ground transport', amount, signedAmount],
  ['total', 'Ground trip total', amount, signedAmount],
  ['travel_minutes', 'Estimated travel time', duration, (value) => signed(value, duration)],
  ['fit_score', 'Preference fit', fit, (value) => signed(value, (n) => `${number.format(n)} pts`)],
];
