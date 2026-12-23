import { activatePackage, useDraftHoliday } from './journey.js';
/**
 * state/bookingStore.js - holiday state + actions. Components read it with `useStore()` and call
 * the actions below; only this file talks to services/travelApi.js.
 *
 * SQLite (backend) is the source of truth for a package. The browser keeps only the package id,
 * in the page URL (`?package=<id>`), so a refresh, the back button or a shared link reopens the
 * same saved package. Nothing about prices or rules is computed here.
 */

import { createStore } from './store.js';
import { ApiError } from '../services/apiClient.js';
import { searchPackageOptions, selectPackageOption as postSelectOption } from '../services/packageOptionsApi.js';
import {
  applyPackageChange,
  exportPackage,
  getDelayScenarios,
  getMeta,
  getPackage,
  getPackageOptions,
  getTripAlternatives,
  previewPackageChange,
} from '../services/travelApi.js';
import { isFieldBlocked } from '../features/quick-request/applyableFields.js';
import { itineraryChanges } from '../features/itineraryRipple.js';
import { formatDate } from '../features/format.js';

/** The 7 request fields, as the traveler typed them (strings). */
export const EMPTY_FORM = Object.freeze({
  departure: '',
  country: '',
  start_date: '',
  nights: '',
  adults: '',
  child_ages: '',
  budget: '',
});

/**
 * result.status: EMPTY | LOADING | FOUND | OVER_BUDGET | INFEASIBLE | SEARCH_INCOMPLETE |
 *                NOT_FOUND | ERROR
 * result.response: the backend envelope `{ status, package, reasons, suggestions, ... }`.
 * result.focus: bumped whenever the result section should scroll into view.
 */
const EMPTY_RESULT = Object.freeze({ status: 'EMPTY', packageId: null, response: null, error: null });
const IDLE_SUBMIT = Object.freeze({ status: 'idle', fieldErrors: {}, message: null });
const CLOSED_PICK = Object.freeze({ previewId: null, selectingId: null, error: null });

/**
 * change.status: closed | loading | options | previewing | preview | applying | error
 * change.target: { kind, stay_id?, item_id?, date?, label } - what the drawer is changing.
 * change.options: the options response; change.selectedKey: the chosen option; change.preview: the
 * preview response; change.command: the command that was previewed (with base_version).
 * change.notice: shown after a saved change.
 */
const CLOSED_CHANGE = Object.freeze({
  status: 'closed',
  target: null,
  options: null,
  selectedKey: null,
  slot: '',
  preview: null,
  command: null,
  error: null,
  notice: null,
});

/**
 * delay.status: idle | loading | ready | error | version_conflict | applying
 * delay.batch: the sweep response for `batch.base_version` of the open package (the four scenarios).
 * It is kept after closing so reopening the panel for the same version needs no request.
 * delay.selected: the chosen delay in minutes (60 | 120 | 180 | 240). Switching it never requests.
 * delay.error: { code, message } for a failed load or save. delay.message: the conflict notice.
 */
export const DELAY_LEVELS = Object.freeze([60, 120, 180, 240]);
const CLOSED_DELAY = Object.freeze({ status: 'idle', batch: null, selected: 60, error: null, message: null });

export const bookingStore = createStore({
  meta: { status: 'idle', data: null, error: null },
  form: EMPTY_FORM,
  naturalLanguage: { active: false, unresolved: [] },
  liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [], lastAction: null },
  /** submit.status: idle | loading | invalid | error */
  submit: IDLE_SUBMIT,
  result: { ...EMPTY_RESULT, focus: 0 },
  exporting: { status: 'idle', name: null, error: null },
  change: CLOSED_CHANGE,
  delay: CLOSED_DELAY,
  /** alternatives.status: idle | loading | ready | error - nearest searches that do have a trip */
  alternatives: { status: 'idle', data: null, error: null },
  /**
   * Attractions the traveler ticked to add together (Phase 8A multi-add), in tick order:
   * [{ attraction_id, name, city, date: 'YYYY-MM-DD', preferred_start: 'HH:MM' | null }].
   */
  attractionSelection: [],
  /** The attraction detail drawer: { open, attraction_id, item_id (visit:<id> when planned) | null, date | null } */
  attractionDetails: { open: false, attraction_id: null, item_id: null, date: null },
  /** The hotel detail drawer: { open, hotel_id, stay_id (the stay it was opened from) | null } */
  hotelDetails: { open: false, hotel_id: null, stay_id: null },
  /** Which top-level overlay is open: null | 'landscape' | 'saved' | 'lookup' */
  panel: null,
  savedTripsRevision: 0,
  /**
   * The "pick your trip" step (Phase 8B). The options themselves are result.response when
   * result.status === 'OPTIONS' (result.status === 'SEARCHING' while they load).
   * previewId: option whose details are open; selectingId: option being saved; error: message.
   */
  optionPick: CLOSED_PICK,
  /**
   * The options list a package was chosen from, so "Back to all options" can show it again:
   * { response, chosen: [package ids picked from it] } | null. Cleared by a new search.
   */
  optionsBack: null,
  /** Live visual spotlight when Clara inspects or updates an itinerary item on screen. */
  claraHighlight: { itemId: null, date: null, kind: null, label: null },
  /**
   * The ripple for the last saved change (see features/itineraryRipple.js), or null:
   * { id, started, origin, steps, removedDates, totalDelta }. `started` once the page has scrolled to it.
   */
  itineraryRipple: null,
  /** Clara's corner chat. Here, not in the component, so it carries on from the option list into the trip. */
  claraOpen: false,
  claraMessages: [], // { from: 'you' | 'clara', text, rows?, link? }
});

const get = bookingStore.getState;
const set = bookingStore.setState;
/** Increments on every new result so a slower, older response can never overwrite a newer one. */
let resultSeq = 0;
let alternativesSeq = 0;
let changeSeq = 0;
let changeTrigger = null;
let delaySeq = 0;
let delayTrigger = null;

// ── URL: the durable reference to the open package ─────────────────────────
const PARAM = 'package';

// A search is not a package until the user picks an option. Keep that
// intermediate step in this tab. Selection still goes through postSelectOption.
const draftKey = 'prism.builder.1';
let lastForm = EMPTY_FORM, lastOptions = null;
bookingStore.subscribe(() => {
  const { form, result } = get();
  if (result.packageId || !['EMPTY', 'OPTIONS', 'INFEASIBLE'].includes(result.status)) return;
  if (typeof window === 'undefined' || new URLSearchParams(window.location.search).get('view') !== 'trips') return;
  const options = result.status === 'OPTIONS' ? result.response : null;
  if (lastForm === form && lastOptions === options) return;
  lastForm = form;
  lastOptions = options;
  try { sessionStorage.setItem(draftKey, JSON.stringify({ form, options })); } catch { /* Optional tab storage. */ }
});

function restoreBuilder() {
  const params = new URLSearchParams(location.search);
  if (params.has('package') || params.get('view') !== 'trips' || params.has('demo')) return;
  useDraftHoliday();
  if (!params.has('resume') || get().result.status !== 'EMPTY') return;
  try {
    const draft = JSON.parse(sessionStorage.getItem(draftKey));
    if (draft?.form) set({ form: { ...EMPTY_FORM, ...draft.form } });
    if (draft?.options?.search_id) showResult({ status: 'OPTIONS', response: draft.options });
  } catch { /* Start fresh if an old draft is unreadable. */ }
}

/** @returns {string | null} */
export function packageIdFromUrl() {
  return new URLSearchParams(window.location.search).get(PARAM)?.trim() || null;
}

/** @param {string | null} packageId @param {'push' | 'replace'} mode */
function writePackageIdToUrl(packageId, mode = 'push') {
  const url = new URL(window.location.href);
  if (packageId) {
    for (const key of ['demo', 'view', 'prism_itinerary', 'experience_group', 'experience_offer', 'experience_date',
      'resume', 'destination', 'ask', 'q', 'date', 'voice', 'catalogue', 'tour', 'review', 'hotel', 'room', 'focus']) url.searchParams.delete(key);
    url.hash = '';
    url.searchParams.set(PARAM, packageId);
  } else {
    // Starting a new search from a shared package must stay in the holiday builder.
    if (url.searchParams.has(PARAM)) url.searchParams.set('view', 'trips');
    url.searchParams.delete(PARAM);
  }
  if (url.href !== window.location.href) {
    window.history[mode === 'replace' ? 'replaceState' : 'pushState'](null, '', url);
  }
}

/**
 * Open the package named in the URL now and on back/forward navigation.
 * @returns {() => void} cleanup
 */
export function startUrlSync() {
  restoreBuilder();
  const sync = () => {
    const packageId = packageIdFromUrl();
    const { result } = get();
    if (packageId && packageId !== result.packageId) loadPackage(packageId);
    else if (!packageId && (result.packageId || result.status === 'SEARCHING')) {
      // browser Back from a package chosen from options returns to those options
      if (canGoBackToOptions(get())) showResult({ status: 'OPTIONS', packageId: null, response: get().optionsBack.response }, false);
      else {
        showResult(EMPTY_RESULT, false);
        restoreBuilder();
      }
    }
  };
  sync();
  window.addEventListener('popstate', sync);
  return () => window.removeEventListener('popstate', sync);
}

// ── Meta (form options) ────────────────────────────────────────────────────
export async function loadMeta() {
  if (['loading', 'ready'].includes(get().meta.status)) return;
  set({ meta: { status: 'loading', data: null, error: null } });
  try {
    set({ meta: { status: 'ready', data: await getMeta(), error: null } });
  } catch (error) {
    set({ meta: { status: 'error', data: null, error: error.message } });
  }
}

// ── Request form ───────────────────────────────────────────────────────────
/** @param {keyof typeof EMPTY_FORM} name @param {string} value */
export function setField(name, value) {
  set((state) => {
    const { [name]: _cleared, ...fieldErrors } = state.submit.fieldErrors;
    return { form: { ...state.form, [name]: value }, submit: { ...state.submit, fieldErrors } };
  });
}

/** Explicitly apply reviewed NLP values. The live manual form wins over stale interpretations. */
export function applyParsedTrip(values, baseForm, result, { replaceExisting = false } = {}) {
  const state = get();
  const form = { ...state.form };
  const applied = [], skipped = [];
  for (const name of Object.keys(EMPTY_FORM)) {
    const value = values[name];
    if (value == null || isFieldBlocked(name, result)) continue;
    if (state.submit.status === 'loading' || form[name] !== baseForm[name] || (!replaceExisting && form[name] !== '')) {
      skipped.push(name); continue;
    }
    form[name] = name === 'child_ages' ? value.join(', ') : String(value);
    applied.push(name);
  }
  const fieldErrors = { ...state.submit.fieldErrors };
  for (const name of applied) delete fieldErrors[name];
  set({ form, submit: { ...state.submit, fieldErrors, message: null },
        naturalLanguage: { active: true, applied, skipped,
          unresolved: (result.missing_fields ?? []).filter((name) => !applied.includes(name) && form[name] === '') } });
  return { applied, skipped };
}

let liveFillTimer = null;

export function clearRecentlyFilled() {
  if (liveFillTimer) clearTimeout(liveFillTimer);
  liveFillTimer = null;
  set((state) => (state.liveFill.recentlyFilled.length
    ? { liveFill: { ...state.liveFill, recentlyFilled: [] } }
    : {}));
}

/**
 * Incrementally apply a Talk-to-Fill parse result directly onto the live form.
 * Saves the pre-patch form snapshot so the user can undo in one click. Never submits.
 */
export function applyLiveFill(result) {
  const state = get();
  if (!result || state.submit.status === 'loading') return { applied: [], cleared: [], reset: false };
  const previousForm = { ...state.form };
  const form = { ...state.form };
  const applied = [];
  const cleared = [];

  if (result.action === 'RESET_FORM') {
    if (liveFillTimer) clearTimeout(liveFillTimer);
    set({
      form: { ...EMPTY_FORM },
      submit: IDLE_SUBMIT,
      naturalLanguage: { active: false, unresolved: [] },
      liveFill: { recentlyFilled: [], previousForm, lastApplied: [], lastAction: 'RESET_FORM' },
    });
    return { applied: [], cleared: Object.keys(EMPTY_FORM), reset: true };
  }

  for (const name of result.cleared_fields ?? []) {
    if (name in form && form[name] !== '') {
      form[name] = '';
      cleared.push(name);
    }
  }

  const patch = result.patch ?? {};
  for (const name of Object.keys(EMPTY_FORM)) {
    const value = patch[name];
    if (value == null || isFieldBlocked(name, result)) continue;
    const formatted = name === 'child_ages' ? (Array.isArray(value) ? value.join(', ') : String(value)) : String(value);
    if (form[name] !== formatted) {
      form[name] = formatted;
      applied.push(name);
    } else if (formatted !== '' || name === 'child_ages') {
      applied.push(name);
    }
  }

  const touched = [...new Set([...applied, ...cleared])];
  if (!touched.length) return { applied: [], cleared: [], reset: false };

  const fieldErrors = { ...state.submit.fieldErrors };
  for (const name of touched) delete fieldErrors[name];

  const unresolved = (result.remaining_missing ?? result.missing_fields ?? [])
    .filter((name) => form[name] === '' && (name !== 'child_ages' || (result.issues ?? []).some((i) => i.field === 'child_ages' && i.code !== 'MISSING_FIELD')));

  if (liveFillTimer) clearTimeout(liveFillTimer);
  set({
    form,
    submit: { ...state.submit, fieldErrors, message: null },
    naturalLanguage: { active: true, applied, skipped: [], unresolved },
    liveFill: { recentlyFilled: touched, previousForm, lastApplied: touched, lastAction: result.action ?? 'NEW_OR_ADD' },
  });
  liveFillTimer = setTimeout(clearRecentlyFilled, 2400);
  return { applied, cleared, reset: false };
}

/** Undo the most recent Talk-to-Fill update in one click. */
export function undoLiveFill() {
  const { liveFill, submit } = get();
  if (!liveFill.previousForm) return false;
  if (liveFillTimer) clearTimeout(liveFillTimer);
  liveFillTimer = null;
  set({
    form: { ...liveFill.previousForm },
    submit: { ...submit, fieldErrors: {}, message: null },
    liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [], lastAction: null },
  });
  return true;
}

/** A typed number as a number; anything else is sent as typed so the backend can explain it. */
function asNumber(text) {
  const s = String(text ?? '').trim();
  if (s === '') return null;
  const n = Number(s.replace(/[\s,₹]/g, ''));
  return Number.isFinite(n) ? n : s;
}

/** The request body for POST /api/packages. Converts types only - validation is the backend's. */
export function toRequestBody(form) {
  return {
    departure: form.departure || null,
    country: form.country || null,
    start_date: form.start_date || null,
    nights: asNumber(form.nights),
    adults: asNumber(form.adults),
    child_ages: String(form.child_ages)
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean)
      .map(asNumber),
    budget: asNumber(form.budget),
  };
}

let prefilledForm = null;

/** Keep a form with manual edits intact when the traveler opens another saved holiday. */
function prefillForm(request) {
  const { form } = get();
  if (!request || (form !== prefilledForm && Object.values(form).some((v) => v !== ''))) return;
  const text = (v) => (v === null || v === undefined ? '' : String(v));
  prefilledForm = {
    departure: text(request.departure),
    country: text(request.country),
    start_date: text(request.start_date),
    nights: text(request.nights),
    adults: text(request.adults),
    child_ages: Array.isArray(request.child_ages) ? request.child_ages.join(', ') : '',
    budget: text(request.budget),
  };
  set({ form: prefilledForm });
}

// ── Results ────────────────────────────────────────────────────────────────
function showResult(result, focus = true) {
  if (result.response?.package?.id) {
    const newSelection = ['OPTIONS', 'SEARCHING'].includes(get().result.status);
    activatePackage(result.response.package, newSelection);
  } else if (result.status === 'OPTIONS' || result.status === 'INFEASIBLE') {
    useDraftHoliday();
  }
  resultSeq += 1;
  alternativesSeq += 1;
  changeSeq += 1;
  delaySeq += 1;
  changeTrigger = null;
  delayTrigger = null;
  set((state) => ({
    result: { ...EMPTY_RESULT, ...result, focus: state.result.focus + (focus ? 1 : 0) },
    ...(result.status !== 'SEARCHING' && state.submit.status === 'loading' ? { submit: IDLE_SUBMIT } : {}),
    optionPick: CLOSED_PICK,
    change: CLOSED_CHANGE,
    delay: CLOSED_DELAY,
    exporting: { status: 'idle', name: null, error: null },
    alternatives: { status: 'idle', data: null, error: null },
    claraHighlight: { itemId: null, date: null, kind: null, label: null },
    itineraryRipple: null,
    // a different package: its attraction picks and open details no longer apply
    ...(state.result.packageId !== result.packageId
      ? { attractionSelection: [], attractionDetails: { open: false, attraction_id: null, item_id: null, date: null },
          hotelDetails: { open: false, hotel_id: null, stay_id: null } }
      : {}),
  }));
}

/**
 * Generate a holiday from the form. Ignored while a generation is already running.
 * @param {{ objective?: 'WITHIN_BUDGET' | 'MINIMUM_COST' }} [options]  MINIMUM_COST is used by the
 *   Price Landscape so the package matches the proven minimum it showed for the chosen date.
 */
export async function generatePackage({ objective } = {}) {
  if (get().submit.status === 'loading') return;
  const body = { ...toRequestBody(get().form), ...(objective ? { objective } : {}) };
  const previous = get().result;
  set({ submit: { status: 'loading', fieldErrors: {}, message: null } });
  // Keep the open URL's package ID until a search succeeds so browser Back can still leave it.
  showResult({ status: 'SEARCHING', packageId: previous.packageId, request: body });
  const mine = resultSeq;
  try {
    const response = await searchPackageOptions(body);
    if (mine !== resultSeq) return;
    set({ optionsBack: null });
    if (response.status === 'OPTIONS') {
      // nothing is saved yet: the traveler picks one first
      writePackageIdToUrl(null, 'push');
      showResult({ status: 'OPTIONS', packageId: null, response }, false);
      return response;
    }
    const packageId = response.package?.id ?? null;
    writePackageIdToUrl(packageId, 'push');
    showResult({ status: response.status, packageId, response }, false);
    // no trip, or no trip within budget: look for the nearest searches that do work
    if (response.status === 'INFEASIBLE' || response.status === 'OVER_BUDGET') loadAlternatives(body);
    return response;
  } catch (error) {
    if (mine !== resultSeq) return;
    showResult(previous, false); // keep what was open before the search
    if (error instanceof ApiError && error.status === 422 && error.body?.field_errors) {
      set({
        submit: { status: 'invalid', fieldErrors: error.body.field_errors, message: error.body.message },
      });
    } else {
      set({ submit: { status: 'error', fieldErrors: {}, message: error.message } });
    }
  }
}

// ── Pick your trip (Phase 8B) ───────────────────────────────────────────────
/** Refine the displayed search, even if the planner form has since changed. Keep cards on failure. */
export async function personalizePackageOptions(preferences, signal) {
  const { result, optionPick } = get();
  if (result.status !== 'OPTIONS' || optionPick.selectingId) return 'Please reopen your trip options.';
  const { request, objective } = result.response;
  const mine = resultSeq;
  try {
    const response = await searchPackageOptions({ ...request, objective, preferences }, { signal });
    if (signal?.aborted || mine !== resultSeq || get().optionPick.selectingId) return null;
    if (response.status !== 'OPTIONS') return 'Could not refresh these trips. Please search again.';
    set({ optionsBack: null });
    showResult({ status: 'OPTIONS', packageId: null, response }, false);
    return null;
  } catch (error) {
    if (signal?.aborted || mine !== resultSeq) return null;
    return error.message || 'Could not update your trips. Please try again.';
  }
}

/** Open (or with null, close) the read-only details of one option. Nothing is saved. */
export function previewPackageOption(optionId) {
  set((state) => ({ optionPick: { ...state.optionPick, previewId: optionId, error: null } }));
}

/**
 * Choose one option: the backend saves ONLY that one as a normal PLANNED package, and the usual
 * itinerary view opens for it. This sets the baseline for future edits. Ignored while another choice is being saved.
 */
export async function choosePackageOption(optionId, { acceptOverBudget = false } = {}) {
  const { result, optionPick } = get();
  if (result.status !== 'OPTIONS' || optionPick.selectingId) return;
  const searchId = result.response.search_id;
  const mine = resultSeq;
  set({ optionPick: { previewId: null, selectingId: optionId, error: null } });
  try {
    const response = await postSelectOption(searchId, optionId, { acceptOverBudget });
    if (mine !== resultSeq) return;
    const packageId = response.package?.id ?? null;
    const back = get().optionsBack;
    const chosen = back?.response?.search_id === searchId ? back.chosen : [];
    set({
      optionsBack: { response: result.response, chosen: packageId ? [...new Set([...chosen, packageId])] : chosen },
    });
    writePackageIdToUrl(packageId, 'push');
    showResult({ status: response.status, packageId, response });
  } catch (error) {
    if (mine !== resultSeq) return;
    const expired = error instanceof ApiError && (error.status === 404 || error.status === 410);
    set({
      optionPick: {
        previewId: null,
        selectingId: null,
        error: expired ? 'These options have expired. Search again to see fresh ones.' : error.message,
      },
    });
  }
}

// ── No trip possible: nearest searches that work ───────────────────────────
/** Ask the backend which one-field changes of this request do have a holiday. */
export async function loadAlternatives(body) {
  alternativesSeq += 1;
  const mine = alternativesSeq;
  const { objective: _ignored, ...trip } = body;
  set({ alternatives: { status: 'loading', data: null, error: null } });
  try {
    const data = await getTripAlternatives(trip);
    if (mine === alternativesSeq) set({ alternatives: { status: 'ready', data, error: null } });
  } catch (error) {
    if (mine === alternativesSeq) set({ alternatives: { status: 'error', data: null, error: error.message } });
  }
}

/** Run a suggested search: put its 7 fields in the form and plan it at its proven minimum price. */
export function searchAlternative(suggestion) {
  const r = suggestion?.request;
  if (!r) return;
  const text = (v) => (v === null || v === undefined ? '' : String(v));
  set({
    form: {
      departure: text(r.departure),
      country: text(r.country),
      start_date: text(r.start_date),
      nights: text(r.nights),
      adults: text(r.adults),
      child_ages: Array.isArray(r.child_ages) ? r.child_ages.join(', ') : '',
      budget: text(r.budget),
    },
  });
  return generatePackage({ objective: 'MINIMUM_COST' });
}

/** Leave the open package (it stays saved) and go back to an empty form and result for a new search. */
export function startNewSearch() {
  useDraftHoliday();
  writePackageIdToUrl(null, 'push');
  showResult(EMPTY_RESULT, false);
  set({
    form: EMPTY_FORM,
    naturalLanguage: { active: false, unresolved: [] },
    liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [], lastAction: null },
    submit: IDLE_SUBMIT,
    optionsBack: null,
    claraOpen: false,
    claraMessages: [],
  });
}

/** True when the open package was chosen from an options list that "Back to all options" can reopen. */
export function canGoBackToOptions(state) {
  const back = state.optionsBack;
  return Boolean(back && state.result.packageId && back.chosen.includes(state.result.packageId));
}

/**
 * Show the options list the open package was chosen from again. Nothing is deleted: the chosen
 * package stays saved, and choosing it again opens the same package (the backend reuses it).
 */
export function backToOptions() {
  const back = get().optionsBack;
  if (!back) return;
  writePackageIdToUrl(null, 'push');
  showResult({ status: 'OPTIONS', packageId: null, response: back.response });
}

/** Load a saved package by id (from the URL, the "open" box, or a retry). */
export async function loadPackage(packageId) {
  showResult({ status: 'LOADING', packageId }, false);
  const mine = resultSeq;
  try {
    const response = await getPackage(packageId);
    if (mine !== resultSeq) return;
    showResult({ status: response.status, packageId, response });
    prefillForm(response.package?.request);
    // Arrived from Sightseeing with a tour to add. Clear it from the address so a refresh does not ask again.
    const query = new URLSearchParams(window.location.search);
    if (query.has('focus')) {
      writePackageIdToUrl(packageId, 'replace');
      showInItinerary(query.get('focus'), 'In your holiday ·', true);
    } else if (query.has('tour')) {
      writePackageIdToUrl(packageId, 'replace');
      previewTour({ offer_id: query.get('tour'), destination: query.get('destination'), date: query.get('date'), review: query.has('review') });
    } else if (query.has('hotel')) {
      writePackageIdToUrl(packageId, 'replace');
      previewHotel({ hotel_id: query.get('hotel'), room_id: query.get('room'), destination: query.get('destination') });
    }
  } catch (error) {
    if (mine !== resultSeq) return;
    const notFound = error instanceof ApiError && error.status === 404;
    showResult({ status: notFound ? 'NOT_FOUND' : 'ERROR', packageId, error: error.message });
  }
}

/** Open a package id typed by the traveler. */
export function openPackage(packageId) {
  const id = String(packageId ?? '').trim();
  if (!id) return;
  writePackageIdToUrl(id, 'push');
  loadPackage(id);
}

/** Install the server's atomically saved G3 edit and invalidate every old route-dependent view. */
export function acceptCityPlan(response) {
  const pkg = response.package;
  if (!pkg || get().result.packageId !== pkg.id) return;
  const before = currentPackage();
  showResult({ status: response.status, packageId: pkg.id, response }, false);
  set({
    attractionSelection: [],
    attractionDetails: { open: false, attraction_id: null, item_id: null, date: null },
    hotelDetails: { open: false, hotel_id: null, stay_id: null },
    panel: null,
    change: { ...CLOSED_CHANGE, notice: `New route saved. Your holiday is now version ${pkg.version}.` },
  });
  queueItineraryRipple(before, pkg);
  writePackageIdToUrl(pkg.id, 'replace');
}

/** Retry whatever failed last: loading the open package. */
export function retryResult() {
  const { packageId } = get().result;
  if (packageId) loadPackage(packageId);
}

/** Download the open package's export file from the backend. */
export async function exportCurrentPackage() {
  const { result, exporting } = get();
  if (!result.packageId || exporting.status === 'loading') return;
  const mine = resultSeq;
  set({ exporting: { status: 'loading', name: null, error: null } });
  try {
    const { name } = await exportPackage(result.packageId);
    if (mine !== resultSeq) return;
    set({ exporting: { status: 'done', name, error: null } });
  } catch (error) {
    if (mine !== resultSeq) return;
    set({ exporting: { status: 'error', name: null, error: error.message } });
  }
}

// ── Package changes ────────────────────────────────────────────────────────
export const optionKey = (option) => `${option.catalog_id}|${option.room_id ?? ''}`;

function changeError(error) {
  const body = error.body ?? null;
  return {
    status: error instanceof ApiError ? error.status : 0,
    code: body?.error ?? null,
    message: error.message,
    details: [
      ...(body?.errors ?? []).map((item) => item.message),
      ...(body?.violations ?? []).map((item) => item.message),
    ].filter((text) => text && text !== error.message),
  };
}

function patchChange(patch) {
  set((state) => ({ change: { ...state.change, ...patch } }));
}

function currentPackage() {
  return get().result.response?.package ?? null;
}

/**
 * Open the change drawer for one part of the open package and load its valid options.
 * @param {{ kind: string, stay_id?: string, item_id?: string, date?: string, label?: string }} target
 * @param {HTMLElement | null} [trigger] the button to return focus to
 */
export async function openChange(target, trigger = null) {
  const { result } = get();
  if (!result.packageId || get().change.status === 'applying') return;
  changeSeq += 1;
  const mine = changeSeq;
  if (trigger) changeTrigger = trigger;
  set({ change: { ...CLOSED_CHANGE, status: 'loading', target } });
  try {
    const options = await getPackageOptions(result.packageId, target);
    if (mine !== changeSeq) return;
    patchChange({ status: 'options', options });
  } catch (error) {
    if (mine !== changeSeq) return;
    patchChange({ status: 'error', error: changeError(error) });
  }
}

async function runPreview(command, patch = {}) {
  const { result } = get();
  changeSeq += 1;
  const mine = changeSeq;
  patchChange({ ...patch, status: 'previewing', preview: null, command, error: null });
  try {
    const preview = await previewPackageChange(result.packageId, command);
    if (mine !== changeSeq) return;
    patchChange({ status: 'preview', preview });
  } catch (error) {
    if (mine !== changeSeq) return;
    patchChange({ status: 'error', error: changeError(error) });
  }
}

/** Choose an option: preview it with the package's current version. */
export function selectChangeOption(option) {
  const pkg = currentPackage();
  if (!pkg || option.current || !option.command) return;
  return runPreview({ ...option.command, base_version: pkg.version }, { selectedKey: optionKey(option), slot: '' });
}

/** Open "Change hotel" for a city with the room picked on the Hotels & stays page. The full list stays below it. */
export async function previewHotel({ hotel_id, room_id, destination }) {
  const pkg = currentPackage();
  const stay = pkg?.status === 'PLANNED' && pkg.days.flatMap((day) => day.events)
    .find((event) => event.kind === 'CHECK_IN' && event.city === destination);
  if (!stay) return;
  await openChange({ kind: 'hotel', stay_id: stay.item_id, label: `Change hotel: ${stay.name}` });
  const { change } = get();
  if (change.status !== 'options' || change.target.stay_id !== stay.item_id) return;
  const option = change.options.alternatives.find((o) => o.catalog_id === hotel_id && !o.current);
  const rate = option?.valid && option.details.supplier_offers?.find((o) => o.offer_id === room_id && !o.unavailable_reason);
  if (rate) return selectChangeOption({ ...option, room_id, command: { ...option.command, room_id } });
  patchChange({ target: { ...change.target, note: 'That room is not available for every night of your holiday. These hotels are.' } });
}

/** Choose a departure time of the selected intercity option. */
export function selectChangeSlot(option, slot) {
  const pkg = currentPackage();
  if (!pkg || !slot?.valid || !slot.command) return;
  return runPreview(
    { ...slot.command, base_version: pkg.version },
    { selectedKey: optionKey(option), slot: slot.pickup },
  );
}

/** Show the preview of a change the backend already worked out, such as a better supplier. */
export function previewCommand(command, label, trigger = null) {
  const pkg = currentPackage();
  if (pkg?.status !== 'PLANNED' || get().change.status === 'applying') return;
  if (trigger) changeTrigger = trigger;
  return runPreview({ ...command, base_version: pkg.version }, { ...CLOSED_CHANGE, target: { kind: 'command', label } });
}

/** Remove an attraction: show the preview (and refund) first; the traveler confirms with Apply. */
export function previewRemoveAttraction(itemId, trigger = null, label = 'Remove attraction') {
  const pkg = currentPackage();
  if (!pkg || get().change.status === 'applying') return;
  if (trigger) changeTrigger = trigger;
  const target = { kind: 'remove_attraction', item_id: itemId, label };
  return runPreview({ kind: 'REMOVE_ATTRACTION', item_id: itemId, base_version: pkg.version }, {
    ...CLOSED_CHANGE,
    target,
  });
}

// ── Multi-attraction selection (one preview / one apply for the whole set) ─────
const MAX_SELECTION = 8;

/** Invalidate the old quote and any in-flight preview when the ticket choice changes. */
export function clearAttractionPreview() {
  const { change } = get();
  if (change.target?.kind !== 'attraction' || !change.options ||
      !['preview', 'previewing', 'error'].includes(change.status)) return;
  changeSeq += 1;
  patchChange({ status: 'options', preview: null, command: null, selectedKey: null, error: null });
}

/** Tick / untick an attraction. The supplier label is for display only. */
export function toggleAttractionSelection(entry) {
  clearAttractionPreview();
  set((state) => {
    const has = state.attractionSelection.some((e) => e.attraction_id === entry.attraction_id);
    if (has) return { attractionSelection: state.attractionSelection.filter((e) => e.attraction_id !== entry.attraction_id) };
    if (state.attractionSelection.length >= MAX_SELECTION) return {};
    return { attractionSelection: [...state.attractionSelection, { preferred_start: null, ...entry }] };
  });
}

/** Change the day or preferred start ('HH:MM' or null = let the planner decide) of a ticked attraction. */
export function updateAttractionSelection(attractionId, patch) {
  clearAttractionPreview();
  set((state) => ({
    attractionSelection: state.attractionSelection.map((e) => (e.attraction_id === attractionId ? { ...e, ...patch } : e)),
  }));
}

export function clearAttractionSelection() {
  clearAttractionPreview();
  set({ attractionSelection: [] });
}

/** Preview adding every ticked attraction at once (nothing is saved until Apply). */
export function previewSelectedAttractions(trigger = null, label = null) {
  const pkg = currentPackage();
  const selection = get().attractionSelection;
  if (!pkg || !selection.length || get().change.status === 'applying') return;
  if (trigger) changeTrigger = trigger;
  const n = selection.length;
  const target = { kind: 'attractions', label: label ?? `Add ${n} attraction${n === 1 ? '' : 's'}` };
  const additions = selection.map(({ attraction_id, date, preferred_start, offer_id }) => ({
    attraction_id,
    date,
    ...(offer_id ? { offer_id } : {}),
    ...(preferred_start ? { preferred_start } : {}),
  }));
  return runPreview({ kind: 'ADD_ATTRACTIONS', additions, base_version: pkg.version }, { ...CLOSED_CHANGE, target });
}

/**
 * Add one supplier tour to the open holiday. A tour that fits the day the traveler chose is saved straight away and
 * lit up on the itinerary. It asks first when that would be a surprise: another day, other visits that move, over budget,
 * a sight already planned, or a day whose price was not on screen (`review`).
 */
export async function previewTour({ offer_id, destination, date, review }, trigger = null) {
  const pkg = currentPackage();
  if (pkg?.status !== 'PLANNED' || get().change.status === 'applying') return;
  changeSeq += 1;
  const mine = changeSeq;
  if (trigger) changeTrigger = trigger;
  const { packageId } = get().result;
  const target = { kind: 'attractions', label: 'Add this tour' };
  set({ change: { ...CLOSED_CHANGE, notice: 'Adding your tour…' } });
  const visits = (day) => day.events.filter((event) => event.kind === 'ATTRACTION').length;
  const others = pkg.days.filter((day) => day.city === destination && day.date !== date)
    .sort((a, b) => visits(a) - visits(b)).map((day) => day.date);
  const days = date ? [date, ...others] : others;
  let message = 'This tour is not available on that date.';
  let dayIsFull = false;
  const dayNumber = (day) => pkg.days.findIndex((d) => d.date === day) + 1;
  const adding = (attraction_id, day) => ({ kind: 'ADD_ATTRACTIONS', additions: [{ attraction_id, date: day, offer_id }], base_version: pkg.version });
  try {
    for (const day of days) {
      const { alternatives } = await getPackageOptions(packageId, { kind: 'attraction', date: day });
      if (mine !== changeSeq) return;
      const option = alternatives.find((o) => o.details?.supplier_offers?.some((offer) => offer.offer_id === offer_id));
      const offer = option?.details.supplier_offers.find((row) => row.offer_id === offer_id);
      if (offer && !offer.unavailable_reason) {
        const attraction_id = option.catalog_id;
        const command = adding(attraction_id, day);
        const preview = await previewPackageChange(packageId, command);
        if (mine !== changeSeq) return;
        const moved = date && day !== date;
        const planned = pkg.days.some((d) => d.events.some((event) => event.catalog_id === attraction_id));
        if (moved || planned || review || preview.automatic_repairs?.length || !preview.valid || preview.over_budget_inr > 0) {
          target.label = `Add ${option.name} to Day ${dayNumber(day)}`;
          if (moved) {
            Object.assign(target, { label: `Not possible on ${dayNumber(date) ? `Day ${dayNumber(date)}` : formatDate(date)}. Add it to Day ${dayNumber(day)}?`,
              note: message, apply: `Add to Day ${dayNumber(day)}` });
          }
          set({
            attractionSelection: [{ attraction_id, name: option.name, date: day, preferred_start: null, offer_id, supplier: offer.supplier }],
            change: { ...CLOSED_CHANGE, status: 'preview', target, command, preview },
          });
          return;
        }
        const response = await applyPackageChange(packageId, { ...command, preview_token: preview.preview_token });
        commitClaraPackageResponse(response, `${option.name} is in your holiday.`);
        showInItinerary(offer_id, 'Added to');
        return;
      }
      if (day === date && offer) {
        // The preview names the visits in the way. The list only says that the tour does not fit.
        const refused = await previewPackageChange(packageId, adding(option.catalog_id, day)).catch(() => null);
        if (mine !== changeSeq) return;
        message = refused?.violations?.[0]?.message ?? offer.unavailable_reason;
        dayIsFull = refused?.violations?.[0]?.rule === 'R-ATT-8';
      }
    }
    if (date && others.length) message += ` No other day in ${destination} works either.`;
    if (dayIsFull) {
      target.seeDay = { date, number: dayNumber(date) };
      message += ` Take a visit off Day ${dayNumber(date)} to make room, or choose another tour.`;
    }
    set({ change: { ...CLOSED_CHANGE, status: 'error', target, error: { status: 0, code: null, message, details: [] } } });
  } catch (error) {
    if (mine === changeSeq) set({ change: { ...CLOSED_CHANGE, status: 'error', target, error: changeError(error) } });
  }
}

/** Preview removing several planned visits at once. `itemIds` = ['visit:<id>', ...]. */
export function previewRemoveAttractions(itemIds, trigger = null) {
  const pkg = currentPackage();
  if (!pkg || !itemIds?.length || get().change.status === 'applying') return;
  if (trigger) changeTrigger = trigger;
  const n = itemIds.length;
  const target = { kind: 'remove_attractions', item_ids: itemIds, label: `Remove ${n} attraction${n === 1 ? '' : 's'}` };
  return runPreview({ kind: 'REMOVE_ATTRACTIONS', item_ids: itemIds, base_version: pkg.version }, { ...CLOSED_CHANGE, target });
}

// ── Attraction details ─────────────────────────────────────────────────────
/** Open the detail drawer. `item_id` is the planned visit ('visit:<id>') or null; `date` the day context. */
export function openAttractionDetails({ attraction_id, item_id = null, date = null, offer = null, addable = true }) {
  set({ attractionDetails: { open: true, attraction_id, item_id, date, offer, addable } });
}

export function closeAttractionDetails() {
  set((state) => ({ attractionDetails: { ...state.attractionDetails, open: false } }));
}

/** Open the read-only hotel drawer (photo, facts, rooms, map link) for one catalog hotel. */
export function openHotelDetails({ hotel_id, stay_id = null }) {
  set({ hotelDetails: { open: true, hotel_id, stay_id } });
}

export function closeHotelDetails() {
  set((state) => ({ hotelDetails: { ...state.hotelDetails, open: false } }));
}

// ── Top-level overlays (navigation) ────────────────────────────────────────
/** @param {'landscape' | 'saved' | 'lookup'} name */
export function openPanel(name) {
  set({ panel: name });
}

export function closePanel() {
  set({ panel: null });
}

export function refreshSavedTrips() {
  set((state) => ({ savedTripsRevision: state.savedTripsRevision + 1 }));
}

/** Re-run the last preview (after "preview outdated"). */
export function repreviewChange() {
  const { command, target } = get().change;
  if (!command) return;
  const { base_version: _stale, ...rest } = command;
  const pkg = currentPackage();
  if (pkg) runPreview({ ...rest, base_version: pkg.version }, { target });
}

/** Save the previewed change. Sends the preview's token; the backend recomputes and re-checks it. */
export async function applyChange() {
  const { change, result } = get();
  if (change.status !== 'preview' || !change.preview?.valid || !change.preview.preview_token) return;
  changeSeq += 1;
  const mine = changeSeq;
  patchChange({ status: 'applying', error: null });
  try {
    const response = await applyPackageChange(result.packageId, {
      ...change.command,
      preview_token: change.preview.preview_token,
    });
    if (mine !== changeSeq) return;
    delaySeq += 1;
    delayTrigger = null;
    const notice = `Saved. Your holiday is now version ${response.package?.version ?? response.change?.version}.`;
    const addedBatch = change.command?.kind === 'ADD_ATTRACTIONS';
    if (response.package) activatePackage(response.package);
    set((state) => ({
      result: { ...EMPTY_RESULT, ...state.result, status: response.status ?? 'FOUND', response },
      change: { ...CLOSED_CHANGE, notice },
      delay: CLOSED_DELAY,
      ...(addedBatch ? { attractionSelection: [] } : {}),
    }));
    queueItineraryRipple(result.response?.package, response.package, change.target?.stay_id ?? change.target?.item_id);
    if (addedBatch) {
      const { attraction_id, date } = change.command.additions[0];
      const added = response.package?.days.find((day) => day.date === date)?.events.find((event) => event.catalog_id === attraction_id);
      showInItinerary(added?.item_id, 'Added to');
    }
    writePackageIdToUrl(result.packageId, 'replace');
    restoreFocus();
  } catch (error) {
    if (mine !== changeSeq) return;
    patchChange({ status: 'error', error: changeError(error) });
  }
}

/** Close the drawer without saving. Ignored while a change is being saved. */
export function closeChange() {
  if (get().change.status === 'applying') return;
  changeSeq += 1;
  set({ change: CLOSED_CHANGE });
  restoreFocus();
}

/** After a version conflict: fetch the latest saved package, then reopen the same change. */
export async function reloadLatest() {
  const { result, change } = get();
  if (!result.packageId || !change.target) return;
  const { target } = change;
  const mine = ++changeSeq;
  patchChange({ status: 'loading', error: null, preview: null, command: null });
  try {
    const response = await getPackage(result.packageId);
    if (mine !== changeSeq) return;
    delaySeq += 1;
    delayTrigger = null;
    set((state) => ({ result: { ...state.result, status: response.status, response, error: null }, delay: CLOSED_DELAY }));
  } catch (error) {
    if (mine !== changeSeq) return;
    patchChange({ status: 'error', error: changeError(error) });
    return;
  }
  // Re-run the same preview against the latest version (batch selections stay in the store).
  if (target.kind === 'remove_attraction') previewRemoveAttraction(target.item_id, null, target.label);
  else if (target.kind === 'attractions') previewSelectedAttractions(null);
  else if (target.kind === 'remove_attractions') previewRemoveAttractions(target.item_ids, null);
  else openChange(target);
}

export function dismissChangeNotice() {
  patchChange({ notice: null });
}

function restoreFocus() {
  const trigger = changeTrigger;
  changeTrigger = null;
  setTimeout(() => {
    const el = trigger?.isConnected ? trigger : document.getElementById('days-title');
    if (el && !el.matches('button')) el.setAttribute('tabindex', '-1');
    el?.focus();
  }, 0);
}

// ── Delay rescue (simulated arrival delays) ────────────────────────────────
// Every outcome, price and time here is the backend's. A proposal is only ever shown in the
// panel: the itinerary on the page changes solely after the traveler saves it.
const VERSION_NOTICE =
  'Your holiday changed while this check was running, so its results were discarded. The latest saved version is shown below.';

const isVersionConflict = (error) =>
  error instanceof ApiError &&
  error.status === 409 &&
  ['PACKAGE_VERSION_CONFLICT', 'PREVIEW_OUTDATED'].includes(error.body?.error);

const delayError = (error) => ({ code: error.body?.error ?? null, message: error.message });

function patchDelay(patch) {
  set((state) => ({ delay: { ...state.delay, ...patch } }));
}

/** Re-read the saved package into the page (no reload). Used after a version conflict. */
async function refreshPackage(packageId, mine) {
  try {
    const response = await getPackage(packageId);
    if (mine !== delaySeq) return;
    set((state) => ({ result: { ...state.result, status: response.status, response, error: null } }));
  } catch {
    // The conflict notice still applies; the next open of the panel loads again.
  }
}

async function enterVersionConflict(packageId, mine) {
  patchDelay({ status: 'version_conflict', batch: null, error: null, message: VERSION_NOTICE });
  await refreshPackage(packageId, mine);
}

/** Request the four scenarios for one package version. */
async function loadDelayBatch(packageId, baseVersion) {
  delaySeq += 1;
  const mine = delaySeq;
  patchDelay({ status: 'loading', batch: null, error: null, message: null });
  try {
    const batch = await getDelayScenarios(packageId, baseVersion);
    if (mine !== delaySeq) return;
    patchDelay({ status: 'ready', batch });
  } catch (error) {
    if (mine !== delaySeq) return;
    if (isVersionConflict(error)) await enterVersionConflict(packageId, mine);
    else patchDelay({ status: 'error', batch: null, error: delayError(error) });
  }
}

/**
 * Open the delay panel for the open package. The batch is requested once per package version;
 * reopening for the same version reuses it.
 * @param {HTMLElement | null} [trigger] the button to return focus to
 */
export function openDelayRescue(trigger = null) {
  const { result, delay } = get();
  const pkg = currentPackage();
  if (!result.packageId || !pkg || delay.status === 'applying' || delay.status === 'loading') return;
  if (trigger) delayTrigger = trigger;
  const { batch } = delay;
  if (batch && batch.package_id === result.packageId && batch.base_version === pkg.version) {
    patchDelay({ status: 'ready', error: null, message: null });
    return;
  }
  loadDelayBatch(result.packageId, pkg.version);
}

/** Retry after a failed load or save. */
export function retryDelayRescue() {
  const { result, delay } = get();
  const pkg = currentPackage();
  if (result.packageId && pkg && delay.status !== 'applying') loadDelayBatch(result.packageId, pkg.version);
}

/** Choose a delay length: switching only changes what is displayed, never requests. */
export function selectDelay(minutes) {
  if (!DELAY_LEVELS.includes(minutes) || get().delay.status === 'applying') return;
  patchDelay({ selected: minutes });
}

function restoreDelayFocus() {
  const trigger = delayTrigger;
  delayTrigger = null;
  setTimeout(() => {
    const el = trigger?.isConnected ? trigger : document.getElementById('days-title');
    if (el && !el.matches('button')) el.setAttribute('tabindex', '-1');
    el?.focus();
  }, 0);
}

/** Close the panel. The batch is kept for this version. Ignored while a repair is being saved. */
export function closeDelayRescue() {
  if (get().delay.status === 'applying') return;
  delaySeq += 1;
  patchDelay({ status: 'idle', error: null, message: null });
  restoreDelayFocus();
}

/**
 * Save the selected delay's repair. A fresh single preview issues the token the save presents;
 * the backend re-checks everything. On success the saved package replaces the page's package.
 */
export async function applyDelayRescue() {
  const { delay, result } = get();
  const scenario = delay.batch?.scenarios.find((s) => s.delay_minutes === delay.selected);
  if (delay.status !== 'ready' || !scenario?.can_apply) return;
  delaySeq += 1;
  const mine = delaySeq;
  const command = { kind: 'ARRIVAL_DELAY', delay_minutes: delay.selected, base_version: delay.batch.base_version };
  patchDelay({ status: 'applying', error: null });
  try {
    const preview = await previewPackageChange(result.packageId, command);
    if (mine !== delaySeq) return;
    if (!preview.can_apply || !preview.preview_token) {
      patchDelay({
        status: 'error',
        error: { code: null, message: preview.apply_blocked_reason ?? 'This repair cannot be saved.' },
      });
      return;
    }
    const response = await applyPackageChange(result.packageId, {
      ...command,
      preview_token: preview.preview_token,
    });
    if (mine !== delaySeq) return;
    changeSeq += 1;
    changeTrigger = null;
    const version = response.package?.version ?? response.change?.version;
    const notice = `Saved. Your holiday is now version ${version}, repaired for a +${command.delay_minutes / 60} h arrival delay.`;
    set((state) => ({
      result: { ...state.result, status: response.status ?? 'FOUND', response, error: null },
      delay: { ...CLOSED_DELAY, selected: state.delay.selected },
      change: { ...CLOSED_CHANGE, notice },
    }));
    queueItineraryRipple(result.response?.package, response.package);
    restoreDelayFocus();
  } catch (error) {
    if (mine !== delaySeq) return;
    if (isVersionConflict(error)) await enterVersionConflict(result.packageId, mine);
    else patchDelay({ status: 'error', error: delayError(error) });
  }
}


// ── Clara live itinerary spotlight & authoritative response commit ──────────
export function setClaraOpen(open) {
  set({ claraOpen: open });
}

/** `extra` holds what a reply shows under its words: `rows` of facts and one `link`. */
export function addClaraMessage(from, text, extra = {}) {
  set((state) => ({ claraMessages: [...state.claraMessages, { from, text, ...extra }] }));
}

let claraHighlightTimer = null;

/** Spotlight a specific timeline event or day while Clara inspects or updates it live. */
export function setClaraHighlight({ itemId = null, date = null, kind = 'inspecting', label = null, instant = false, autoClearMs = 0 } = {}) {
  if (claraHighlightTimer) clearTimeout(claraHighlightTimer);
  claraHighlightTimer = null;
  set({ claraHighlight: { itemId, date, kind, label, instant } });
  if (autoClearMs > 0) {
    claraHighlightTimer = setTimeout(() => {
      claraHighlightTimer = null;
      set({ claraHighlight: { itemId: null, date: null, kind: null, label: null } });
    }, autoClearMs);
  }
}

export function clearClaraHighlight() {
  if (claraHighlightTimer) clearTimeout(claraHighlightTimer);
  claraHighlightTimer = null;
  set({ claraHighlight: { itemId: null, date: null, kind: null, label: null } });
}

const ARRIVAL_MS = 8000; // matches the clara-arrived animation; the scroll there takes up to 3 s of it

/** Scroll to one visit or day of the open holiday and light it up. `focus`: an offer id, an item id or a date. */
export function showInItinerary(focus, verb, instant = false) {
  const days = currentPackage()?.days ?? [];
  const holds = (event) => event.item_id === focus || event.display_details?.supplier_offer?.offer_id === focus;
  const day = focus && days.find((d) => d.date === focus || d.events.some(holds));
  if (!day) return;
  const itemId = day.date === focus ? null : day.events.find(holds).item_id;
  setClaraHighlight({ itemId, date: day.date, kind: 'arrived', label: `${verb} Day ${day.day_number}`, instant, autoClearMs: ARRIVAL_MS });
}

// ── Ripple: show what a saved change touched ───────────────────────────────
const RIPPLE_MS = 4000;
let rippleSeq = 0;
let rippleTimer = null;

/** Queue a visible change to the open itinerary. ItineraryRipple starts it. */
function queueItineraryRipple(before, after, focusItemId = null) {
  clearTimeout(rippleTimer);
  const changes = itineraryChanges(before, after, focusItemId);
  set({ itineraryRipple: changes && { id: ++rippleSeq, started: false, ...changes } });
}

/** The page has scrolled to the change: light the rows up, then clear the ripple. */
export function startItineraryRipple(id) {
  if (get().itineraryRipple?.id !== id) return;
  set((state) => ({ itineraryRipple: { ...state.itineraryRipple, started: true } }));
  clearTimeout(rippleTimer);
  rippleTimer = setTimeout(() => {
    if (get().itineraryRipple?.id === id) set({ itineraryRipple: null });
  }, RIPPLE_MS);
}

/** Commit an authoritative backend `applyPackageChange` response executed by Clara. */
export function commitClaraPackageResponse(response, notice, focusItemId = null) {
  const { result } = get();
  if (!result.packageId || !response?.package) return;
  activatePackage(response.package);
  changeSeq += 1;
  delaySeq += 1;
  delayTrigger = null;
  set((state) => ({
    result: { ...EMPTY_RESULT, ...state.result, status: response.status ?? 'FOUND', response },
    change: { ...CLOSED_CHANGE, notice: notice || `Saved. Your holiday is now version ${response.package.version}.` },
    delay: CLOSED_DELAY,
  }));
  queueItineraryRipple(result.response?.package, response.package, focusItemId);
  writePackageIdToUrl(result.packageId, 'replace');
}
