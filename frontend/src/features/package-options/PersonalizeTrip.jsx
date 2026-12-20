import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import './PersonalizeTrip.css';

const defaults = { style: 'BALANCED', city_count: null, must_visit_id: null, stay: 'ANY' };
const styles = {
  BALANCED: ['Balanced', 'A steady pace'],
  BACKPACKING: ['Backpacking', 'More cities, then price'],
  RELAXED: ['Relaxed', 'Fewer stops, more free time'],
};
const stayNames = { ANY: 'Any stay', VALUE: 'Value stay', HOSTEL: 'Hostel', COMFORT: 'Comfort stay' };

export default function PersonalizeTrip({ settings, onApply, disabled = false }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(defaults);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const id = useId();
  const dialogRef = useRef(null);
  const openerRef = useRef(null);
  const pending = useRef(null);

  useEffect(() => () => pending.current?.abort(), []);

  useEffect(() => {
    if (!open) return undefined;
    dialogRef.current?.focus();
    const savedOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        pending.current?.abort();
        setBusy(false);
        setOpen(false);
        openerRef.current?.focus();
      }
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const controls = [...dialogRef.current.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled)')];
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.style.overflow = savedOverflow;
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  if (!settings) return null;

  const attractions = settings.attractions || [];
  const applied = settings.applied;
  const summary = applied
    ? [
        styles[applied.style]?.[0],
        applied.city_count && `${applied.city_count} ${applied.city_count === 1 ? 'city' : 'cities'}`,
        attractions.find((item) => item.attraction_id === applied.must_visit_id)?.name,
        stayNames[applied.stay],
      ].filter(Boolean).join(' · ')
    : 'Choose cities, a must-see and where to stay';
  const filter = query.trim().toLowerCase();
  const matches = attractions.filter((item) => `${item.name} ${item.city}`.toLowerCase().includes(filter));
  const update = (key, value) => {
    setError('');
    setDraft((current) => ({ ...current, [key]: value }));
  };
  const close = () => {
    pending.current?.abort();
    setBusy(false);
    setOpen(false);
    openerRef.current?.focus();
  };
  const openDialog = () => {
    setError('');
    setQuery('');
    setDraft(applied ? { ...defaults, ...applied } : defaults);
    setOpen(true);
  };
  const apply = async () => {
    if (busy) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError('');
    try {
      const result = await onApply({ ...draft }, controller.signal);
      if (controller.signal.aborted) return;
      pending.current = null;
      if (result) setError(result);
      else close();
    } catch (applyError) {
      if (!controller.signal.aborted) setError(applyError?.message || 'Could not find trips. Please try again.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  return <>
    <button ref={openerRef} className="personalize-trigger" type="button" disabled={disabled} aria-haspopup="dialog" onClick={openDialog}>
      <svg aria-hidden="true" className="personalize-trigger__icon" width="24" height="24" viewBox="0 0 24 24"
        fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
        <path d="M3 6h4m5 0h9M3 12h10m5 0h3M3 18h2m5 0h11" />
        <circle cx="9.5" cy="6" r="2.5" /><circle cx="15.5" cy="12" r="2.5" /><circle cx="7.5" cy="18" r="2.5" />
      </svg>
      <span><strong>Personalize</strong><small>{summary}</small></span>
    </button>
    {open && createPortal(
      <div className="personalize-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) close(); }}>
        <section ref={dialogRef} className="personalize-dialog" role="dialog" aria-modal="true" aria-labelledby={`${id}-title`} tabIndex={-1}>
          <header className="personalize-dialog__header">
            <div><p className="personalize-kicker">Personalize your trip</p><h2 id={`${id}-title`}>How do you like to travel?</h2></div>
            <button type="button" className="personalize-close" aria-label="Close personalization" onClick={close}>×</button>
          </header>
          <div className="personalize-styles" role="group" aria-label="Travel style">
            {Object.entries(styles).map(([key, [name, hint]]) => (
              <button key={key} type="button" disabled={busy} aria-pressed={draft.style === key}
                onClick={() => update('style', key)}>
                <strong>{name}</strong><small>{hint}</small>
              </button>
            ))}
          </div>
          <div className="personalize-question">
            <label htmlFor={`${id}-count`}>How many cities?</label>
            <select id={`${id}-count`} value={draft.city_count ?? ''} disabled={busy} onChange={(event) => update('city_count', event.target.value ? Number(event.target.value) : null)}>
              <option value="">Use my style preference</option>
              {Array.from({ length: Math.max(0, settings.max_cities || 0) }, (_, index) => <option key={index + 1} value={index + 1}>{index + 1} {index === 0 ? 'city' : 'cities'}</option>)}
            </select>
            <small>An exact count takes priority over pace. Choices depend on your destination and trip length.</small>
          </div>
          <div className="personalize-question">
            <label htmlFor={`${id}-search`}>Is there one place you don’t want to miss?</label>
            <input id={`${id}-search`} type="search" value={query} disabled={busy}
              placeholder="Search attractions or cities"
              onChange={(event) => { setQuery(event.target.value); setError(''); }} />
            {filter && <small>Pick a result or clear the search to continue.</small>}
            {filter ? (
              <div className="personalize-matches" role="group" aria-label="Matching attractions">
                {matches.map((item) => (
                  <button type="button" key={item.attraction_id} disabled={busy}
                    onClick={() => { update('must_visit_id', item.attraction_id); setQuery(''); }}>
                    {item.name} · {item.city}
                  </button>
                ))}
                {!matches.length && <small>No attractions match that search.</small>}
              </div>
            ) : (
              <select aria-label="Choose a must-visit attraction" value={draft.must_visit_id ?? ''} disabled={busy}
                onChange={(event) => update('must_visit_id', event.target.value || null)}>
                <option value="">No must-visit</option>
                {attractions.map((item) => (
                  <option key={item.attraction_id} value={item.attraction_id}>{item.name} · {item.city}</option>
                ))}
              </select>
            )}
          </div>
          <div className="personalize-question">
            <label htmlFor={`${id}-stay`}>What kind of stay suits you?</label>
            <select id={`${id}-stay`} value={draft.stay} disabled={busy} onChange={(event) => update('stay', event.target.value)}>
              <option value="ANY">Any stay · no restriction</option>
              <option value="VALUE">Value · lowest trip cost for this pace</option>
              <option value="HOSTEL" disabled={!settings.hostel_cities?.length}>Hostels only{settings.hostel_cities?.length ? ` (${settings.hostel_cities.join(', ')})` : ' · unavailable'}</option>
              <option value="COMFORT">Comfort · 4+ stars only</option>
            </select>
          </div>
          {draft.stay === 'HOSTEL' && <small>Only properties with “Hostel” in their name qualify.</small>}
          {error && <p className="personalize-error" role="alert">{error}</p>}
          <footer className="personalize-dialog__footer">
            <button type="button" className="personalize-reset" disabled={busy} onClick={() => { setDraft(defaults); setQuery(''); setError(''); }}>Reset to defaults</button>
            <button type="button" className="personalize-submit" disabled={busy || Boolean(filter)} onClick={apply}>{busy ? 'Finding trips…' : 'Find trips'}</button>
          </footer>
        </section>
      </div>,
      document.body,
    )}
  </>;
}
