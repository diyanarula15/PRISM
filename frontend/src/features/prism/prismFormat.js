import { formatDuration, formatINR, formatSignedINR } from '../format.js';

export const MISSING = 'Not provided';

export const groundOnly = 'Sample ground trip only. Flights and meals outside the listed inclusions are excluded.';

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
