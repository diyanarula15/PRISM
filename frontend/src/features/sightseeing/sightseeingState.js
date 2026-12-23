import { previousBrowse, rememberBrowse } from '../../state/journey.js';
import { createStore } from '../../state/store.js';
import { getExperienceFacets, getPrismDestinations, getSightseeing, getSightseeingCalendar } from '../../services/prismApi.js';
import { addDays, isWithin, parseIso } from '../price-landscape/dateUtils.js';

export const HERITAGE = 'World Heritage';
export const PAGE_SIZE = 12;

export const WEEK = 7;
const closedCalendar = { open: false, start: null, days: [], loading: false, error: null };

function weekStart(range, date) {
  const start = date ? addDays(date, -Math.floor(WEEK / 2)) : range.start;
  const latest = addDays(range.end, 1 - WEEK);
  return start < range.start || latest < range.start ? range.start : start > latest ? latest : start;
}

export function createSightseeingStore() {
  const store = createStore({
    calendar: closedCalendar, destinations: [], heritageCount: 0, destination: '', filters: {}, offset: 0,
    facets: null, result: null, loading: true, error: null, check: '', checking: false,
  });
  const { getState, setState } = store;
  let catalogue, search, calendarRead, timer;
  let catalogueOnly = false;
  const source = () => catalogueOnly ? { catalogue_only: true } : {};

  function cancel() {
    catalogue?.abort();
    search?.abort();
    calendarRead?.abort();
    clearTimeout(timer);
  }

  // Capture speech immediately, then parse with the first complete catalogue context.
  function readyForRequest(signal) {
    return new Promise((resolve, reject) => {
      function cleanup() {
        unsubscribe();
        signal.removeEventListener('abort', check);
      }
      function check() {
        const state = getState();
        if (signal.aborted || state.error || (state.facets && state.result)) {
          cleanup();
          if (signal.aborted) reject(new DOMException('Cancelled', 'AbortError'));
          else if (state.error) reject(new Error('Sightseeing could not load. Retry the catalogue, then submit your request again.'));
          else resolve(state);
        }
      }
      const unsubscribe = store.subscribe(check);
      signal.addEventListener('abort', check);
      check();
    });
  }

  function closeCalendar() {
    calendarRead?.abort();
    setState({ calendar: closedCalendar });
  }

  async function compareDates(start) {
    const { filters, destination, result } = getState();
    const range = result?.date_range;
    if (!range?.start || !range?.end) return;
    const { date, ...criteria } = filters;
    const first = start || weekStart(range, date);
    // Bound the last page to stored inventory, including short fixture calendars.
    let days = WEEK;
    while (days > 1 && addDays(first, days - 1) > range.end) days--;
    calendarRead?.abort();
    calendarRead = new AbortController();
    const { signal } = calendarRead;
    const calendar = { ...closedCalendar, open: true, start: first };
    setState({ calendar: { ...calendar, loading: true } });
    try {
      const data = await getSightseeingCalendar({ ...source(), ...criteria, destination, start: first, days }, { signal });
      if (!signal.aborted) setState({ calendar: { ...calendar, days: data.days } });
    } catch (error) {
      if (!signal.aborted) setState({ calendar: { ...calendar, error: error.message } });
    }
  }

  async function loadPage() {
    const { destination, filters, offset } = getState();
    search = new AbortController();
    const { signal } = search;
    try {
      const result = await getSightseeing({ ...source(), destination, ...filters, limit: PAGE_SIZE, offset }, { signal });
      if (signal.aborted) return;
      rememberBrowse({ destination, filters, offset, catalogueOnly });
      setState({ result, loading: false });
      const { calendar } = getState();
      if (result.snapshots || !result.date_range?.start || !result.date_range?.end) closeCalendar();
      else if (calendar.open && !calendar.days.length) {
        compareDates(isWithin(calendar.start, result.date_range.start, result.date_range.end) ? calendar.start : null);
      } else if (filters.date && !result.total && (!calendar.open ||
          calendar.days.some(day => day.date === filters.date && day.status === 'available'))) {
        // A previously offered departure may have just sold out.
        compareDates();
      }
      return result;
    } catch (error) {
      if (!signal.aborted) setState({ loading: false, error: error.message });
    }
  }

  async function selectDestination(destination, filters = {}, prepared = null, restore = {}) {
    catalogueOnly = !!restore.catalogueOnly && destination === 'Dubai';
    cancel();
    catalogue = new AbortController();
    const { signal } = catalogue;
    setState({ destination, calendar: closedCalendar, check: '', checking: false, filters, offset: restore.offset || 0, result: null, facets: null, loading: true, error: null });
    try {
      // Refresh the static facts once before requesting the first page of matching offers.
      const facets = prepared || await getExperienceFacets(destination, { signal, catalogueOnly });
      if (signal.aborted) return;
      setState({ facets });
      return loadPage();
    } catch (error) {
      if (!signal.aborted) setState({ loading: false, error: error.message });
    }
  }

  async function start() {
    cancel();
    catalogue = new AbortController();
    const { signal } = catalogue;
    setState({ loading: true, error: null });
    try {
      const data = await getPrismDestinations({ signal });
      if (signal.aborted) return;
      const destinations = (data.sightseeing_destinations || data.destinations).filter(d => d.counts.canonical_experiences > 0).map(d => d.name);
      const heritageCount = data.destinations.find(d => d.name === HERITAGE)?.counts.canonical_experiences || 0;
      const hasDubaiSnapshots = data.sightseeing_destinations?.some(d => d.name === 'Dubai' && d.snapshot_dates?.length);
      setState({ destinations, heritageCount, hasDubaiSnapshots });
      if (!destinations.length) {
        setState({ loading: false, error: 'There are no attractions in this catalogue yet.' });
        return;
      }
      const featured = destinations.includes('Dubai') ? 'Dubai' : destinations[0];
      // The home page and the header hand over a destination and a search through the address.
      const params = new URLSearchParams(window.location.search);
      const showHeritage = params.get('view') === 'heritage';
      const asked = destinations.find(name => name.toLowerCase() === (params.get('destination') || '').toLowerCase());
      const q = (params.get('q') || '').slice(0, 200);
      const saved = params.has('resume') && !asked && !q && !params.has('ask') && previousBrowse();
      if (saved && destinations.includes(saved.destination)) {
        await selectDestination(saved.destination, saved.filters, null, saved);
        return;
      }
      const destination = showHeritage && heritageCount ? HERITAGE : asked && asked !== HERITAGE ? asked : featured;
      const date = params.get('date');
      await selectDestination(destination, { ...(q && { q }), ...(parseIso(date) && { date }) }, null,
        { catalogueOnly: params.get('catalogue') === '1' });
    } catch (error) {
      if (!signal.aborted) setState({ loading: false, error: error.message });
    }
  }

  function update(filters, offset = 0, delay = 0, reuseWeek = false) {
    search?.abort();
    calendarRead?.abort();
    clearTimeout(timer);
    const { calendar, filters: previous } = getState();
    const start = previous.date === filters.date ? calendar.start : null;
    const keep = reuseWeek && calendar.days.length;
    setState({
      filters, offset, loading: true, error: null,
      calendar: calendar.open && !keep
        ? { ...closedCalendar, start, open: true, loading: true }
        : calendar,
    });
    if (!delay) return loadPage();
    timer = setTimeout(loadPage, delay);
  }

  function filter(key, value) {
    const filters = { ...getState().filters };
    if (value) filters[key] = value;
    else delete filters[key];
    if (key === 'meal') delete filters.meal_type;
    const inWeek = key === 'date' && getState().calendar.days.some(day => day.date === value);
    update(filters, 0, key === 'q' ? 220 : 0, inWeek);
  }

  /** Resolve with Clara's matching page, or undefined if superseded or the catalogue failed. */
  async function applyRequest(destination, patch = {}, prepared = null, replace = false) {
    const merged = base => {
      const next = { ...base };
      if ('meal' in patch) delete next.meal_type;
      if (patch.refundable === true && !('free_cancellation' in patch)) delete next.free_cancellation;
      for (const [key, value] of Object.entries(patch)) {
        if (value == null || value === false || value === '') delete next[key];
        else next[key] = value;
      }
      return next;
    };
    const switching = destination && destination !== getState().destination;
    const filters = merged(switching || replace ? {} : getState().filters);
    const result = await (switching ? selectDestination(destination, filters, prepared) : update(filters));
    if (getState().filters === filters) return result;
  }

  async function checkFacts() {
    const { destination } = getState();
    const { signal } = catalogue;
    setState({ check: 'Checking stored records…', checking: true });
    try {
      const facets = await getExperienceFacets(destination, { signal, catalogueOnly });
      if (signal.aborted) return;
      setState({ facets, check: 'Check complete', checking: false });
      const { filters, offset } = getState();
      update(filters, offset);
    } catch (error) {
      if (!signal.aborted) setState({ check: error.message, checking: false });
    }
  }

  function retry() {
    const { destination, facets, filters, offset } = getState();
    if (facets) update(filters, offset);
    else if (destination) selectDestination(destination, filters, null, { catalogueOnly });
    else start();
  }

  return { ...store, start, cancel, readyForRequest, selectDestination, update, filter, retry, checkFacts, applyRequest, compareDates, closeCalendar };
}
