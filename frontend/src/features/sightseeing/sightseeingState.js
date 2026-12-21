import { createStore } from '../../state/store.js';
import { getExperienceFacets, getPrismDestinations, getSightseeing } from '../../services/prismApi.js';

export const PAGE_SIZE = 12;

export function createSightseeingStore() {
  const store = createStore({
    destinations: [], destination: '', filters: {}, offset: 0,
    facets: null, result: null, loading: true, error: null, check: '', checking: false,
  });
  const { getState, setState } = store;
  let catalogue, search, timer;

  function cancel() {
    catalogue?.abort();
    search?.abort();
    clearTimeout(timer);
  }

  async function loadPage() {
    const { destination, filters, offset } = getState();
    search = new AbortController();
    const { signal } = search;
    try {
      const result = await getSightseeing({ destination, ...filters, limit: PAGE_SIZE, offset }, { signal });
      if (!signal.aborted) setState({ result, loading: false });
    } catch (error) {
      if (!signal.aborted) setState({ loading: false, error: error.message });
    }
  }

  async function selectDestination(destination) {
    cancel();
    catalogue = new AbortController();
    const { signal } = catalogue;
    setState({ destination, check: '', checking: false, filters: {}, offset: 0, result: null, facets: null, loading: true, error: null });
    try {
      // Refresh the static facts once before requesting the first page of matching offers.
      const facets = await getExperienceFacets(destination, { signal });
      if (signal.aborted) return;
      setState({ facets });
      await loadPage();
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
      const destinations = data.destinations.filter(d => d.counts.canonical_experiences > 0).map(d => d.name);
      setState({ destinations });
      if (!destinations.length) {
        setState({ loading: false, error: 'There are no attractions in this catalogue yet.' });
        return;
      }
      await selectDestination(destinations.includes('Dubai') ? 'Dubai' : destinations[0]);
    } catch (error) {
      if (!signal.aborted) setState({ loading: false, error: error.message });
    }
  }

  function update(filters, offset = 0, delay = 0) {
    search?.abort();
    clearTimeout(timer);
    setState({ filters, offset, loading: true, error: null });
    timer = setTimeout(loadPage, delay);
  }

  function filter(key, value) {
    const filters = { ...getState().filters };
    if (value) filters[key] = value;
    else delete filters[key];
    update(filters, 0, key === 'q' ? 220 : 0);
  }

  async function checkFacts() {
    const { destination } = getState();
    const { signal } = catalogue;
    setState({ check: 'Checking stored records…', checking: true });
    try {
      const facets = await getExperienceFacets(destination, { signal });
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
    else if (destination) selectDestination(destination);
    else start();
  }

  return { ...store, start, cancel, selectDestination, update, filter, retry, checkFacts };
}
