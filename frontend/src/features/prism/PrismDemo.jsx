import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useStore } from '../../state/store.js';
import DateField from '../DateField.jsx';
import { formatLocalDateTime, humanize, plural, scrollToPlanner } from '../format.js';
import { PlanChoices, PlanView, Reasons } from './PrismPlan.jsx';
const PrismVoiceFill = lazy(() => import('./PrismVoiceFill.jsx'));
const TravelDnaPanel = lazy(() => import('./TravelDnaPanel.jsx'));
const ContentEnrichmentModal = lazy(() => import('./ContentEnrichmentModal.jsx'));
const PrismDrawer = lazy(() => import('./PrismDrawer.jsx'));
const WhatIfModal = lazy(() => import('./WhatIfModal.jsx'));
import { groundOnly, visitNote } from './prismFormat.js';
import {
  applyPrismLiveFill,
  applyTravelDnaPreset,
  discoverPrism,
  dismissRipple,
  loadTravelerProfiles,
  openWhatIfSimulator,
  prismStore,
  resetPrism,
  setPrismField,
  stopPrismRequests,
  undoPrismLiveFill,
  VERIFIED_AMENITY_OPTIONS,
} from './prismState.js';
import './Prism.css';
import { RippleWave } from './RippleMotion.jsx';

function StayCheck({ check }) {
  if (!check) return null;
  const supplier = check.source === 'live' || check.source === 'cached';
  return (
    <p className="results__muted" role="status">
      {supplier ? (
        <>
          {check.source === 'live' ? 'TBO staging checked' : 'Cached TBO staging search'}
          {check.checkedAt && <> · <time dateTime={check.checkedAt}>{formatLocalDateTime(check.checkedAt)}</time></>}
          {' · '}Checked up to 10 hotels for Indian guests. Plans can also use local offers.
        </>
      ) : 'Using the local catalogue. No fresh TBO rates were confirmed for this search.'}
    </p>
  );
}

const interests = [
  'nature', 'culture', 'relaxation', 'adventure', 'food',
  'history', 'shopping', 'nightlife', 'family', 'architecture', 'wellness',
];
const paces = ['relaxed', 'balanced', 'active'];
const qualityLevels = [
  { value: 0, label: 'Any quality' },
  { value: 3, label: '3★+ (Balanced)' },
  { value: 4, label: '4★+ (Upscale)' },
  { value: 4.5, label: '4.5★+ (Luxury)' },
];

function dateWindowNote(range) {
  const parts = [`Plannable dates: ${range.min_date} to ${range.max_date}.`];
  const sample = range.sample_calendar;
  if (sample?.min_date && sample?.max_date) {
    parts.push(`Sample prices outside ${sample.min_date} to ${sample.max_date} are projected from that calendar (same weekday).`);
  }
  if (range.supplier_quote_dates) parts.push('Live supplier rates apply only to the dates they were quoted for.');
  return parts.join(' ');
}

function Field({ name, label, modifier = name, justFilled = false, children }) {
  const id = `prism-${name}`;
  return (
    <div className={`field field--${modifier}${justFilled ? ' field--just-filled' : ''}`}>
      <label className="field__label" htmlFor={id}>{label}</label>
      {children({ className: 'field__control', id, name })}
    </div>
  );
}

function amenityLabel(code) {
  return VERIFIED_AMENITY_OPTIONS.find(({ value }) => value === code)?.label ?? humanize(code);
}

function RequiredAmenities({ selected = [], disabled, justFilled }) {
  // Include codes from saved searches and legacy links so every requirement can be removed.
  const options = new Set([...VERIFIED_AMENITY_OPTIONS.map(({ value }) => value), ...selected]);
  return (
    <details className={`prism-details prism-amenities${justFilled ? ' prism-just-filled' : ''}`}>
      <summary>Required hotel amenities · {selected.length ? selected.map(amenityLabel).join(', ') : 'Any'}</summary>
      <fieldset disabled={disabled}>
        <legend className="attraction-details__meta">Hotels must verify every selected amenity. Room inclusions may vary.</legend>
        <div className="prism-checks">
          {[...options].map((code) => (
            <label key={code}>
              <input
                type="checkbox"
                checked={selected.includes(code)}
                onChange={(event) => setPrismField('required_amenities', event.target.checked
                  ? [...selected, code]
                  : selected.filter((item) => item !== code))}
              />
              {amenityLabel(code)}
            </label>
          ))}
        </div>
      </fieldset>
    </details>
  );
}

export function PrismSearch() {
  const form = useStore(prismStore, (state) => state.form);
  const selectedDna = useStore(prismStore, (state) => state.selectedDnaId);
  const availableDestinations = useStore(prismStore, (state) => state.availableDestinations);
  const travelerProfiles = useStore(prismStore, (state) => state.travelerProfiles);
  const supportedDateRange = useStore(prismStore, (state) => state.supportedDateRange);
  const search = useStore(prismStore, (state) => state.search);
  const liveFill = useStore(prismStore, (state) => state.liveFill);
  const loading = search.status === 'loading';
  const recentlyFilled = liveFill?.recentlyFilled ?? [];
  const [handoff] = useState(() => new URLSearchParams(window.location.search));

  useEffect(() => {
    loadTravelerProfiles();
  }, []);
  const destination = form.destination || 'Bali';
  const destinations = availableDestinations?.includes(destination)
    ? availableDestinations
    : [destination, ...(availableDestinations ?? [])];
  const dateOutOfRange = Boolean(
    supportedDateRange?.min_date && supportedDateRange?.max_date && form.start_date
    && (form.start_date < supportedDateRange.min_date || form.start_date > supportedDateRange.max_date),
  );
  const bind = (name) => ({
    value: form[name],
    disabled: loading,
    onChange: (event) => setPrismField(name, event.target.value),
  });

  function toggleInterest(interest) {
    setPrismField('interests', form.interests.includes(interest)
      ? form.interests.filter((item) => item !== interest)
      : [...form.interests, interest]);
  }

  return (
    <form
      className="planner prism-search"
      id="planner"
      aria-labelledby="planner-title"
      aria-busy={loading}
      onSubmit={(event) => {
        event.preventDefault();
        discoverPrism();
      }}
    >
      <div className="planner__head">
        <div>
          <h2 className="planner__title" id="planner-title">Plan a {destination} holiday</h2>
          <p className="results__muted">{groundOnly}</p>
        </div>
        <button
          type="button"
          className="btn btn--small"
          title="Restore the default Bali search and keep your saved trips"
          onClick={() => resetPrism(true)}
        >
          Reset search
        </button>
      </div>

      <Suspense fallback={null}>
        <PrismVoiceFill
          form={form}
          availableDestinations={destinations}
          supportedDateRange={supportedDateRange}
          recentlyFilled={recentlyFilled}
          canUndo={Boolean(liveFill?.previousForm)}
          disabled={loading}
          autoRunText={handoff.get('ask') || ''}
          autoRunVoice={handoff.get('voice') === '1'}
          onLiveFill={applyPrismLiveFill}
          onUndo={undoPrismLiveFill}
          onPickCandidate={(field, value) => setPrismField(field, value)}
        />
      </Suspense>

      <div className="planner__fields prism-fields">
        <Field name="destination" label="Destination" justFilled={recentlyFilled.includes('destination')}>
          {(props) => (
            <select {...props} {...bind('destination')}>
              {destinations.map((dest) => <option value={dest} key={dest}>{dest}</option>)}
            </select>
          )}
        </Field>
        <Field name="start_date" label="First day" justFilled={recentlyFilled.includes('start_date')}>
          {(props) => (
            <DateField
              {...props}
              value={form.start_date}
              min={supportedDateRange?.min_date}
              max={supportedDateRange?.max_date}
              onChange={(value) => setPrismField('start_date', value)}
              disabled={loading}
            />
          )}
        </Field>
        <Field name="days" modifier="nights" label="Days" justFilled={recentlyFilled.includes('days')}>
          {(props) => <input {...props} {...bind('days')} type="number" min="3" max="7" required />}
        </Field>
        <Field name="adults" label="Adults" justFilled={recentlyFilled.includes('adults')}>
          {(props) => <input {...props} {...bind('adults')} type="number" min="1" max="4" required />}
        </Field>
        <Field name="budget" label="Trip budget (₹)" justFilled={recentlyFilled.includes('budget')}>
          {(props) => <input {...props} {...bind('budget')} type="number" inputMode="numeric" min="1000" max="10000000" required />}
        </Field>
        <Field name="pace" label="Pace" justFilled={recentlyFilled.includes('pace')}>
          {(props) => (
            <select {...props} {...bind('pace')}>
              {paces.map((pace) => <option value={pace} key={pace}>{humanize(pace)}</option>)}
            </select>
          )}
        </Field>
        <Field name="min_quality" label="Hotel quality" justFilled={recentlyFilled.includes('min_quality')}>
          {(props) => (
            <select
              {...props}
              value={String(form.min_quality ?? 3)}
              disabled={loading}
              onChange={(event) => setPrismField('min_quality', Number(event.target.value))}
            >
              {qualityLevels.map((q) => <option value={String(q.value)} key={q.value}>{q.label}</option>)}
            </select>
          )}
        </Field>
        <Field name="travel_dna" label="Travel DNA">
          {(props) => {
            const allPresets = [{ id: '', label: 'Custom preferences' }, ...(travelerProfiles ?? [])];
            return (
              <select
                {...props}
                value={selectedDna}
                disabled={loading}
                onChange={(event) => {
                  const nextId = event.target.value;
                  const preset = allPresets.find((p) => p.id === nextId);
                  applyTravelDnaPreset(preset && preset.id ? preset : null);
                }}
              >
                {allPresets.map((p) => <option value={p.id} key={p.id || 'custom'}>{p.label}</option>)}
              </select>
            );
          }}
        </Field>
      </div>
      <div className="prism-preferences">
        <fieldset disabled={loading} className={recentlyFilled.includes('interests') ? 'prism-just-filled' : undefined}>
          <legend className="field__label">Interests</legend>
          <div className="prism-checks">
            {interests.map((interest) => (
              <label key={interest}>
                <input type="checkbox" checked={form.interests.includes(interest)} onChange={() => toggleInterest(interest)} />
                {humanize(interest)}
              </label>
            ))}
          </div>
        </fieldset>
        <RequiredAmenities
          selected={form.required_amenities}
          disabled={loading}
          justFilled={recentlyFilled.includes('amenities')}
        />
        <label className={`prism-checks${recentlyFilled.includes('flexible_cancellation') ? ' prism-just-filled' : ''}`}>
          <input
            type="checkbox"
            disabled={loading}
            checked={form.flexible_cancellation}
            onChange={(event) => setPrismField('flexible_cancellation', event.target.checked)}
          />
          Prefer flexible cancellation
        </label>
        <button type="submit" className="btn btn--primary planner__submit" disabled={loading}>
          {loading ? 'Finding plans…' : `Find ${destination} holidays`}
        </button>
      </div>
      <Suspense fallback={null}>
        <TravelDnaPanel disabled={loading} />
      </Suspense>
      {supportedDateRange?.min_date && supportedDateRange?.max_date && (
        <p className={dateOutOfRange ? 'prism-error' : 'attraction-details__meta'} style={{ marginTop: '0.5rem' }} role={dateOutOfRange ? 'alert' : undefined}>
          {dateOutOfRange
            ? `Selected date (${form.start_date}) is outside the plannable window (${supportedDateRange.min_date} to ${supportedDateRange.max_date}). Offers will show unavailable.`
            : dateWindowNote(supportedDateRange)}
        </p>
      )}
    </form>
  );
}

export function PrismResults() {
  const search = useStore(prismStore, (state) => state.search);
  const discovery = useStore(prismStore, (state) => state.discovery);
  const plan = useStore(prismStore, (state) => state.plan);
  const notice = useStore(prismStore, (state) => state.notice);
  const focus = useStore(prismStore, (state) => state.focus);
  const motion = useStore(prismStore, (state) => state.motion);
  const impactSummary = useStore(prismStore, (state) => state.impactSummary);
  const whatIfOpen = useStore(prismStore, (state) => state.whatIf?.open);
  const contentOpen = useStore(prismStore, (state) => state.contentModal?.open);
  const [drawer, setDrawer] = useState(null);
  const [whatIfOpener, setWhatIfOpener] = useState(null);
  const [contentOpener, setContentOpener] = useState(null);
  const results = useRef(null);
  const handledFocus = useRef(focus);
  const handledVisit = useRef(null);
  const visit = search.sightseeing;
  const attraction = visit && discovery?.experience_groups?.find((group) => group.id === visit.groupId);
  const included = visit?.offerId && plan?.selection.experience_offer_ids.includes(visit.offerId);

  useEffect(() => {
    resetPrism();
    return stopPrismRequests;
  }, []);

  useEffect(() => {
    if (focus === handledFocus.current) return;
    handledFocus.current = focus;
    results.current?.focus({ preventScroll: true });
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    results.current?.scrollIntoView?.({ behavior: reduced ? 'instant' : 'smooth', block: 'start' });
  }, [focus]);

  const closeDrawer = useCallback(() => {
    dismissRipple();
    setDrawer(null);
  }, []);

  useEffect(() => {
    if (!plan && drawer) closeDrawer();
  }, [plan, drawer, closeDrawer]);

  useEffect(() => {
    if (!visit || !plan || handledVisit.current === visit) return;
    handledVisit.current = visit;
    if (attraction && !included) {
      setDrawer({ kind: 'experience', groupId: attraction.id, visit });
    }
  }, [visit, plan, attraction, included]);

  function openDrawer(event, kind, groupId, replaceOfferId) {
    setDrawer({ kind, groupId, replaceOfferId, opener: event.currentTarget });
  }

  if (search.status === 'idle') return null;
  const loading = search.status === 'loading';
  const resultDestination = discovery?.preferences?.destination || search.destination || 'Bali';
  const emptyTitle = discovery?.status === 'SEARCH_INCOMPLETE' ? 'Search incomplete' : `No feasible ${resultDestination} plan`;

  return (
    <section ref={results} className="results prism-results" id="holiday" aria-labelledby="results-title" aria-busy={loading} tabIndex={-1}>
      {!plan ? (
        <div className="results__notice">
          <p className="eyebrow">Hotels &amp; stays (no flights)</p>
          <h2 className="results__title" id="results-title">
            {loading ? `Finding ${resultDestination} holidays…` : search.status === 'error' ? `Could not load ${resultDestination} holidays` : emptyTitle}
          </h2>
          {loading && <p role="status">Checking supplier offers, transport and schedules.</p>}
          {search.status === 'error' && <p role="alert">{search.error}</p>}
          <Reasons items={discovery?.diagnostics} />
          <StayCheck check={discovery?.stayCheck} />
          <p className="results__muted">{groundOnly}</p>
          {!loading && (
            <div className="results__actions">
              {search.retry && <button type="button" className="btn btn--primary" onClick={search.retry}>Try again</button>}
              <button type="button" className="btn" onClick={scrollToPlanner}>Edit trip</button>
              <button type="button" className="btn" onClick={() => resetPrism(true)}>Reset search</button>
            </div>
          )}
        </div>
      ) : (
        <div className="pkg">
          <header className="pkg__header">
            <p className="eyebrow">Hotels &amp; stays (no flights)</p>
            <h2 className="pkg__title" id="results-title">{plural(discovery.preferences.days, 'day')} in {resultDestination}</h2>
            {discovery.preferences.required_amenities?.length > 0 && (
              <p className="results__muted">Required hotel amenities · {discovery.preferences.required_amenities.map(amenityLabel).join(', ')}</p>
            )}
            <p className="results__muted">{discovery.disclaimer || groundOnly}</p>
            <StayCheck check={discovery.stayCheck} />
            <div className="pkg__header-actions">
              <button
                type="button"
                className="btn"
                aria-haspopup="dialog"
                onClick={(event) => {
                  setWhatIfOpener(event.currentTarget);
                  openWhatIfSimulator();
                }}
              >
                What-If Simulator
              </button>
              <button type="button" className="btn" onClick={scrollToPlanner}>Edit trip</button>
              <button type="button" className="btn" onClick={() => resetPrism(true)}>Reset search</button>
            </div>
          </header>
          {visit && (
            <section className="prism-visit" aria-label="Your sightseeing pick">
              {attraction ? (
                <>
                  <div>
                    <strong>{attraction.name}</strong>
                    <p>{visitNote(plan, visit) || 'Compare the offers for this attraction.'}</p>
                  </div>
                  <button
                    type="button"
                    className="btn btn--small"
                    aria-haspopup="dialog"
                    onClick={(event) => setDrawer({ kind: 'experience', groupId: attraction.id, visit, opener: event.currentTarget })}
                  >
                    {included || !visit.offerId ? 'Compare offers' : 'Preview selected offer'}
                  </button>
                </>
              ) : <p>Your sightseeing pick is unavailable in this search. Check the trip before booking.</p>}
            </section>
          )}
          <PlanChoices options={discovery.plans} recommended={discovery.recommended} plan={plan} />
          {notice && <p className="change-notice" role="status">{notice}</p>}
          {motion && <>
            <RippleWave origin={motion.origin} runId={motion.id} />
          </>}
          {impactSummary && <p className="prism-applied-impact" role="status">{impactSummary}</p>}
          <PlanView plan={plan} discovery={discovery} open={openDrawer} openContent={setContentOpener} motion={motion} />
          {drawer && (
            <Suspense fallback={null}>
              <PrismDrawer drawer={drawer} plan={plan} discovery={discovery} close={closeDrawer} fallback={results} />
            </Suspense>
          )}
          {whatIfOpen && (
            <Suspense fallback={null}>
              <WhatIfModal opener={whatIfOpener} fallback={results} />
            </Suspense>
          )}
          {contentOpen && (
            <Suspense fallback={null}>
              <ContentEnrichmentModal opener={contentOpener} fallback={results} />
            </Suspense>
          )}
        </div>
      )}
    </section>
  );
}
