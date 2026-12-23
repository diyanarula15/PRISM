// API times are local to their destination. Format dates in UTC to avoid shifting days by timezone.

const INR = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
const DAY = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short' });
const DATE = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' });
const LOCAL_DATETIME = new Intl.DateTimeFormat(undefined, {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

/** 233632 → "₹2,33,632" */
export const formatINR = (amount) => (Number.isFinite(amount) ? INR.format(amount) : '-');

function utcDay(iso) {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

/** Rupees with an explicit sign, for a price difference the backend already computed. */
export const formatSignedINR = (amount) =>
  Number.isFinite(amount) ? `${amount > 0 ? '+' : amount < 0 ? '-' : ''}${INR.format(Math.abs(amount))}` : '-';

/** "2027-04-10…" → "Sat 10 Apr" */
export const formatDay = (iso) => (iso ? DAY.format(utcDay(iso)) : '');

/** "2027-04-10…" → "10 Apr 2027" */
export const formatDate = (iso) => (iso ? DATE.format(utcDay(iso)) : '');

/** "2027-04-10T10:30" → "10:30" (local time at that place) */
export const formatTime = (iso) => (iso && iso.length >= 16 ? iso.slice(11, 16) : '');

/** Format an ISO UTC timestamp (e.g. confirmed_at) into the traveler's local date & time. */
export function formatLocalDateTime(iso) {
  if (!iso) return '';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return String(iso);
  return LOCAL_DATETIME.format(dt);
}

/** Map legacy country names (or direct PRISM cities) to a PRISM destination query URL for hotel-only handoff. */
const LEGACY_TO_PRISM_DESTINATION = {
  thailand: 'Bangkok',
  bangkok: 'Bangkok',
  japan: 'Kyoto',
  kyoto: 'Kyoto',
  tokyo: 'Kyoto',
  osaka: 'Kyoto',
  singapore: 'Singapore',
  indonesia: 'Bali',
  bali: 'Bali',
  uae: 'Dubai',
  'united arab emirates': 'Dubai',
  dubai: 'Dubai',
  india: 'Jaipur',
  jaipur: 'Jaipur',
};

export function prismDestination(location) {
  return LEGACY_TO_PRISM_DESTINATION[String(location || '').trim().toLowerCase()];
}

export function buildPrismHandoffUrl(fields = {}) {
  const params = new URLSearchParams({ demo: 'prism' });
  const rawDest = String(fields.destination || fields.country || '').trim();
  const mapped = prismDestination(rawDest);
  if (mapped) params.set('destination', mapped);
  else if (rawDest) params.set('destination', rawDest);
  if (fields.start_date && /^\d{4}-\d{2}-\d{2}$/.test(String(fields.start_date))) {
    params.set('start_date', String(fields.start_date));
  }
  const nights = Number(fields.nights);
  const days = Number(fields.days) || (Number.isFinite(nights) && nights > 0 ? Math.min(7, Math.max(3, nights + 1)) : 0);
  if (days >= 3 && days <= 7) params.set('days', String(days));
  const adults = Number(fields.adults);
  if (Number.isFinite(adults) && adults >= 1) params.set('adults', String(Math.min(4, Math.max(1, Math.round(adults)))));
  const budget = Number(String(fields.budget ?? '').replace(/[^\d]/g, ''));
  if (Number.isFinite(budget) && budget >= 1000) params.set('budget', String(budget));
  const amenities = Array.isArray(fields.amenities) ? fields.amenities : [fields.amenity];
  for (const code of new Set(amenities)) {
    if (code) params.append('amenity', String(code));
  }
  return `/?${params.toString()}`;
}

/** 135 → "2h 15m" */
export function formatDuration(minutes) {
  if (!Number.isFinite(minutes)) return '';
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (!h) return `${m}m`;
  return m ? `${h}h ${m}m` : `${h}h`;
}

/** (2, 'night') → "2 nights" */
export const plural = (n, one, many = `${one}s`) =>
  `${Number.isInteger(n) ? n.toLocaleString('en-US') : n} ${n === 1 ? one : many}`;

/** "AIRPORT_TAXI" → "Airport taxi" */
export const humanize = (code) =>
  code ? code.toLowerCase().replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase()) : '';

/** {adults: 2, child_ages: [6]} → "2 adults · 1 child (6)" */
export function formatTravelers({ adults, child_ages: ages = [] }) {
  const parts = [plural(adults, 'adult')];
  if (ages.length) parts.push(`${plural(ages.length, 'child', 'children')} (${ages.join(', ')})`);
  return parts.join(' · ');
}

/** Smooth-scroll to the end of the opening sequence, where the request form lives. */
export function scrollToPlanner() {
  const track = document.querySelector('[data-scroll-track]');
  if (!track) return;
  const top = track.getBoundingClientRect().bottom + window.scrollY - window.innerHeight;
  window.scrollTo({ top: Math.max(top, 0), behavior: 'smooth' });
}

/** Budget tiers by ₹ per traveller per night (flights included) → what that typically buys. */
const BUDGET_TIERS = [
  [8000, '3★ stays · Value fares'],
  [15000, '3–4★ stays · One-stop flights'],
  [28000, '4★ stays · Direct flights'],
  [50000, '4–5★ stays · Direct flights'],
  [Infinity, '5★ stays · Premium cabins'],
];

/**
 * A rough, client-side read of what the entered budget tends to buy - a hint only; the backend
 * decides the real package. Uses the party size and nights when filled in (else 2 adults, 5 nights).
 * @param {{ budget: string, nights: string, adults: string, child_ages: string }} form
 * @returns {string}
 */
export function budgetHint(form) {
  const budget = Number(String(form.budget ?? '').replace(/[^\d]/g, ''));
  if (!budget) return 'Sets your stay & flight tier';
  const children = String(form.child_ages ?? '').split(',').filter((age) => age.trim()).length;
  const travellers = (Number(form.adults) > 0 ? Number(form.adults) : 2) + children;
  const nights = Number(form.nights) > 0 ? Number(form.nights) : 5;
  const perNight = budget / travellers / nights;
  return `≈ ${BUDGET_TIERS.find(([limit]) => perNight < limit)[1]}`;
}
