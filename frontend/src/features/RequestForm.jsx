// Metadata gates incomplete searches; the backend validates every submitted request.

import { useEffect, useRef, useState } from 'react';
import { useJourney } from '../state/journey.js';
import { useStore } from '../state/store.js';
import {
  applyLiveFill,
  applyParsedTrip,
  bookingStore,
  generatePackage,
  loadMeta,
  openPanel,
  setField,
  undoLiveFill,
} from '../state/bookingStore.js';
import { budgetHint, buildPrismHandoffUrl, formatDate, prismDestination } from './format.js';
import PlaneButton from './PlaneButton.jsx';
import DateField from './DateField.jsx';
import ExploreDatesButton from './price-landscape/ExploreDatesButton.jsx';
import QuickRequest, { QuickRequestToggle } from './quick-request/QuickRequest.jsx';
import TalkToFillBar, { VoiceFillToggle } from './quick-request/TalkToFillBar.jsx';
import { unlockConciergeAudio } from '../services/speech/conciergeVoice.js';
import { fieldIssues, latestStartDate } from './quick-request/formReadiness.js';

const FIELD_ORDER = ['departure', 'country', 'start_date', 'nights', 'adults', 'child_ages', 'budget'];

/** The <select> value for a stored country (name or code, any case) → the option's value (name). */
function countryValue(countries, value) {
  const wanted = String(value ?? '').trim().toLowerCase();
  if (!wanted) return '';
  const hit = countries.find((c) => c.name.toLowerCase() === wanted || c.code.toLowerCase() === wanted);
  return hit ? hit.name : value;
}

/**
 * The message to show on each field: the backend's (after a search) wins, else the form's own
 * check. Backend errors for names that are not form fields are returned as `other`.
 * @param {Record<string, string[]>} fieldErrors   from the last search (422)
 * @param {{ field: string | null, text: string }[]} clientIssues   shown only when `showClient`
 */
function errorsByField(fieldErrors, clientIssues, showClient) {
  const errors = {};
  const other = [];
  for (const [name, texts] of Object.entries(fieldErrors)) {
    if (!texts?.length) continue;
    if (FIELD_ORDER.includes(name)) errors[name] = texts[0];
    else other.push(...texts);
  }
  if (showClient) {
    for (const { field, text } of clientIssues) {
      if (field && !errors[field]) errors[field] = text;
    }
  }
  return { errors, other: [...new Set(other)] };
}

/**
 * @param {{ name: string, label: string, error?: string, hint?: string, justFilled?: boolean,
 *           children: (props: object) => JSX.Element }} props
 */
function Field({ name, label, error, hint, justFilled = false, children }) {
  const invalid = Boolean(error);
  const errorId = `trip-${name}-error`;
  return (
    <div className={`field field--${name}${invalid ? ' field--invalid' : ''}${justFilled ? ' field--just-filled' : ''}`}>
      <label className="field__label" htmlFor={`trip-${name}`}>
        {label}
      </label>
      {children({
        id: `trip-${name}`,
        name,
        className: 'field__control',
        'aria-invalid': invalid,
        'aria-describedby': invalid ? errorId : hint ? `trip-${name}-hint` : undefined,
      })}
      {invalid ? (
        <p className="field__error" id={errorId}>
          {error}
        </p>
      ) : (
        hint && (
          <p className="field__hint" id={`trip-${name}-hint`}>
            {hint}
          </p>
        )
      )}
    </div>
  );
}

/** @returns {JSX.Element} */
export default function RequestForm() {
  const meta = useStore(bookingStore, (s) => s.meta);
  const form = useStore(bookingStore, (s) => s.form);
  const submit = useStore(bookingStore, (s) => s.submit);
  const naturalLanguage = useStore(bookingStore, (s) => s.naturalLanguage);
  const liveFill = useStore(bookingStore, (s) => s.liveFill);

  const [handoff] = useState(() => new URLSearchParams(window.location.search));
  const ask = handoff.get('ask') || '';
  const [quickOpen, setQuickOpen] = useState(false);
  const [talkOpen, setTalkOpen] = useState(Boolean(ask));
  const [autoVoice, setAutoVoice] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState('idle');
  const options = meta.data;
  const countries = options?.countries ?? [];
  const { pkg, stay, tours } = useJourney();
  const pick = stay || tours[0];
  const country = pick && countries.find(c => prismDestination(c.name) === pick.destination);
  function applyPick() {
    const nights = stay ? String(stay.days - 1) : form.nights;
    const date = stay?.start || (pick.source === 'catalogue' && pick.date);
    setField('country', country.name);
    if (date && date >= options.allowed_dates?.first_night && date <= latestStartDate(options, nights)) setField('start_date', date);
    if (stay) {
      setField('nights', nights);
      if (stay.adults) setField('adults', String(stay.adults));
    }
  }
  const loading = submit.status === 'loading';
  const recentlyFilled = liveFill?.recentlyFilled ?? [];
  const issues = fieldIssues(form, options, naturalLanguage?.unresolved ?? []);
  const blocked = issues.length > 0;
  // The form's own checks show once every required field has a value (or after a quick request),
  // so nobody is told off while still typing.
  const showClient =
    Boolean(naturalLanguage?.active) || FIELD_ORDER.filter((name) => name !== 'child_ages').every((name) => form[name] !== '');
  const bind = (name) => ({ value: form[name], onChange: (e) => setField(name, e.target.value) });
  const { errors, other } = errorsByField(submit.status === 'invalid' ? (submit.fieldErrors ?? {}) : {}, issues, showClient);
  const unplaced = showClient ? issues.filter((issue) => !issue.field).map((issue) => issue.text) : [];

  const talkOpenRef = useRef(talkOpen);
  talkOpenRef.current = talkOpen;

  // Global Option + Space push-to-talk shortcut across Wanderline
  useEffect(() => {
    const onKeyDown = (event) => {
      if (!event.altKey || event.code !== 'Space' || event.metaKey || event.ctrlKey || event.repeat) return;
      // Do not hijack inside unrelated modal dialogs (confirm reservation, etc.)
      if (document.querySelector('[role="dialog"]:not(.pl-dialog)')) return;
      event.preventDefault();
      unlockConciergeAudio();
      const holidayEl = document.getElementById('holiday');
      const rect = holidayEl?.getBoundingClientRect();
      const itineraryVisible = Boolean(holidayEl && rect && rect.top < window.innerHeight * 0.72 && rect.bottom > 120);
      if (itineraryVisible && document.querySelector('.clara-dock')) {
        window.dispatchEvent(new CustomEvent('clara:ptt-itinerary'));
        return;
      }
      if (!talkOpenRef.current) {
        setQuickOpen(false);
        setTalkOpen(true);
        setAutoVoice(true);
      } else {
        window.dispatchEvent(new CustomEvent('clara:ptt-planner'));
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  // Clara filled the form from another page: show it, not the headline above it.
  useEffect(() => {
    if (ask) document.getElementById('planner')?.scrollIntoView?.({ behavior: 'instant', block: 'start' });
  }, [ask]);

  function toggleTalkFill() {
    unlockConciergeAudio();
    if (talkOpen) {
      setTalkOpen(false);
      setAutoVoice(false);
      setVoiceStatus('idle');
    } else {
      setQuickOpen(false);
      setTalkOpen(true);
      setAutoVoice(true);
    }
  }

  return (
    <form
      className="planner"
      id="planner"
      noValidate
      aria-labelledby="planner-title"
      aria-busy={loading}
      onSubmit={(e) => {
        e.preventDefault();
        if (blocked) return;
        generatePackage();
      }}
    >
      <div className="planner__head">
        <h2 className="planner__title" id="planner-title">
          Build my holiday
        </h2>
        <div className="planner__head-actions">
          <VoiceFillToggle
            open={talkOpen}
            listening={voiceStatus === 'listening' || voiceStatus === 'connecting'}
            transcribing={voiceStatus === 'transcribing'}
            speaking={voiceStatus === 'speaking'}
            onClick={toggleTalkFill}
          />
          <QuickRequestToggle
            open={quickOpen}
            onToggle={() => {
              setTalkOpen(false);
              setQuickOpen((v) => !v);
            }}
          />
          <ExploreDatesButton />
        </div>
        {meta.status === 'error' && (
          <p className="planner__meta-error" role="alert">
            Could not load cities and countries.{' '}
            <button type="button" className="link-button" onClick={loadMeta}>
              Retry
            </button>
          </p>
        )}
      </div>
      <p className="planner__mode-hint">
        {!pkg && pick ? <>
          <a className="link-button" href="#holiday-links">View holiday shortlist</a>
          {country && <> · <button type="button" className="link-button" onClick={applyPick}>Use {pick.destination} details</button></>}
          {' · '}
        </> : 'Includes return flights, hotels, transfers and activities. '}
        <a className="link-button" href={buildPrismHandoffUrl(form)}>
          Plan hotels &amp; stays →
        </a>
      </p>

      <TalkToFillBar
        open={talkOpen}
        autoStartVoice={autoVoice}
        autoRunText={ask}
        autoRunVoice={handoff.get('voice') === '1'}
        onAutoStartConsumed={() => setAutoVoice(false)}
        form={form}
        departures={options?.departure_airports ?? []}
        recentlyFilled={recentlyFilled}
        canUndo={Boolean(liveFill?.previousForm)}
        disabled={loading}
        onLiveFill={applyLiveFill}
        onUndo={undoLiveFill}
        onPickCandidate={(field, value) => setField(field, value)}
        onOpenFlexibleDates={() => openPanel('landscape')}
        onVoiceStateChange={setVoiceStatus}
        onClose={() => { setTalkOpen(false); setVoiceStatus('idle'); }}
      />

      <QuickRequest
        form={form}
        onApply={applyParsedTrip}
        onPickCandidate={(field, value) => setField(field, value)}
        disabled={loading}
        departures={options?.departure_airports ?? []}
        open={quickOpen}
        onOpenChange={setQuickOpen}
      />

      <div className={`planner__fields${Object.keys(errors).length ? ' planner__fields--errors' : ''}`}>
        <Field name="departure" label="From" error={errors.departure} justFilled={recentlyFilled.includes('departure')}>
          {(props) => (
            <select {...props} {...bind('departure')}>
              <option value="">Departure city</option>
              {(options?.departure_airports ?? []).map((d) => (
                <option key={d.airport} value={d.airport}>
                  {d.city} ({d.airport})
                </option>
              ))}
            </select>
          )}
        </Field>

        <Field name="country" label="To" error={errors.country} justFilled={recentlyFilled.includes('country')}>
          {(props) => (
            <select
              {...props}
              value={countryValue(countries, form.country)}
              onChange={(e) => setField('country', e.target.value)}
            >
              <option value="">Country</option>
              {countries.map((c) => (
                <option key={c.code} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
          )}
        </Field>

        <Field
          name="start_date"
          label="First day"
          error={errors.start_date}
          hint={
            options?.allowed_dates?.first_night
              ? `Available: ${formatDate(options.allowed_dates.first_night)} – ${formatDate(latestStartDate(options, form.nights))}`
              : undefined
          }
          justFilled={recentlyFilled.includes('start_date')}
        >
          {(props) => (
            <DateField
              {...props}
              value={form.start_date}
              onChange={(value) => setField('start_date', value)}
              min={options?.allowed_dates.first_night}
              max={latestStartDate(options, form.nights)}
            />
          )}
        </Field>

        <Field name="nights" label="Nights" error={errors.nights} justFilled={recentlyFilled.includes('nights')}>
          {(props) => (
            <input
              {...props}
              {...bind('nights')}
              type="number"
              inputMode="numeric"
              min={options?.nights.min}
              max={options?.nights.max}
              placeholder={options ? `${options.nights.min}–${options.nights.max}` : ''}
            />
          )}
        </Field>

        <Field name="adults" label="Adults" error={errors.adults} justFilled={recentlyFilled.includes('adults')}>
          {(props) => <input {...props} {...bind('adults')} type="number" inputMode="numeric" min={1} placeholder="e.g. 2" />}
        </Field>

        <Field name="child_ages" label="Children's ages" error={errors.child_ages} justFilled={recentlyFilled.includes('child_ages')}>
          {(props) => <input {...props} {...bind('child_ages')} type="text" placeholder="Optional (e.g. 6, 9)" />}
        </Field>

        <Field
          name="budget"
          label="Budget (₹)"
          error={errors.budget}
          hint={submit.status === 'invalid' ? undefined : budgetHint(form)}
          justFilled={recentlyFilled.includes('budget')}
        >
          {(props) => <input {...props} {...bind('budget')} type="text" inputMode="numeric" placeholder="e.g. 3,50,000" />}
        </Field>

        <PlaneButton
          type="submit"
          className="planner__submit"
          label="Find Holidays"
          disabled={blocked}
          busyLabel="Choreographing…"
          busy={loading}
          onClick={() => window.dispatchEvent(new CustomEvent('scene:flyby'))}
        />
      </div>

      <div className="planner__status" aria-live="polite">
        {submit.status !== 'invalid' && showClient && blocked && (
          <p>{unplaced.length ? unplaced.join(' ') : 'Fix the highlighted fields to search.'}</p>
        )}
        {loading && <p>Choosing cities, flights, hotels, transfers and attractions…</p>}
        {submit.status === 'invalid' && (
          <>
            <p className="planner__alert">{submit.message}</p>
            {other.length > 0 && (
              <ul className="planner__errors">
                {other.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            )}
          </>
        )}
        {submit.status === 'error' && (
          <p className="planner__alert" role="alert">
            {submit.message}{' '}
            <button type="button" className="link-button" onClick={generatePackage}>
              Try again
            </button>
          </p>
        )}
      </div>
    </form>
  );
}
