import {
  applyPrismWhatIf,
  confirmPrismItinerary,
  discoverPrismTrips,
  getPrismCatalogueStatus,
  getPrismDemo,
  getPrismDestinations,
  getPrismExperienceContent,
  getPrismGroupOffers,
  getPrismHotelContent,
  getPrismItinerary,
  getPrismTravelerProfiles,
  listPrismItineraries,
  previewPrismRipple,
  resetPrismTravelerProfile,
  revalidatePrismItinerary,
  revertPrismItinerary,
  savePrismItinerary,
  savePrismTravelerProfile,
  simulatePrismWhatIf,
  stableStringify,
  updatePrismItinerary,
} from '../../services/prismApi.js';
import { createStore } from '../../state/store.js';
import { journeyKey, rememberStay, stayCities, stayDraftKey } from '../../state/journey.js';
import { addDays, parseIso } from '../price-landscape/dateUtils.js';
import { buildRippleChangeSet } from './rippleChanges.js';

export const TRAVEL_DNA_SOFT_FIELDS = [
  { key: 'walking_tolerance', label: 'Walking tolerance', low: 'Minimal walking', high: 'Long hikes OK' },
  { key: 'crowd_tolerance', label: 'Crowd tolerance', low: 'Quiet spots', high: 'Lively hubs OK' },
  { key: 'convenience_priority', label: 'Short-transit priority', low: 'Budget first', high: 'Minimal transit' },
  { key: 'budget_flexibility', label: 'Budget flexibility', low: 'Stretch every ₹', high: 'Comfort over savings' },
  { key: 'comfort_preference', label: 'Stay & quality comfort', low: 'Practical', high: 'Upscale comfort' },
  { key: 'cancellation_importance', label: 'Cancellation priority', low: 'Low priority', high: 'Refundable priority' },
];

export function cloneDefaultTravelDna() {
  return {
    profile_id: null,
    profile_version: 1,
    walking_tolerance: null,
    crowd_tolerance: null,
    convenience_priority: null,
    budget_flexibility: null,
    comfort_preference: null,
    cancellation_importance: null,
    interest_weights: {},
    hard_constraints: {
      require_refundable: false,
      wheelchair_accessible_only: false,
      max_walking_distance_m: null,
      max_daily_travel_minutes: null,
    },
    provenance: {},
    session_only: true,
  };
}

export function normalizeTravelDna(raw) {
  const base = cloneDefaultTravelDna();
  if (!raw || typeof raw !== 'object') return base;
  const hc = raw.hard_constraints || {};
  return {
    ...base,
    profile_id: raw.profile_id ?? null,
    profile_version: Number.isInteger(raw.profile_version) ? raw.profile_version : 1,
    walking_tolerance: typeof raw.walking_tolerance === 'number' ? raw.walking_tolerance : null,
    crowd_tolerance: typeof raw.crowd_tolerance === 'number' ? raw.crowd_tolerance : null,
    convenience_priority: typeof raw.convenience_priority === 'number' ? raw.convenience_priority : null,
    budget_flexibility: typeof raw.budget_flexibility === 'number' ? raw.budget_flexibility : null,
    comfort_preference: typeof raw.comfort_preference === 'number' ? raw.comfort_preference : null,
    cancellation_importance: typeof raw.cancellation_importance === 'number' ? raw.cancellation_importance : null,
    interest_weights: raw.interest_weights && typeof raw.interest_weights === 'object' ? { ...raw.interest_weights } : {},
    hard_constraints: {
      require_refundable: Boolean(hc.require_refundable),
      wheelchair_accessible_only: Boolean(hc.wheelchair_accessible_only),
      max_walking_distance_m: Number.isInteger(hc.max_walking_distance_m) ? hc.max_walking_distance_m : null,
      max_daily_travel_minutes: Number.isInteger(hc.max_daily_travel_minutes) ? hc.max_daily_travel_minutes : null,
    },
    provenance: raw.provenance && typeof raw.provenance === 'object' ? { ...raw.provenance } : {},
    session_only: raw.session_only !== false,
  };
}

export function isTravelDnaCustomized(dna) {
  if (!dna) return false;
  if (dna.profile_id) return true;
  if (TRAVEL_DNA_SOFT_FIELDS.some(({ key }) => typeof dna[key] === 'number')) return true;
  if (dna.interest_weights && Object.keys(dna.interest_weights).length > 0) return true;
  const hc = dna.hard_constraints || {};
  return Boolean(
    hc.require_refundable
    || hc.wheelchair_accessible_only
    || hc.max_walking_distance_m != null
    || hc.max_daily_travel_minutes != null,
  );
}

export function buildTravelDnaPayload(dna) {
  if (!isTravelDnaCustomized(dna)) return null;
  const hc = dna.hard_constraints || {};
  return {
    profile_id: dna.profile_id || null,
    profile_version: Number.isInteger(dna.profile_version) ? dna.profile_version : 1,
    walking_tolerance: typeof dna.walking_tolerance === 'number' ? Number(dna.walking_tolerance) : null,
    crowd_tolerance: typeof dna.crowd_tolerance === 'number' ? Number(dna.crowd_tolerance) : null,
    convenience_priority: typeof dna.convenience_priority === 'number' ? Number(dna.convenience_priority) : null,
    budget_flexibility: typeof dna.budget_flexibility === 'number' ? Number(dna.budget_flexibility) : null,
    comfort_preference: typeof dna.comfort_preference === 'number' ? Number(dna.comfort_preference) : null,
    cancellation_importance: typeof dna.cancellation_importance === 'number' ? Number(dna.cancellation_importance) : null,
    interest_weights: { ...(dna.interest_weights || {}) },
    hard_constraints: {
      require_refundable: Boolean(hc.require_refundable),
      wheelchair_accessible_only: Boolean(hc.wheelchair_accessible_only),
      max_walking_distance_m: Number.isInteger(hc.max_walking_distance_m) ? hc.max_walking_distance_m : null,
      max_daily_travel_minutes: Number.isInteger(hc.max_daily_travel_minutes) ? hc.max_daily_travel_minutes : null,
    },
    provenance: { ...(dna.provenance || {}) },
    session_only: dna.session_only !== false,
  };
}

const DEFAULT_TRAVEL_DNA_PRESETS = [
  {
    id: 'balanced_explorer', label: 'Balanced Explorer', pace: 'balanced', min_quality: 3.5, flexible_cancellation: true,
    interests: ['nature', 'culture', 'relaxation'],
    travel_dna: { walking_tolerance: 0.6, crowd_tolerance: 0.5, convenience_priority: 0.55, budget_flexibility: 0.5, comfort_preference: 0.55, cancellation_importance: 0.7 },
  },
  {
    id: 'culture_foodie', label: 'Culture & Foodie', pace: 'balanced', min_quality: 4, flexible_cancellation: true,
    interests: ['culture', 'food', 'history', 'architecture'],
    travel_dna: { walking_tolerance: 0.65, crowd_tolerance: 0.55, convenience_priority: 0.65, budget_flexibility: 0.55, comfort_preference: 0.65, cancellation_importance: 0.65, interest_weights: { culture: 1, food: 0.9, history: 0.75, architecture: 0.7 } },
  },
  {
    id: 'active_adventure', label: 'Active Adventure', pace: 'active', min_quality: 3.5, flexible_cancellation: false,
    interests: ['adventure', 'nature', 'nightlife'],
    travel_dna: { walking_tolerance: 0.9, crowd_tolerance: 0.75, convenience_priority: 0.4, budget_flexibility: 0.45, comfort_preference: 0.45, cancellation_importance: 0.3, interest_weights: { adventure: 1, nature: 0.85, nightlife: 0.6 } },
  },
  {
    id: 'relaxed_wellness', label: 'Relaxed Wellness', pace: 'relaxed', min_quality: 4.5, flexible_cancellation: true,
    interests: ['wellness', 'relaxation', 'nature'],
    travel_dna: { walking_tolerance: 0.25, crowd_tolerance: 0.2, convenience_priority: 0.85, budget_flexibility: 0.75, comfort_preference: 0.85, cancellation_importance: 0.85, interest_weights: { wellness: 1, relaxation: 0.95, nature: 0.7 } },
  },
  {
    id: 'family_comfort', label: 'Family Comfort', pace: 'relaxed', min_quality: 4, flexible_cancellation: true,
    interests: ['family', 'culture', 'shopping'],
    travel_dna: { walking_tolerance: 0.35, crowd_tolerance: 0.4, convenience_priority: 0.8, budget_flexibility: 0.6, comfort_preference: 0.75, cancellation_importance: 0.85, hard_constraints: { require_refundable: true, wheelchair_accessible_only: false, max_walking_distance_m: 2000, max_daily_travel_minutes: 120 } },
  },
];

export function itineraryRevision(item) {
  return item?.revision ?? item?.current_revision ?? null;
}

const DEFAULT_PREFERENCES = {
  destination: 'Bali',
  start_date: '2027-04-10',
  days: 4,
  adults: 2,
  budget: 65000,
  interests: ['nature', 'culture', 'relaxation'],
  required_amenities: [],
  pace: 'balanced',
  flexible_cancellation: true,
  min_quality: 3,
};

/** True once the ticked interests are the traveler's own rather than the form's starting set. */
export function interestsAreChosen(interests) {
  const defaults = DEFAULT_PREFERENCES.interests;
  return interests.length !== defaults.length || interests.some((tag) => !defaults.includes(tag));
}

export const DESTINATION_DEFAULT_BUDGETS = {
  Bali: 65000,
  Bangkok: 60000,
  Jaipur: 55000,
  Kyoto: 95000,
  Singapore: 110000,
  Dubai: 120000,
};

const idleRipple = { status: 'idle', change: null, data: null, error: '' };
const idleCatalogue = { status: 'idle', data: null, error: '' };
const idleSaved = { status: 'idle', error: '', revalidation: null };
const idleBooking = { status: 'idle', receipt: null, error: '', priceChanged: false };
const idleWhatIf = {
  open: false,
  status: 'idle',
  draft: null,
  data: null,
  error: '',
  selectedScenarioPlanId: null,
  applying: false,
  applyError: '',
};
const idleContentModal = {
  open: false,
  kind: null,
  entityId: null,
  status: 'idle',
  data: null,
  error: '',
};

export const DEFAULT_DESTINATIONS = stayCities;

// Property requirements used in discovery and the separate directory filter.
export const VERIFIED_AMENITY_OPTIONS = [
  { value: 'wi-fi', label: 'Wi-Fi' },
  { value: 'pool', label: 'Pool' },
  { value: 'spa', label: 'Spa' },
  { value: 'fitness', label: 'Gym' },
  { value: 'breakfast', label: 'Breakfast' },
  { value: 'parking', label: 'Parking' },
  { value: 'wheelchair access', label: 'Wheelchair Access' },
];

// The parser and older handoff links may use gym or wifi instead of catalogue codes.
function amenityCodes(values) {
  const codes = values.map((value) => value.trim().toLowerCase()).filter(Boolean);
  return [...new Set(codes.map((code) => code === 'gym' ? 'fitness' : code === 'wifi' ? 'wi-fi' : code))];
}

export const prismStore = createStore({
  form: DEFAULT_PREFERENCES,
  travelDna: cloneDefaultTravelDna(),
  selectedDnaId: '',
  dnaStatus: { status: 'idle', message: '', error: '' },
  budgetTouched: false,
  availableDestinations: DEFAULT_DESTINATIONS,
  travelerProfiles: DEFAULT_TRAVEL_DNA_PRESETS,
  supportedDateRange: { min_date: '2027-04-01', max_date: '2027-04-30', reference_date: '2027-04-01' },
  search: { status: 'idle', retry: null, error: '' },
  discovery: null,
  plan: null,
  savedItinerary: null,
  savedTrips: [],
  persistence: idleSaved,
  booking: idleBooking,
  preferredAmenity: '',
  ripple: idleRipple,
  whatIf: idleWhatIf,
  contentModal: idleContentModal,
  groupOffersStatus: { status: 'idle', groupId: null, kind: null, error: '' },
  acknowledgedWarnings: {},
  catalogue: idleCatalogue,
  notice: '',
  focus: 0,
  motion: null,
  impactSummary: '',
  lastRipple: null,
  liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [] },
});

// Keep only the search and offer IDs. Never restore prices or feasibility from browser storage.
const draftKey = () => stayDraftKey(journeyKey());
function readStayDraft() {
  try {
    const draft = JSON.parse(sessionStorage.getItem(draftKey()));
    return draft?.preferences?.destination ? draft : null;
  } catch { return null; }
}

let lastDiscovery;
let lastPlan;
let lastSaved;
prismStore.subscribe(() => {
  const { search, discovery, plan, savedItinerary } = prismStore.getState();
  if (search.status !== 'ready' || !discovery?.preferences) return;
  if (discovery === lastDiscovery && plan === lastPlan && savedItinerary === lastSaved) return;
  lastDiscovery = discovery;
  lastPlan = plan;
  lastSaved = savedItinerary;
  rememberStay(savedItinerary?.itinerary_id ?? null);
  try {
    if (savedItinerary) sessionStorage.removeItem(draftKey());
    else sessionStorage.setItem(draftKey(), JSON.stringify({
      preferences: discovery.preferences, selection: plan?.selection,
    }));
  } catch { /* Storage may be disabled. Explicit itinerary links still work. */ }
});

let searchController;
let rippleController;
let catalogueController;
let whatIfController;
let contentController;
let groupOffersController;
const contentCache = new Map();
const groupOffersCache = new Map();
let motionTimer;
let motionSequence = 0;

function syncItineraryUrl(itineraryId) {
  if (typeof window === 'undefined' || !window.history?.replaceState) return;
  const params = new URLSearchParams(window.location.search);
  // A new search, explicit reset or saved itinerary supersedes the legacy handoff.
  for (const key of ['resume', 'destination', 'start_date', 'days', 'adults', 'budget', 'amenity',
    'experience_group', 'experience_offer', 'experience_date']) params.delete(key);
  if (itineraryId) {
    params.set('prism_itinerary', itineraryId);
  } else {
    params.delete('prism_itinerary');
  }
  const qs = params.toString();
  const next = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
  window.history.replaceState(null, '', next);
}

function urlItineraryId() {
  if (typeof window === 'undefined') return null;
  return new URLSearchParams(window.location.search).get('prism_itinerary');
}

function urlHandoffPreferences() {
  if (typeof window === 'undefined') return null;
  const params = new URLSearchParams(window.location.search);
  const dest = params.get('destination');
  const startDate = params.get('start_date');
  const daysRaw = params.get('days');
  const adultsRaw = params.get('adults');
  const budgetRaw = params.get('budget');
  const amenities = amenityCodes(params.getAll('amenity').flatMap((value) => value.split(',')));
  if (!dest && !startDate && !daysRaw && !adultsRaw && !budgetRaw && !amenities.length) return null;

  const validDest = dest && DEFAULT_DESTINATIONS.includes(dest) ? dest : DEFAULT_PREFERENCES.destination;
  const daysNum = Number(daysRaw || DEFAULT_PREFERENCES.days);
  const days = Number.isFinite(daysNum) ? Math.min(7, Math.max(3, Math.round(daysNum))) : DEFAULT_PREFERENCES.days;
  const adultsNum = Number(adultsRaw || DEFAULT_PREFERENCES.adults);
  const adults = Number.isFinite(adultsNum) ? Math.min(4, Math.max(1, Math.round(adultsNum))) : DEFAULT_PREFERENCES.adults;
  const budgetNum = Number(budgetRaw);
  const budget = Number.isFinite(budgetNum) && budgetNum >= 1000
    ? Math.round(budgetNum)
    : (DESTINATION_DEFAULT_BUDGETS[validDest] ?? DEFAULT_PREFERENCES.budget);
  const groupId = params.get('experience_group');
  const date = params.get('experience_date');
  const sightseeing = groupId && dest === validDest && !params.has('prism_itinerary')
    ? { groupId, offerId: params.get('experience_offer'), date: parseIso(date)?.year >= 100 ? date : null }
    : null;
  const start_date = sightseeing?.date || (parseIso(startDate) ? startDate : DEFAULT_PREFERENCES.start_date);

  return {
    sightseeing,
    preferences: {
      ...DEFAULT_PREFERENCES,
      destination: validDest,
      start_date,
      days,
      adults,
      budget,
      required_amenities: amenities,
    },
    budgetTouched: Boolean(budgetRaw),
  };
}

export function rippleOrigin(trigger) {
  const rect = trigger?.getBoundingClientRect?.();
  return rect && rect.width > 0 && rect.height > 0
    ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
    : null;
}

function clearMotion() {
  clearTimeout(motionTimer);
  motionTimer = null;
  prismStore.setState({ motion: null });
}

export function setPrismField(name, value) {
  prismStore.setState((state) => {
    const nextForm = { ...state.form, [name]: value };
    let budgetTouched = state.budgetTouched;
    if (name === 'budget') {
      budgetTouched = true;
    } else if (name === 'destination' && !budgetTouched && DESTINATION_DEFAULT_BUDGETS[value]) {
      nextForm.budget = DESTINATION_DEFAULT_BUDGETS[value];
    }
    return { form: nextForm, budgetTouched };
  });
}

export function applyTravelDnaPreset(preset) {
  if (!preset) {
    prismStore.setState({ selectedDnaId: '' });
    return;
  }
  const rawDna = preset.travel_dna || {};
  const nextDna = normalizeTravelDna({
    ...rawDna,
    profile_id: preset.persisted ? preset.id : null,
    profile_version: preset.profile_version ?? 1,
    interest_weights: rawDna.interest_weights ?? preset.interest_weights ?? {},
    hard_constraints: rawDna.hard_constraints ?? preset.hard_constraints ?? {},
  });
  const prov = { ...nextDna.provenance };
  for (const { key } of TRAVEL_DNA_SOFT_FIELDS) {
    if (typeof nextDna[key] === 'number' && !prov[key]) {
      prov[key] = preset.is_synthetic === false ? 'explicit' : 'preset';
    }
  }
  for (const tag of Object.keys(nextDna.interest_weights)) {
    if (!prov[`interest:${tag}`]) {
      prov[`interest:${tag}`] = preset.is_synthetic === false ? 'explicit' : 'preset';
    }
  }
  nextDna.provenance = prov;
  prismStore.setState((state) => ({
    selectedDnaId: preset.id || '',
    travelDna: nextDna,
    dnaStatus: { status: 'idle', message: '', error: '' },
    form: {
      ...state.form,
      ...(preset.pace ? { pace: preset.pace } : {}),
      ...(Array.isArray(preset.interests) && preset.interests.length ? { interests: [...new Set(preset.interests)] } : {}),
      ...(preset.min_quality != null ? { min_quality: Number(preset.min_quality) } : {}),
      ...(typeof preset.flexible_cancellation === 'boolean' ? { flexible_cancellation: preset.flexible_cancellation } : {}),
    },
  }));
}

export function setTravelDnaSoftField(field, value) {
  prismStore.setState((state) => {
    const nextVal = value === null || value === '' ? null : Math.max(0, Math.min(1, Number(value)));
    const nextProv = { ...state.travelDna.provenance };
    nextProv[field] = nextVal === null ? 'neutral_default' : 'explicit';
    return {
      travelDna: {
        ...state.travelDna,
        [field]: nextVal,
        provenance: nextProv,
      },
      dnaStatus: { status: 'idle', message: '', error: '' },
    };
  });
}

export function setTravelDnaHardConstraint(field, value) {
  prismStore.setState((state) => {
    const nextProv = { ...state.travelDna.provenance };
    nextProv[field] = value ? 'explicit' : 'neutral_default';
    return {
      travelDna: {
        ...state.travelDna,
        hard_constraints: {
          ...state.travelDna.hard_constraints,
          [field]: value,
        },
        provenance: nextProv,
      },
      dnaStatus: { status: 'idle', message: '', error: '' },
    };
  });
}

export function setTravelDnaInterestWeight(interest, weight) {
  prismStore.setState((state) => {
    const nextWeights = { ...state.travelDna.interest_weights };
    const nextProv = { ...state.travelDna.provenance };
    if (weight === null || weight === '') {
      delete nextWeights[interest];
      delete nextProv[`interest:${interest}`];
    } else {
      nextWeights[interest] = Math.max(0, Math.min(1, Number(weight)));
      nextProv[`interest:${interest}`] = 'explicit';
    }
    return {
      travelDna: {
        ...state.travelDna,
        interest_weights: nextWeights,
        provenance: nextProv,
      },
      dnaStatus: { status: 'idle', message: '', error: '' },
    };
  });
}

export async function resetTravelDna({ triggerSearch = false } = {}) {
  const { travelDna } = prismStore.getState();
  const profileId = travelDna?.profile_id;
  prismStore.setState({
    selectedDnaId: '',
    travelDna: cloneDefaultTravelDna(),
    dnaStatus: { status: 'idle', message: 'Travel DNA overrides cleared to transparent neutral defaults.', error: '' },
  });
  if (profileId) {
    try {
      await resetPrismTravelerProfile(profileId, {
        clear_hard_constraints: true,
        clear_interest_weights: true,
      });
      loadTravelerProfiles(true);
    } catch {
      // Session state is already reset to neutral defaults.
    }
  }
  if (triggerSearch) {
    await discoverPrism();
  }
}

export async function saveCurrentTravelDnaProfile(profileName, { retentionPolicy = 'profile_retained', learningConsent = false } = {}) {
  const name = String(profileName || '').trim();
  if (!name) {
    prismStore.setState({ dnaStatus: { status: 'error', message: '', error: 'Enter a profile name before saving.' } });
    return null;
  }
  const { form, travelDna } = prismStore.getState();
  prismStore.setState({ dnaStatus: { status: 'saving', message: '', error: '' } });
  try {
    const budget = Math.max(1000, Number(form.budget) || 65000);
    const saved = await savePrismTravelerProfile({
      profile_name: name.slice(0, 120),
      archetype: 'custom',
      travel_pace: form.pace || 'balanced',
      budget_min_inr: Math.max(1000, Math.round(budget * 0.5)),
      budget_max_inr: budget,
      walking_tolerance: travelDna.walking_tolerance,
      crowd_tolerance: travelDna.crowd_tolerance,
      convenience_priority: travelDna.convenience_priority,
      budget_flexibility: travelDna.budget_flexibility,
      comfort_preference: travelDna.comfort_preference,
      cancellation_importance: travelDna.cancellation_importance,
      interest_weights: { ...(travelDna.interest_weights || {}) },
      hard_constraints: { ...travelDna.hard_constraints },
      provenance: { ...(travelDna.provenance || {}) },
      retention_policy: retentionPolicy,
      learning_consent: Boolean(learningConsent),
    });
    prismStore.setState({
      selectedDnaId: saved.profile_id,
      travelDna: normalizeTravelDna(saved.travel_dna),
      dnaStatus: { status: 'ready', message: `Saved Travel DNA "${saved.profile_name}" (v${saved.profile_version}).`, error: '' },
    });
    loadTravelerProfiles(true);
    return saved;
  } catch (error) {
    prismStore.setState({ dnaStatus: { status: 'error', message: '', error: error.message || 'Could not save Travel DNA profile.' } });
    return null;
  }
}

export function dismissRipple() {
  rippleController?.abort();
  rippleController = null;
  prismStore.setState({ ripple: idleRipple });
}

export function stopPrismRequests() {
  searchController?.abort();
  rippleController?.abort();
  catalogueController?.abort();
  whatIfController?.abort();
  contentController?.abort();
  groupOffersController?.abort();
  clearMotion();
}

// ------------------------------------------------------------------ Feature #07: Lazy Content Enrichment & Feature #27: Reality Check Ack

export async function openPrismContent(kind, entityId) {
  if (!kind || !entityId) return null;
  contentController?.abort();
  const cacheKey = `${kind}:${entityId}`;
  const cached = contentCache.get(cacheKey);
  if (cached) {
    prismStore.setState({
      contentModal: { open: true, kind, entityId, status: 'ready', data: cached, error: '' },
    });
    return cached;
  }
  const controller = new AbortController();
  contentController = controller;
  prismStore.setState({
    contentModal: { open: true, kind, entityId, status: 'loading', data: null, error: '' },
  });
  try {
    const data = kind === 'hotel'
      ? await getPrismHotelContent(entityId, { signal: controller.signal })
      : await getPrismExperienceContent(entityId, { signal: controller.signal });
    if (controller.signal.aborted) return null;
    contentCache.set(cacheKey, data);
    prismStore.setState({
      contentModal: { open: true, kind, entityId, status: 'ready', data, error: '' },
    });
    return data;
  } catch (error) {
    if (controller.signal.aborted) return null;
    prismStore.setState({
      contentModal: {
        open: true,
        kind,
        entityId,
        status: 'error',
        data: null,
        error: error.message || 'Could not load enriched details.',
      },
    });
    return null;
  }
}

export function closePrismContent() {
  contentController?.abort();
  contentController = null;
  prismStore.setState({ contentModal: idleContentModal });
}

export async function loadPrismGroupOffers(kind, groupId) {
  if (!kind || !groupId) return null;
  const listKey = kind === 'hotel' ? 'hotel_groups' : 'experience_groups';
  const state = prismStore.getState();
  const discovery = state.discovery;
  if (!discovery) return null;
  const groups = discovery[listKey] ?? [];
  const existing = groups.find((item) => item.id === groupId);
  if (existing && Array.isArray(existing.offers)) {
    prismStore.setState({ groupOffersStatus: { status: 'ready', groupId, kind, error: '' } });
    return existing;
  }

  const prefs = discovery.preferences ?? state.form ?? {};
  const rev = discovery.solver_stats?.input_fingerprint || discovery.catalogue_revision || 'v1';
  const cacheKey = `${rev}:${kind}:${groupId}`;
  const cached = groupOffersCache.get(cacheKey);
  if (cached) {
    prismStore.setState((cur) => {
      if (!cur.discovery) return {};
      const nextGroups = (cur.discovery[listKey] ?? []).map((item) =>
        item.id === groupId ? { ...item, ...cached, offers_loaded: true } : item,
      );
      return {
        discovery: { ...cur.discovery, [listKey]: nextGroups },
        groupOffersStatus: { status: 'ready', groupId, kind, error: '' },
      };
    });
    return cached;
  }

  groupOffersController?.abort();
  const controller = new AbortController();
  groupOffersController = controller;
  prismStore.setState({ groupOffersStatus: { status: 'loading', groupId, kind, error: '' } });
  try {
    const data = await getPrismGroupOffers(groupId, { kind, preferences: prefs, signal: controller.signal });
    if (controller.signal.aborted) return null;
    groupOffersCache.set(cacheKey, data);
    prismStore.setState((cur) => {
      if (!cur.discovery) return {};
      const nextGroups = (cur.discovery[listKey] ?? []).map((item) =>
        item.id === groupId ? { ...item, ...data, offers_loaded: true } : item,
      );
      return {
        discovery: { ...cur.discovery, [listKey]: nextGroups },
        groupOffersStatus: { status: 'ready', groupId, kind, error: '' },
      };
    });
    return data;
  } catch (error) {
    if (controller.signal.aborted) return null;
    prismStore.setState({
      groupOffersStatus: {
        status: 'error',
        groupId,
        kind,
        error: error.message || 'Could not load supplier offers for this group.',
      },
    });
    return null;
  }
}

export function acknowledgeRealityWarning(planId, warningId) {
  if (!planId || !warningId) return;
  prismStore.setState((state) => {
    const existing = state.acknowledgedWarnings[planId] ?? [];
    if (existing.includes(warningId)) return {};
    return {
      acknowledgedWarnings: {
        ...state.acknowledgedWarnings,
        [planId]: [...existing, warningId],
      },
    };
  });
}

export function restoreRealityWarnings(planId) {
  if (!planId) return;
  prismStore.setState((state) => {
    const next = { ...state.acknowledgedWarnings };
    delete next[planId];
    return { acknowledgedWarnings: next };
  });
}

export async function loadPrismCatalogueStatus() {
  catalogueController?.abort();
  const controller = new AbortController();
  catalogueController = controller;
  prismStore.setState({ catalogue: { status: 'loading', data: prismStore.getState().catalogue.data, error: '' } });
  try {
    const data = await getPrismCatalogueStatus({ signal: controller.signal });
    if (!controller.signal.aborted) {
      prismStore.setState({ catalogue: { status: 'ready', data, error: '' } });
    }
  } catch (error) {
    if (!controller.signal.aborted) {
      prismStore.setState({ catalogue: { status: 'error', data: null, error: error.message } });
    }
  }
}

export async function loadSavedPrismTrips() {
  try {
    const res = await listPrismItineraries();
    prismStore.setState({ savedTrips: res?.itineraries ?? [] });
  } catch {
    // Non-blocking background read
  }
}

let travelerProfilesLoaded = false;

export async function loadTravelerProfiles(force = false) {
  if (travelerProfilesLoaded && !force) return;
  travelerProfilesLoaded = true;
  try {
    const res = await getPrismTravelerProfiles();
    const rows = Array.isArray(res) ? res : (res?.profiles ?? []);
    if (!rows.length) return;
    const mapped = rows.slice(0, 12).map((p) => {
      const weights = p.interest_weights ?? {};
      const topInterests = Object.entries(weights)
        .filter(([, w]) => Number(w) >= 0.5)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 4)
        .map(([k]) => k);
      const comfortVal = typeof p.comfort_preference === 'number' ? p.comfort_preference : 0.5;
      return {
        id: p.profile_id,
        persisted: true,
        is_synthetic: Boolean(p.is_synthetic),
        profile_version: p.profile_version ?? 1,
        label: `${p.profile_name}${p.is_synthetic ? (p.archetype ? ` (${p.archetype.replace(/_/g, ' ')})` : '') : ' (Saved)'}`,
        pace: p.travel_pace || 'balanced',
        min_quality: comfortVal >= 0.8 ? 4.5 : comfortVal >= 0.65 ? 4 : 3.5,
        flexible_cancellation: (typeof p.flexibility_preference === 'number' ? p.flexibility_preference >= 0.4 : p.flexibility_preference !== 'strict'),
        interests: topInterests.length ? topInterests : ['nature', 'culture'],
        interest_weights: weights,
        hard_constraints: p.hard_constraints ?? {},
        travel_dna: p.travel_dna ?? {
          profile_id: p.profile_id,
          profile_version: p.profile_version ?? 1,
          walking_tolerance: p.walking_tolerance ?? null,
          crowd_tolerance: p.crowd_tolerance ?? null,
          convenience_priority: p.convenience_priority ?? null,
          budget_flexibility: p.budget_flexibility ?? null,
          comfort_preference: typeof p.comfort_preference === 'number' ? p.comfort_preference : null,
          cancellation_importance: p.cancellation_importance ?? null,
          interest_weights: weights,
          hard_constraints: p.hard_constraints ?? {},
          provenance: p.provenance ?? {},
          session_only: p.retention_policy === 'session_only',
        },
      };
    });
    prismStore.setState({ travelerProfiles: [...DEFAULT_TRAVEL_DNA_PRESETS, ...mapped] });
  } catch {
    // Fallback presets remain active
  }
}

async function hydrateSavedItinerary(itineraryId, controller, snapshot) {
  const saved = snapshot ?? await getPrismItinerary(itineraryId, { signal: controller.signal });
  if (controller.signal.aborted) return false;
  const discovery = await discoverPrismTrips(saved.preferences, { signal: controller.signal });
  if (controller.signal.aborted) return false;
  const snapPlan = saved.plan ?? saved.plan_snapshot;
  const hydratedPlan = snapPlan?.feasible ? snapPlan : (discovery.recommended ?? discovery.plans?.[0] ?? null);
  const rev = itineraryRevision(saved);
  clearGroupOffers();
  prismStore.setState({
    form: discovery.preferences,
    travelDna: normalizeTravelDna(discovery.preferences?.travel_dna),
    selectedDnaId: discovery.preferences?.travel_dna?.profile_id || '',
    budgetTouched: true,
    ...(Array.isArray(discovery.available_destinations) && discovery.available_destinations.length
      ? { availableDestinations: discovery.available_destinations }
      : {}),
    ...(discovery.supported_date_range ? { supportedDateRange: discovery.supported_date_range } : {}),
    search: { status: 'ready', retry: null, error: '' },
    discovery,
    plan: hydratedPlan,
    savedItinerary: saved,
    persistence: idleSaved,
    booking: saved.status === 'BOOKED' && saved.booking_reference
      ? {
          status: 'confirmed',
          receipt: {
            reference: saved.booking_reference,
            itinerary_id: saved.itinerary_id,
            status: 'BOOKED',
            total_inr: saved.confirmed_total_inr ?? hydratedPlan?.metrics?.total ?? null,
            confirmed_at: saved.confirmed_at ?? null,
            traveler_name: saved.traveler_name ?? null,
            trip: saved.trip ?? null,
          },
          error: '',
          priceChanged: false,
        }
      : idleBooking,
    notice: saved.status === 'BOOKED' && saved.booking_reference
      ? `Loaded confirmed booking ${saved.booking_reference} ("${saved.name}").`
      : `Loaded saved trip "${saved.name}" (rev #${rev ?? 1}).`,
  });
  return true;
}

function clearGroupOffers() {
  groupOffersController?.abort();
  groupOffersController = null;
  groupOffersCache.clear();
  prismStore.setState({ groupOffersStatus: { status: 'idle', groupId: null, kind: null, error: '' } });
}

async function loadDiscovery(preferences, moveToResults, { restoreFromUrl = false } = {}) {
  searchController?.abort();
  clearGroupOffers();
  clearMotion();
  dismissRipple();
  const controller = new AbortController();
  searchController = controller;
  const params = restoreFromUrl && typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null;
  const resume = params?.get('resume') === '1' && !params.has('prism_itinerary');
  const stored = resume ? readStayDraft() : null;
  const handoff = !preferences && restoreFromUrl ? urlHandoffPreferences() : null;
  // A draft for another place never replaces the place this page was opened for.
  const draft = params?.has('destination') && handoff && stored?.preferences.destination !== handoff.preferences.destination ? null : stored;
  const effectivePrefs = preferences ?? draft?.preferences ?? handoff?.preferences ?? null;
  const destination = effectivePrefs?.destination ?? DEFAULT_PREFERENCES.destination;
  const sightseeing = handoff?.sightseeing;
  const retry = () => sightseeing || draft || params?.has('prism_itinerary')
    ? loadDiscovery(null, true, { restoreFromUrl: true }) : loadDiscovery(effectivePrefs, true);
  if (!restoreFromUrl) {
    syncItineraryUrl(null);
    rememberStay(null);
    try { sessionStorage.removeItem(draftKey()); } catch { /* Optional tab storage. */ }
  }
  prismStore.setState({
    form: effectivePrefs ?? DEFAULT_PREFERENCES,
    ...(preferences === null ? { budgetTouched: handoff?.budgetTouched ?? false } : {}),
    search: { status: 'loading', destination, retry, error: '' },
    discovery: null,
    plan: null,
    savedItinerary: null,
    persistence: idleSaved,
    booking: idleBooking,
    notice: '',
    impactSummary: '',
    lastRipple: null,
  });

  try {
    const existingId = restoreFromUrl ? urlItineraryId() : null;
    if (existingId) {
      try {
        const ok = await hydrateSavedItinerary(existingId, controller);
        if (ok) {
          const groupId = params.get('experience_group');
          const date = params.get('experience_date');
          prismStore.setState(({ focus, search, discovery, savedItinerary }) => ({
            focus: focus + 1,
            search: groupId && savedItinerary?.status !== 'BOOKED' && params.get('destination') === discovery.preferences.destination
              ? { ...search, sightseeing: { groupId, offerId: params.get('experience_offer'), date: parseIso(date) ? date : null } }
              : search,
          }));
        }
        if (ok || controller.signal.aborted) return;
      } catch (err) {
        if (controller.signal.aborted || err?.name === 'AbortError') return;
        if (err?.status !== 404) throw err;
        syncItineraryUrl(null);
      }
    }
    // Near the end of a quote calendar, move the start back to fit the whole stay.
    // The planner still decides the actual sightseeing date and checks the new quote.
    let trip = effectivePrefs;
    if (sightseeing?.date && !draft) {
      const { supported_date_range: range } = await getPrismDestinations({ signal: controller.signal });
      if (controller.signal.aborted) return;
      const latestStart = addDays(range?.max_date, 1 - trip.days);
      if (range?.min_date && latestStart) {
        const start = sightseeing.date > latestStart ? latestStart : sightseeing.date;
        trip = { ...trip, start_date: start < range.min_date ? range.min_date : start };
      }
    }
    const discovery = trip
      ? await discoverPrismTrips(trip, { signal: controller.signal, refreshStays: !restoreFromUrl })
      : await getPrismDemo({ signal: controller.signal });
    if (controller.signal.aborted) return;
    let plan = discovery.recommended?.feasible
      ? discovery.recommended
      : discovery.plans?.find((option) => option.feasible) ?? null;
    let notice = '';
    if (draft?.selection) {
      const { selection } = draft;
      let restored = discovery.plans?.find(option => option.feasible &&
        stableStringify(option.selection) === stableStringify(selection));
      if (!restored && selection.hotel_offer_id) {
        // Custom swaps and locks may be outside the new shortlist. The preview's
        // baseline re-evaluates the precise selection without saving a revision.
        try {
          const preview = await previewPrismRipple({
            preferences: discovery.preferences, selection,
            change_kind: 'hotel', offer_id: selection.hotel_offer_id,
          }, { signal: controller.signal });
          if (preview.before?.feasible) restored = preview.before;
        } catch { /* An expired selection can still have a valid replacement. */ }
        if (controller.signal.aborted) return;
      }
      if (restored) plan = restored;
      else notice = 'Your previous selection could not be verified. Review the latest results before booking.';
    }
    prismStore.setState({
      form: discovery.preferences,
      notice,
      ...(draft ? { travelDna: normalizeTravelDna(discovery.preferences.travel_dna), budgetTouched: true } : {}),
      ...(Array.isArray(discovery.available_destinations) && discovery.available_destinations.length
        ? { availableDestinations: discovery.available_destinations }
        : {}),
      ...(discovery.supported_date_range ? { supportedDateRange: discovery.supported_date_range } : {}),
      search: { status: 'ready', retry: !plan && discovery.status === 'SEARCH_INCOMPLETE' ? retry : null, error: '', sightseeing },
      discovery,
      plan,
    });
  } catch (error) {
    if (controller.signal.aborted) return;
    prismStore.setState({ search: { status: 'error', destination, retry, error: error.message } });
  }

  if (moveToResults || sightseeing || draft) prismStore.setState(({ focus }) => ({ focus: focus + 1 }));
}

export function resetPrism(moveToResults = false) {
  whatIfController?.abort();
  whatIfController = null;
  contentController?.abort();
  contentController = null;
  contentCache.clear();
  prismStore.setState({
    travelDna: cloneDefaultTravelDna(),
    selectedDnaId: '',
    dnaStatus: { status: 'idle', message: '', error: '' },
    whatIf: idleWhatIf,
    contentModal: idleContentModal,
    booking: idleBooking,
    preferredAmenity: '',
    liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [] },
    acknowledgedWarnings: {},
  });
  return loadDiscovery(null, moveToResults, { restoreFromUrl: !moveToResults });
}

export function discoverPrism() {
  const { form, travelDna } = prismStore.getState();
  const { travel_dna: _ignored, ...baseForm } = form;
  const dnaPayload = buildTravelDnaPayload(travelDna);
  const payload = {
    ...baseForm,
    days: Number(baseForm.days),
    adults: Number(baseForm.adults),
    budget: Number(baseForm.budget),
    min_quality: Number(baseForm.min_quality ?? 3),
    interests: [...new Set(baseForm.interests ?? [])],
    ...(dnaPayload ? { travel_dna: dnaPayload } : {}),
  };
  return loadDiscovery(payload, true);
}

// ------------------------------------------------------------------ Feature #23: What-If Simulator State Actions

function buildWhatIfDraft(preferences, plan) {
  const dna = normalizeTravelDna(preferences?.travel_dna);
  return {
    destination: preferences?.destination || 'Bali',
    start_date: preferences?.start_date || '2027-04-10',
    days: Number(preferences?.days ?? 4),
    adults: Number(preferences?.adults ?? 2),
    budget: Number(preferences?.budget ?? 65000),
    pace: preferences?.pace || 'balanced',
    min_quality: Number(preferences?.min_quality ?? 3),
    flexible_cancellation: Boolean(preferences?.flexible_cancellation ?? true),
    interests: [...(preferences?.interests ?? ['nature', 'culture', 'relaxation'])],
    require_refundable: Boolean(dna.hard_constraints.require_refundable),
    wheelchair_accessible_only: Boolean(dna.hard_constraints.wheelchair_accessible_only),
    max_walking_distance_m: dna.hard_constraints.max_walking_distance_m,
    max_daily_travel_minutes: dna.hard_constraints.max_daily_travel_minutes,
    walking_tolerance: dna.walking_tolerance,
    crowd_tolerance: dna.crowd_tolerance,
    convenience_priority: dna.convenience_priority,
    keep_locks: true,
    locked_count: (plan?.selection?.locked_offer_ids ?? []).length,
  };
}

export function openWhatIfSimulator() {
  const { discovery, plan } = prismStore.getState();
  if (!discovery?.preferences || !plan?.feasible) return;
  whatIfController?.abort();
  whatIfController = null;
  prismStore.setState({
    whatIf: {
      ...idleWhatIf,
      open: true,
      draft: buildWhatIfDraft(discovery.preferences, plan),
    },
  });
}

export function updateWhatIfDraft(patch) {
  prismStore.setState((state) => ({
    whatIf: {
      ...state.whatIf,
      draft: state.whatIf.draft ? { ...state.whatIf.draft, ...patch } : patch,
      applyError: '',
    },
  }));
}

export function selectWhatIfScenarioPlan(planId) {
  prismStore.setState((state) => ({
    whatIf: {
      ...state.whatIf,
      selectedScenarioPlanId: planId,
      applyError: '',
    },
  }));
}

export function discardWhatIfSimulator() {
  whatIfController?.abort();
  whatIfController = null;
  // Never mutates baseline form, discovery, plan, or savedItinerary (AC-23.01).
  prismStore.setState({ whatIf: idleWhatIf });
}

export async function runWhatIfSimulation(draftOverride = null) {
  const { discovery, plan, savedItinerary, whatIf } = prismStore.getState();
  if (!discovery?.preferences || !plan?.selection) return null;
  const draft = draftOverride ? { ...whatIf.draft, ...draftOverride } : whatIf.draft;
  if (!draft) return null;

  whatIfController?.abort();
  const controller = new AbortController();
  whatIfController = controller;

  const basePrefs = discovery.preferences;
  const overrides = {
    destination: draft.destination,
    start_date: draft.start_date,
    days: Number(draft.days),
    adults: Number(draft.adults),
    budget: Number(draft.budget),
    pace: draft.pace,
    min_quality: Number(draft.min_quality ?? 3),
    flexible_cancellation: Boolean(draft.flexible_cancellation),
    interests: [...new Set(draft.interests ?? basePrefs.interests ?? [])],
    keep_locks: Boolean(draft.keep_locks),
  };

  const hasDnaOverride = (
    draft.require_refundable
    || draft.wheelchair_accessible_only
    || draft.max_walking_distance_m != null
    || draft.max_daily_travel_minutes != null
    || typeof draft.walking_tolerance === 'number'
    || typeof draft.crowd_tolerance === 'number'
    || typeof draft.convenience_priority === 'number'
    || Boolean(basePrefs.travel_dna)
  );
  if (hasDnaOverride) {
    const baseDna = normalizeTravelDna(basePrefs.travel_dna);
    overrides.travel_dna = {
      ...baseDna,
      walking_tolerance: typeof draft.walking_tolerance === 'number' ? draft.walking_tolerance : null,
      crowd_tolerance: typeof draft.crowd_tolerance === 'number' ? draft.crowd_tolerance : null,
      convenience_priority: typeof draft.convenience_priority === 'number' ? draft.convenience_priority : null,
      hard_constraints: {
        require_refundable: Boolean(draft.require_refundable),
        wheelchair_accessible_only: Boolean(draft.wheelchair_accessible_only),
        max_walking_distance_m: Number.isInteger(draft.max_walking_distance_m) ? draft.max_walking_distance_m : null,
        max_daily_travel_minutes: Number.isInteger(draft.max_daily_travel_minutes) ? draft.max_daily_travel_minutes : null,
      },
    };
  }

  prismStore.setState((state) => ({
    whatIf: {
      ...state.whatIf,
      draft,
      status: 'loading',
      error: '',
      applyError: '',
    },
  }));

  try {
    const rev = itineraryRevision(savedItinerary);
    const data = await simulatePrismWhatIf(
      {
        baseline_preferences: basePrefs,
        baseline_selection: plan.selection,
        ...(savedItinerary?.itinerary_id ? { baseline_itinerary_id: savedItinerary.itinerary_id } : {}),
        ...(Number.isInteger(rev) ? { baseline_revision: rev } : {}),
        overrides,
      },
      { signal: controller.signal },
    );
    if (controller.signal.aborted) return null;
    prismStore.setState((state) => ({
      whatIf: {
        ...state.whatIf,
        status: 'ready',
        data,
        error: '',
        selectedScenarioPlanId: data.scenario?.recommended?.id ?? data.scenario?.plans?.[0]?.id ?? null,
      },
    }));
    return data;
  } catch (error) {
    if (controller.signal.aborted) return null;
    prismStore.setState((state) => ({
      whatIf: {
        ...state.whatIf,
        status: 'error',
        error: error.message || 'Could not simulate hypothetical scenario.',
      },
    }));
    return null;
  }
}

export function applyWhatIfRelaxation(suggestedOverride) {
  if (!suggestedOverride || typeof suggestedOverride !== 'object') return null;
  const patch = {};
  for (const key of ['start_date', 'days', 'adults', 'budget', 'pace', 'min_quality', 'keep_locks']) {
    if (suggestedOverride[key] !== undefined) patch[key] = suggestedOverride[key];
  }
  const hc = suggestedOverride.travel_dna?.hard_constraints;
  if (hc && typeof hc === 'object') {
    for (const hkey of ['require_refundable', 'wheelchair_accessible_only', 'max_walking_distance_m', 'max_daily_travel_minutes']) {
      if (hc[hkey] !== undefined) patch[hkey] = hc[hkey];
    }
  }
  return runWhatIfSimulation(patch);
}

export async function commitWhatIfScenario() {
  const { whatIf, savedItinerary } = prismStore.getState();
  const data = whatIf.data;
  if (!data || !data.can_apply) return false;
  const plans = data.scenario?.plans ?? [];
  const chosen = plans.find((p) => p.id === whatIf.selectedScenarioPlanId) ?? data.scenario?.recommended;
  if (!chosen?.feasible) return false;

  prismStore.setState((state) => ({
    whatIf: { ...state.whatIf, applying: true, applyError: '' },
  }));

  try {
    const rev = itineraryRevision(savedItinerary);
    const res = await applyPrismWhatIf({
      scenario_preferences: data.scenario.preferences,
      scenario_selection: chosen.selection,
      ...(savedItinerary?.itinerary_id ? { baseline_itinerary_id: savedItinerary.itinerary_id } : {}),
      ...(Number.isInteger(rev) ? { expected_revision: rev } : {}),
      scenario_fingerprint: data.scenario_fingerprint,
      change_reason: 'what_if_apply',
    });
    const nextPrefs = res.preferences ?? res.discovery?.preferences ?? data.scenario.preferences;
    const nextSaved = res.saved_itinerary ?? savedItinerary;
    const nextRev = itineraryRevision(nextSaved);
    clearGroupOffers();
    prismStore.setState({
      form: nextPrefs,
      travelDna: normalizeTravelDna(nextPrefs?.travel_dna),
      selectedDnaId: nextPrefs?.travel_dna?.profile_id || '',
      budgetTouched: true,
      ...(Array.isArray(res.discovery?.available_destinations) && res.discovery.available_destinations.length
        ? { availableDestinations: res.discovery.available_destinations }
        : {}),
      ...(res.discovery?.supported_date_range ? { supportedDateRange: res.discovery.supported_date_range } : {}),
      discovery: res.discovery,
      plan: res.plan,
      savedItinerary: nextSaved,
      persistence: idleSaved,
      whatIf: idleWhatIf,
      notice: nextSaved
        ? `What-If scenario applied after live quote revalidation · Saved revision #${nextRev}.`
        : 'What-If scenario applied after live quote revalidation.',
      impactSummary: `Applied hypothetical scenario (${chosen.label}) to your ${nextPrefs.destination} trip.`,
    });
    if (nextSaved) loadSavedPrismTrips();
    return true;
  } catch (error) {
    prismStore.setState((state) => ({
      whatIf: {
        ...state.whatIf,
        applying: false,
        applyError: error.message || 'Scenario apply was blocked. Refresh your baseline and try again.',
      },
    }));
    return false;
  }
}

export function selectedOfferIds(plan) {
  const selection = plan?.selection;
  return selection ? [selection.hotel_offer_id, ...selection.experience_offer_ids] : [];
}

export function keepsLocks(candidate, plan) {
  const offered = selectedOfferIds(candidate);
  return (plan?.selection.locked_offer_ids ?? []).every((id) => offered.includes(id));
}

export function sameSelection(a, b) {
  if (!a || !b || a.selection.hotel_offer_id !== b.selection.hotel_offer_id) return false;
  const first = a.selection.experience_offer_ids;
  const second = b.selection.experience_offer_ids;
  return first.length === second.length && first.every((id) => second.includes(id));
}

async function persistRevisionIfSaved(nextPlan, changeReason) {
  const { savedItinerary, discovery } = prismStore.getState();
  const expectedRev = itineraryRevision(savedItinerary);
  if (!savedItinerary?.itinerary_id || !Number.isInteger(expectedRev) || !discovery?.preferences) return;
  prismStore.setState({ persistence: { status: 'saving', error: '', revalidation: null } });
  try {
    const updated = await updatePrismItinerary(savedItinerary.itinerary_id, {
      expected_revision: expectedRev,
      preferences: discovery.preferences,
      selection: nextPlan.selection,
      change_reason: (changeReason || 'ripple_edit').slice(0, 120),
    });
    const nextRev = itineraryRevision(updated);
    prismStore.setState({
      savedItinerary: updated,
      persistence: idleSaved,
      notice: `${changeReason || 'Change applied'} · Saved revision #${nextRev}.`,
    });
    loadSavedPrismTrips();
  } catch (error) {
    prismStore.setState({
      persistence: { status: 'error', error: error.message || 'Could not persist itinerary revision.', revalidation: null },
    });
  }
}

export function selectPrismPlan(candidate, notice = '', trigger = null) {
  const { plan, discovery, ripple } = prismStore.getState();
  if (!candidate?.feasible || !keepsLocks(candidate, plan)) return false;
  clearMotion();
  const changes = plan ? buildRippleChangeSet(plan, candidate, discovery?.preferences) : null;
  const motion = changes?.changes.length ? {
    id: ++motionSequence, before: plan, after: candidate, changes, origin: rippleOrigin(trigger),
  } : null;
  // Keep the applied ripple's headline and delta so the plan header can show it until the next search.
  const lastRipple = motion && ripple?.status === 'ready' ? {
    summary: ripple.data?.explanations?.[0] || changes.summary,
    delta: ripple.data?.delta ?? null,
    appliedAt: Date.now(),
  } : null;
  dismissRipple();
  const nextPlan = {
    ...candidate,
    selection: { ...candidate.selection, locked_offer_ids: plan?.selection.locked_offer_ids ?? [] },
  };
  prismStore.setState({
    plan: nextPlan,
    notice,
    motion,
    impactSummary: changes?.changes.length ? changes.summary : '',
    ...(lastRipple ? { lastRipple } : {}),
  });
  if (motion) motionTimer = setTimeout(() => {
    if (prismStore.getState().motion?.id === motion.id) prismStore.setState({ motion: null });
  }, 2200);
  persistRevisionIfSaved(nextPlan, notice);
  return true;
}

export async function saveCurrentPrismTrip(customName) {
  const { plan, discovery, savedItinerary } = prismStore.getState();
  if (!plan?.feasible || !discovery?.preferences) return null;
  prismStore.setState({ persistence: { status: 'saving', error: '', revalidation: null } });
  try {
    const expectedRev = itineraryRevision(savedItinerary);
    if (savedItinerary?.itinerary_id && Number.isInteger(expectedRev)) {
      const updated = await updatePrismItinerary(savedItinerary.itinerary_id, {
        expected_revision: expectedRev,
        preferences: discovery.preferences,
        selection: plan.selection,
        change_reason: 'manual_save',
      });
      const nextRev = itineraryRevision(updated);
      prismStore.setState({
        savedItinerary: updated,
        persistence: idleSaved,
        notice: `Saved "${updated.name}" at revision #${nextRev}.`,
      });
      loadSavedPrismTrips();
      return updated;
    }
    const dest = discovery.preferences.destination || 'Bali';
    const name = (customName || `${dest} ${plan.label || 'PRISM Trip'}`).trim().slice(0, 80);
    const saved = await savePrismItinerary({
      name,
      preferences: discovery.preferences,
      selection: plan.selection,
      is_demo: false,
    });
    const rev = itineraryRevision(saved);
    syncItineraryUrl(saved.itinerary_id);
    prismStore.setState({
      savedItinerary: saved,
      persistence: idleSaved,
      notice: `Saved "${saved.name}" (rev #${rev}). Future edits will auto-save.`,
    });
    loadSavedPrismTrips();
    return saved;
  } catch (error) {
    prismStore.setState({ persistence: { status: 'error', error: error.message || 'Could not save itinerary.', revalidation: null } });
    return null;
  }
}

export async function openSavedPrismTrip(itineraryId, snapshot) {
  if (!itineraryId) return;
  syncItineraryUrl(itineraryId);
  searchController?.abort();
  const controller = new AbortController();
  searchController = controller;
  const destination = snapshot?.preferences?.destination;
  const retry = () => openSavedPrismTrip(itineraryId);
  prismStore.setState({
    search: { status: 'loading', destination, retry, error: '' },
    ...(snapshot ? { form: snapshot.preferences, plan: null, discovery: null, savedItinerary: snapshot, persistence: idleSaved } : {}),
    notice: '',
  });
  try {
    await hydrateSavedItinerary(itineraryId, controller, snapshot);
  } catch (error) {
    if (!controller.signal.aborted) {
      prismStore.setState({ search: { status: 'error', destination, retry, error: error.message || 'Could not load saved trip.' } });
    }
  }
}

export async function revalidateCurrentPrismTrip() {
  const { savedItinerary } = prismStore.getState();
  if (!savedItinerary?.itinerary_id) return null;
  prismStore.setState({ persistence: { status: 'revalidating', error: '', revalidation: null } });
  try {
    const report = await revalidatePrismItinerary(savedItinerary.itinerary_id);
    const missing = report.offers?.find((offer) => offer.unverified_required_amenities?.length)?.unverified_required_amenities;
    const allValid = report.all_confirmed_unchanged ?? report.all_valid ?? false;
    const changedCount = Array.isArray(report.offers)
      ? report.offers.filter((o) => o.outcome && o.outcome !== 'confirmed_unchanged').length
      : (report.changes?.length || (allValid ? 0 : 1));
    const rev = itineraryRevision(savedItinerary);
    prismStore.setState({
      persistence: { status: 'idle', error: '', revalidation: { ...report, all_valid: allValid, changed_count: changedCount } },
      notice: missing?.length
        ? `Required hotel amenities are no longer verified: ${missing.join(', ')}. Choose another stay.`
        : allValid
        ? `All pinned quotes verified valid (rev #${rev}).`
        : `Revalidation detected ${changedCount} quote/availability change(s).`,
    });
    return report;
  } catch (error) {
    prismStore.setState({ persistence: { status: 'error', error: error.message || 'Revalidation failed.', revalidation: null } });
    return null;
  }
}

export async function revertCurrentPrismTrip(targetRevision) {
  const { savedItinerary, discovery } = prismStore.getState();
  const expectedRev = itineraryRevision(savedItinerary);
  if (!savedItinerary?.itinerary_id || !Number.isInteger(expectedRev) || !Number.isInteger(targetRevision) || targetRevision < 1) return null;
  prismStore.setState({ persistence: { status: 'reverting', error: '', revalidation: null } });
  try {
    const reverted = await revertPrismItinerary(savedItinerary.itinerary_id, {
      expected_revision: expectedRev,
      target_revision: targetRevision,
    });
    if (prismStore.getState().savedItinerary !== savedItinerary) return reverted;
    const nextRev = itineraryRevision(reverted);
    // Reverting across a What-If edit may restore a different set of eligible offers.
    if (reverted.preferences && stableStringify(reverted.preferences) !== stableStringify(discovery?.preferences)) {
      await openSavedPrismTrip(savedItinerary.itinerary_id, reverted);
      loadSavedPrismTrips();
      return reverted;
    }
    const nextPlan = reverted.plan ?? reverted.plan_snapshot;
    prismStore.setState({
      savedItinerary: reverted,
      plan: nextPlan ?? prismStore.getState().plan,
      persistence: idleSaved,
      notice: `Reverted "${reverted.name}" to revision #${targetRevision} (now rev #${nextRev}).`,
    });
    loadSavedPrismTrips();
    return reverted;
  } catch (error) {
    prismStore.setState({ persistence: { status: 'error', error: error.message || 'Could not revert revision.', revalidation: null } });
    return null;
  }
}

export function clearPrismBookingError() {
  prismStore.setState((state) => ({
    booking: { ...state.booking, error: '', priceChanged: false, status: state.booking.receipt ? 'confirmed' : 'idle' },
  }));
}

export async function confirmCurrentPrismTrip({
  travelerName = '',
  acknowledgeOverBudget = false,
  acceptPriceChange = false,
} = {}) {
  const state = prismStore.getState();
  const { plan, discovery } = state;
  if (!plan?.feasible || !discovery?.preferences) return null;

  prismStore.setState((s) => ({
    booking: { ...s.booking, status: 'confirming', error: '', priceChanged: false },
  }));

  let activeSaved = state.savedItinerary;
  if (!activeSaved?.itinerary_id) {
    activeSaved = await saveCurrentPrismTrip();
    if (!activeSaved?.itinerary_id) {
      prismStore.setState({
        booking: {
          status: 'error',
          receipt: null,
          error: prismStore.getState().persistence?.error || 'Could not save this stay before booking.',
          priceChanged: false,
        },
      });
      return null;
    }
  }

  try {
    const rev = itineraryRevision(activeSaved);
    const receipt = await confirmPrismItinerary(activeSaved.itinerary_id, {
      expected_revision: Number.isInteger(rev) ? rev : undefined,
      traveler_name: travelerName.trim() || undefined,
      acknowledge_over_budget: Boolean(acknowledgeOverBudget),
      accept_price_change: Boolean(acceptPriceChange),
    });
    const nextSaved = {
      ...activeSaved,
      status: 'BOOKED',
      booking_reference: receipt.reference,
      confirmed_at: receipt.confirmed_at,
      confirmed_total_inr: receipt.total_inr,
      traveler_name: receipt.traveler_name ?? null,
      trip: receipt.trip ?? null,
    };
    prismStore.setState({
      savedItinerary: nextSaved,
      booking: { status: 'confirmed', receipt, error: '', priceChanged: false },
      notice: `Booking confirmed · Reference ${receipt.reference}.`,
    });
    loadSavedPrismTrips();
    return receipt;
  } catch (error) {
    const code = error?.body?.error;
    prismStore.setState({
      booking: {
        status: 'error',
        receipt: null,
        error: (typeof error.body?.detail === 'string' && error.body.detail)
          || error.message || 'Could not confirm this stay. Please try again.',
        priceChanged: code === 'PRICE_CHANGED',
      },
    });
    return null;
  }
}

export function setPreferredAmenity(value) {
  prismStore.setState({ preferredAmenity: value || '' });
}

export function togglePrismLock(id) {
  const { plan } = prismStore.getState();
  if (!selectedOfferIds(plan).includes(id)) return;
  const locked = plan.selection.locked_offer_ids ?? [];
  const next = locked.includes(id) ? locked.filter((offerId) => offerId !== id) : [...locked, id];
  dismissRipple();
  prismStore.setState({ plan: { ...plan, selection: { ...plan.selection, locked_offer_ids: next } }, notice: '' });
}

export async function previewPrismChange(change, trigger = null) {
  const { discovery, plan } = prismStore.getState();
  if (!discovery || !plan?.feasible) return;
  clearMotion();
  dismissRipple();
  const controller = new AbortController();
  rippleController = controller;
  const origin = rippleOrigin(trigger);
  const runId = ++motionSequence;
  prismStore.setState({ ripple: { status: 'loading', change, data: null, error: '', origin, runId } });

  try {
    const data = await previewPrismRipple(
      { preferences: discovery.preferences, selection: plan.selection, ...change },
      { signal: controller.signal },
    );
    if (!controller.signal.aborted) prismStore.setState({ ripple: {
      status: 'ready', change, data, error: '', origin, runId,
      changes: buildRippleChangeSet(data.before, data.after, discovery.preferences),
    } });
  } catch (error) {
    if (!controller.signal.aborted) {
      prismStore.setState({ ripple: { status: 'error', change, data: null, error: error.message, runId } });
    }
  }
}

let prismLiveFillTimer = null;

export function clearPrismRecentlyFilled() {
  if (prismLiveFillTimer) clearTimeout(prismLiveFillTimer);
  prismLiveFillTimer = null;
  prismStore.setState((state) => (state.liveFill?.recentlyFilled?.length
    ? { liveFill: { ...state.liveFill, recentlyFilled: [] } }
    : {}));
}

/** Incrementally apply a PRISM Talk-to-Fill parse result directly onto prismStore.form & Travel DNA. Never submits discovery. */
export function applyPrismLiveFill(result) {
  const state = prismStore.getState();
  if (!result || state.search.status === 'loading') return { applied: [], reset: false };
  const previousForm = { ...state.form, interests: [...(state.form.interests ?? [])] };
  const previousTravelDna = normalizeTravelDna(state.travelDna);
  const previousPreferredAmenity = state.preferredAmenity || '';

  if (result.action === 'RESET_FORM') {
    if (prismLiveFillTimer) clearTimeout(prismLiveFillTimer);
    prismStore.setState({
      form: { ...DEFAULT_PREFERENCES, interests: [...DEFAULT_PREFERENCES.interests] },
      travelDna: cloneDefaultTravelDna(),
      preferredAmenity: '',
      liveFill: {
        recentlyFilled: Object.keys(DEFAULT_PREFERENCES),
        previousForm,
        previousTravelDna,
        previousPreferredAmenity,
        lastApplied: ['reset'],
      },
    });
    prismLiveFillTimer = setTimeout(clearPrismRecentlyFilled, 2400);
    return { applied: ['reset'], reset: true };
  }

  const patch = result.patch ?? {};
  const nextForm = { ...state.form };
  let nextTravelDna = state.travelDna;
  const applied = [];
  for (const key of ['resume', 'destination', 'start_date', 'days', 'adults', 'budget', 'pace', 'interests', 'flexible_cancellation', 'min_quality']) {
    if (patch[key] !== undefined && patch[key] !== null) {
      nextForm[key] = key === 'interests' ? [...patch[key]] : patch[key];
      applied.push(key);
    }
  }
  if (typeof patch.wheelchair_accessible_only === 'boolean') {
    const nextProv = { ...(nextTravelDna.provenance || {}), wheelchair_accessible_only: patch.wheelchair_accessible_only ? 'explicit' : 'neutral_default' };
    nextTravelDna = {
      ...nextTravelDna,
      hard_constraints: {
        ...nextTravelDna.hard_constraints,
        wheelchair_accessible_only: patch.wheelchair_accessible_only,
      },
      provenance: nextProv,
    };
    applied.push('wheelchair_accessible_only');
  }
  if (Array.isArray(patch.amenities) && patch.amenities.length > 0) {
    nextForm.required_amenities = amenityCodes([...(nextForm.required_amenities ?? []), ...patch.amenities]);
    applied.push('amenities');
  }
  if (!applied.length) return { applied: [], reset: false };

  if (prismLiveFillTimer) clearTimeout(prismLiveFillTimer);
  prismStore.setState({
    form: nextForm,
    travelDna: nextTravelDna,
    liveFill: {
      recentlyFilled: applied,
      previousForm,
      previousTravelDna,
      previousPreferredAmenity,
      lastApplied: applied,
    },
  });
  prismLiveFillTimer = setTimeout(clearPrismRecentlyFilled, 2400);
  return { applied, reset: false };
}

export function undoPrismLiveFill() {
  const { liveFill } = prismStore.getState();
  if (!liveFill?.previousForm) return false;
  if (prismLiveFillTimer) clearTimeout(prismLiveFillTimer);
  prismLiveFillTimer = null;
  prismStore.setState({
    form: { ...liveFill.previousForm, interests: [...(liveFill.previousForm.interests ?? [])] },
    ...(liveFill.previousTravelDna ? { travelDna: liveFill.previousTravelDna } : {}),
    preferredAmenity: liveFill.previousPreferredAmenity ?? '',
    liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [] },
  });
  return true;
}
