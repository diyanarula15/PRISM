/**
 * Clara's rules for which page a request belongs to. Every Clara on the site uses these, so they agree:
 *
 * 1. The page the traveler is on wins. Clara answers with that page's own results, never another page's.
 * 2. When the words clearly ask for another page's job, she answers what she can here and offers one link there.
 *    She never moves the traveler by herself.
 * 3. The home page has no results of its own. There the words decide, and the open tab settles anything unclear.
 *
 * Pages: 'sightseeing' (tours), 'holiday' (the trip form), 'stays' (hotels) and 'itinerary' (one saved trip).
 */
import { journeyHref } from '../../state/journey.js';

const N = String.raw`(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten)`;
const DAY_TRIP = String.raw`(?<!\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten)[ -])\bday[ -]trips?\b`; // not "5 day trip"
const any = (...patterns) => new RegExp(patterns.join('|'), 'i');

// Phrases that only sound like another page's job: "hotel pickup", "near my hotel", "no flights", "day trip".
const NOISE = new RegExp([
  String.raw`\bhotel (?:pick[ -]?ups?|drop[ -]?offs?|transfers?)`,
  String.raw`\b(?:near|around|from|at|close to|next to) (?:my|our|the) (?:hotel|resort|stay|room)`,
  String.raw`\b(?:no|without|excluding|skip(?: the)?|don'?t need(?: any)?) (?:flights?|hotels?)`,
  DAY_TRIP, String.raw`\b(?:boat|road|bus|side)[ -]trips?\b`,
  String.raw`\b(?:our|my|the|this|on|during|for a|for our|for my) (?:holidays?|vacation|honeymoon|trip)\b`,
  String.raw`\b(?:holiday|vacation|honeymoon) (?=activit|tour|thing|idea|attraction|experience|sight)`,
].join('|'), 'gi');

const FLIGHT = /\b(?:flights?|fly|flying|airfares?|air ?tickets?)\b/i;
const TRIP = any(
  String.raw`\b(?:holiday|vacation|honeymoon|getaway|itinerary|(?:holiday|travel|tour) package|package tour)\b`,
  String.raw`\b(?:plan|book|build|arrange|organi[sz]e|need|want|take|go on)\b.{0,30}\btrip\b`,
  String.raw`\btrip\b.{0,40}\b(?:from|for \w+ (?:nights|days|people|adults))\b`,
  String.raw`\b${N}[ -]?(?:day|night|week)s? (?:trip|break|tour of|package)\b`,
);
const NIGHTS = any(String.raw`\b${N}[ -]?nights?\b(?! (?:safari|market|tour|cruise|show|walk))`, String.raw`\b${N} (?:weeks?|fortnight)\b`);
const STAY = /\b(?:hotels?|hostels?|resorts?|villas?|accommodation|somewhere to (?:stay|sleep)|place to (?:stay|sleep)|rooms?)\b/i;
const TOUR = any(
  String.raw`\b(?:tours?|tickets?|sightseeing|attractions?|activit(?:y|ies)|excursions?|experiences?|safaris?|cruises?|museums?|temples?|landmarks?)\b`,
  String.raw`\b(?:things|places|something|anything|stuff|what)\b.{0,12}\b(?:to|can|should|do|see|visit)\b`,
  String.raw`\b(?:theme|water|amusement) parks?\b`, DAY_TRIP, String.raw`\bgaller(?:y|ies)\b`,
);
// Questions about, or changes to, the trip already planned.
const MINE = any(
  String.raw`\b(?:my|our|the) (?:total|flights?|hotel|itinerary|schedule)\b`,
  String.raw`\b(?:budget|money) (?:is |do (?:i|we) have )?(?:left|remaining)\b`,
  String.raw`\b(?:change|swap|cancel|remove|upgrade)\b.{0,20}\b(?:flight|hotel|transfer)\b`,
  String.raw`\b(?:save|open|show|see) (?:my|our|this|the) (?:trip|holiday|itinerary)\b`,
);

/** Which page's job the words ask for: 'holiday', 'stays', 'sightseeing', or null when they do not say. */
export function requestKind(text) {
  const said = String(text || '').replace(NOISE, ' ');
  const stay = STAY.test(said);
  const tour = TOUR.test(String(text || '')) && !/\bpackage tour\b/i.test(said);
  if (FLIGHT.test(said) || TRIP.test(said)) return 'holiday';
  if (NIGHTS.test(said)) return stay ? 'stays' : 'holiday';
  if (stay !== tour) return stay ? 'stays' : 'sightseeing';
  return !stay && /\bfrom \w+ to \w+/i.test(said) ? 'holiday' : null;
}

const OFFER = {
  holiday: { label: 'Plan the whole holiday →', path: { view: 'trips' }, why: 'For flights, hotels and a day by day plan together, use Build my holiday.' },
  stays: { label: 'Look for hotels →', path: { demo: 'prism' }, why: 'Hotels are on their own page.' },
  sightseeing: { label: 'See matching tours →', path: { view: 'sightseeing' }, why: 'Tours and tickets have their own page, where you can compare suppliers.' },
};
/** The link that carries a request to the page for it. */
export function pageLink(kind, text) {
  const { label, why } = OFFER[kind];
  return { kind, label, why, href: pageHref(kind, { ask: text.slice(0, 2000) }) };
}
export const pageHref = (kind, params) => '/?' + new URLSearchParams({ ...OFFER[kind].path, ...params });

/**
 * One link to the page that does this job, or null when this page is the right one.
 * @param {string} text @param {'sightseeing'|'holiday'|'stays'} page
 * @param {{pkg?: object|null, filled?: number}} [context] the active holiday, and how many choices the request set here
 */
export function offerElsewhere(text, page, { pkg = null, filled = 0 } = {}) {
  const said = text.replace(NOISE, ' ');
  if (pkg && page === 'sightseeing' && MINE.test(said) && !TOUR.test(text)) {
    return { kind: 'itinerary', label: `Open my ${pkg.country || ''} holiday →`.replace('  ', ' '), href: journeyHref('legacy'), why: 'That is about the holiday you have planned. Ask me there and I can change it.' };
  }
  const kind = requestKind(text);
  if (!kind || kind === page) return null;
  // "5 days in Kyoto for 2, temples and food" set this page's own form, so it was meant for this page.
  if (filled > 1 && !FLIGHT.test(said)) return null;
  return pageLink(kind, text);
}

const ORDINAL = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth'];

/** "Something for day 3" means that day of the active holiday: its city and its date. */
export function withTripDays(text, pkg) {
  if (!pkg?.stops?.length || !pkg.start) return text;
  const lastDay = Math.round((Date.parse(pkg.end) - Date.parse(pkg.start)) / 864e5) + 1;
  const dated = text.replace(new RegExp(String.raw`\b(?:(?:for|on) )?(?:the )?(?:day (\d{1,2})|(${ORDINAL.join('|')}|last) day)\b(?: of (?:my|our|the) (?:trip|holiday))?`, 'i'), (all, digits, word) => {
    const day = digits ? Number(digits) : word.toLowerCase() === 'last' ? lastDay : ORDINAL.indexOf(word.toLowerCase()) + 1;
    if (day < 1 || day > lastDay) return all;
    const date = new Date(Date.parse(pkg.start) + (day - 1) * 864e5).toISOString().slice(0, 10);
    // On a day of travel between cities, the city slept in is the one with time for a tour.
    const stop = pkg.stops.find((s) => date >= s.check_in && date < s.check_out) ?? pkg.stops.at(-1);
    return `in ${stop.city} on ${date}`;
  });
  if (dated !== text) return dated;
  const cities = new RegExp(pkg.cities.join('|'), 'i');
  return /\b(?:my|our|this) (?:trip|holiday)\b/i.test(text) && !cities.test(text) ? `${text} in ${pkg.cities[0]}` : text;
}
