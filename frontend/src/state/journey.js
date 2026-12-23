// Store references and traveler choices only. Package totals, availability and
// confirmations always come from the owning service.
import { createStore, useStore } from './store.js';
import { buildPrismHandoffUrl } from '../features/format.js';

const prefix = 'prism.journey.1.';
const pointer = prefix + 'active';
const memory = new Map();
function read(key, session = false) {
  try {
    return JSON.parse((session ? sessionStorage : localStorage).getItem(key)) ?? memory.get(key);
  } catch { return memory.get(key); }
}
function write(key, value, session = false) {
  memory.set(key, value);
  try { (session ? sessionStorage : localStorage).setItem(key, JSON.stringify(value)); }
  catch { /* Private browsing can restrict storage. Keep this page usable. */ }
}

const blank = () => ({ pkg: null, tours: [], stay: null, lastStay: null, browse: null });
export const stayDraftKey = id => 'prism.stay.v1:' + (id || 'draft');
const storageKey = id => prefix + 'items.' + (id || 'draft');
function load(id) {
  const saved = read(storageKey(id));
  return {
    ...blank(), ...(saved && Array.isArray(saved.tours) ? saved : {}),
    receipts: read(prefix + 'receipts') || [],
  };
}
const journey = createStore(load(read(pointer, true) ?? read(prefix + 'recent')));
export const useJourney = () => useStore(journey);
export const journeyKey = () => journey.getState().pkg?.id || 'draft';
function save(patch) {
  const { receipts, ...next } = { ...journey.getState(), ...patch };
  write(storageKey(next.pkg?.id), next);
  write(pointer, next.pkg?.id || '', true);
  write(prefix + 'recent', next.pkg?.id || '');
  journey.setState({ ...next, receipts });
}

if (typeof window !== 'undefined') {
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    const id = new URLSearchParams(location.search).get('package') || read(pointer, true);
    journey.setState(load(id));
    write(pointer, id || '', true);
  });
  window.addEventListener('storage', event => {
    const id = journey.getState().pkg?.id;
    if (event.key === storageKey(id) || event.key === prefix + 'receipts') journey.setState(load(id));
  });
}

export function activatePackage(data, carryDraft = false) {
  const id = data.id || data.package_id;
  if (!id) return;
  const stops = (data.city_plan || []).map(({ city, check_in, check_out, nights }) => ({ city, check_in, check_out, nights }));
  const offers = (data.items || []).map(item => item.details?.supplier_offer?.offer_id).filter(Boolean);
  const pkg = { id, cities: stops.map(s => s.city), stops, country: data.country, status: data.status, version: data.version, offers,
    start: data.start_date, end: data.end_date, adults: data.travelers?.adults,
    party: (data.travelers?.adults || 0) + (data.travelers?.child_ages?.length || 0) };
  const draft = carryDraft && !journey.getState().pkg;
  const previous = draft ? journey.getState() : load(id);
  // A tour in the itinerary is no longer a separate idea. Keep it only if it also has its own booking.
  save({ ...previous, pkg, tours: previous.tours.filter(t => t.reference || !offers.includes(t.offer_id)) });
  if (draft) {
    write(storageKey(null), blank());
    try {
      const unsaved = sessionStorage.getItem(stayDraftKey(null));
      if (unsaved) {
        sessionStorage.setItem(stayDraftKey(id), unsaved);
        sessionStorage.removeItem(stayDraftKey(null));
      }
    } catch { /* Optional tab storage. */ }
  }
}
export function useDraftHoliday() {
  save(load(null));
}
export function rememberStay(id) { save({ lastStay: id }); }
export function linkStay(stay) { save({ stay, lastStay: stay?.id || null }); }
export function rememberBrowse(browse) { save({ browse }); }
export function previousBrowse() { return journey.getState().browse; }
export function tourKey(t) {
  return JSON.stringify([t.source, t.destination, t.offer_id, t.date || null]);
}
export function addTour(tour, previous = tour) {
  const tours = journey.getState().tours.filter(t => tourKey(t) !== tourKey(tour) && tourKey(t) !== tourKey(previous));
  save({ tours: [...tours, tour] });
}
export function removeTour(tour) {
  save({ tours: journey.getState().tours.filter(t => tourKey(t) !== tourKey(tour)) });
}
export function rememberReceipt(tour, receipt) {
  const { receipts, tours } = journey.getState();
  const booked = { ...tour, ...receipt };
  const next = [booked, ...receipts.filter(r => r.reference !== receipt.reference)];
  write(prefix + 'receipts', next);
  journey.setState({ receipts: next });
  if (tours.some(t => tourKey(t) === tourKey(tour))) {
    save({ tours: [...tours.filter(t => tourKey(t) !== tourKey(tour) && tourKey(t) !== tourKey(booked)), booked] });
  }
}

/** A catalogue tour can join the open holiday while it is unconfirmed and stays in that city. */
export function joinsHoliday(tour, pkg) {
  return tour.source === 'catalogue' && pkg?.status === 'PLANNED' && pkg.cities.includes(tour.destination);
}
/** The number of a date in the holiday: 1 on the first day. */
export function dayNumber(date, pkg) {
  return (Date.parse(date) - Date.parse(pkg.start)) / 864e5 + 1;
}
/** Opens the holiday and adds this tour to it (bookingStore.previewTour). */
export function joinHolidayHref(tour, pkg) {
  return '/?' + new URLSearchParams({ package: pkg.id, tour: tour.offer_id, destination: tour.destination,
    ...(tour.date && { date: tour.date }), ...(tour.review && { review: '1' }) });
}

/** The stop of the open holiday this hotel could serve, while the holiday can still change. */
export function hotelStop(destination, pkg) {
  return pkg?.status === 'PLANNED' ? pkg.stops.find(s => s.city === destination) : undefined;
}
/** Opens the holiday with this supplier hotel chosen for its city (bookingStore.previewHotel). */
export function chooseHotelHref({ canonical_id, id }, destination, pkg) {
  return '/?' + new URLSearchParams({ package: pkg.id, hotel: 'PRISM-' + canonical_id, room: 'PRISM-' + id, destination });
}

export const stayCities = ['Bali', 'Bangkok', 'Singapore', 'Dubai', 'Kyoto', 'Jaipur'];
export function journeyHref(mode, options = {}) {
  const { pkg, lastStay, stay, browse, tours } = journey.getState();
  if (mode === 'legacy') {
    // `focus` is a tour's offer id or a date: the holiday opens at that visit or day.
    if (pkg) return '/?' + new URLSearchParams({ package: pkg.id, ...(options.focus && { focus: options.focus }) });
    return '/?view=trips&resume=1' + (tours.length || stay ? '#holiday-links' : '');
  }
  const stop = pkg?.stops.find(s => stayCities.includes(s.city));
  const destination = options.destination || stop?.city || stay?.destination || tours[0]?.destination;
  if (mode === 'prism') {
    if (!options.destination && lastStay) return '/?demo=prism&prism_itinerary=' + encodeURIComponent(lastStay);
    const chosen = pkg?.stops.find(s => s.city === destination);
    if (stayCities.includes(destination)) {
      return buildPrismHandoffUrl({ destination, start_date: chosen?.check_in || stay?.start,
        nights: chosen?.nights, adults: pkg?.adults }) + (options.destination ? '' : '&resume=1');
    }
    return '/?demo=prism&resume=1';
  }
  if (mode === 'sightseeing') {
    if (browse && !options.destination) return '/?view=' + (browse.destination === 'World Heritage' ? 'heritage' : 'sightseeing') + '&resume=1';
    const params = new URLSearchParams({ view: destination === 'World Heritage' ? 'heritage' : 'sightseeing' });
    if (destination) params.set('destination', destination);
    if (options.date) params.set('date', options.date);
    if (destination === 'Dubai' && (options.date || stop?.city === 'Dubai' || stay?.destination === 'Dubai')) params.set('catalogue', '1');
    return '/?' + params;
  }
  return '/?demo=prism&view=operator';
}

// Keep the same stay while previewing a compatible tour. A confirmed stay
// remains read-only, so its ID is never passed to the change drawer.
export function previewStayHref({ destination, group_id, offer_id, date }) {
  const { stay } = journey.getState();
  const params = new URLSearchParams({ demo: 'prism', destination, experience_group: group_id, experience_offer: offer_id });
  if (stay?.destination === destination && !stay.reference) params.set('prism_itinerary', stay.id);
  else params.set('resume', '1');
  if (date) params.set('experience_date', date);
  return '/?' + params;
}
