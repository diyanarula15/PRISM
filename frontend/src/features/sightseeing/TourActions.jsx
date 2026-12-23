import { useEffect, useRef, useState } from 'react';
import { bookSightseeing, getSightseeing } from '../../services/prismApi.js';
import { getTourDays } from '../../services/travelApi.js';
import { addTour, dayNumber, joinHolidayHref, joinsHoliday, journeyHref, rememberReceipt, tourKey, useJourney } from '../../state/journey.js';
import { formatDate, formatINR, humanize, plural } from '../format.js';
import './TourActions.css';

// Reuse the same request after a lost response, even if the dialog was closed.
function requestId(body, pending) {
  const key = 'prism:tour-request:' + JSON.stringify(body);
  if (pending.current?.key === key) return pending.current.id;
  let id = crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)),
    byte => byte.toString(16).padStart(2, '0')).join('');
  try {
    id = sessionStorage.getItem(key) || id;
    sessionStorage.setItem(key, id);
  } catch { /* In private mode keep the request ID in the component. */ }
  pending.current = { key, id };
  return id;
}

// Every offer on the page asks the same question, so one answer per saved version of the holiday is enough.
const answers = new Map();
/** The holiday days this tour fits, best first. `null` while checking, `undefined` when the check failed. */
function useTourDays(offer_id, pkg, wanted) {
  const key = wanted ? pkg.id + ':' + pkg.version : null;
  const [state, setState] = useState({});
  useEffect(() => {
    if (!key) return;
    let live = true;
    if (!answers.has(key)) answers.set(key, getTourDays(pkg.id));
    answers.get(key).then(({ days }) => live && setState({ key, days }),
      () => { answers.delete(key); if (live) setState({ key }); });
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  if (state.key !== key) return null;
  return state.days && (state.days[offer_id] ?? []);
}

/** `joinOnly` leaves out the separate booking. `onJoin` runs on the holiday page itself. Elsewhere the same action is a link to it. */
export default function TourActions({ tour, onJoin, joinOnly = false }) {
  const inHoliday = Boolean(onJoin);
  const { pkg, tours, receipts } = useJourney();
  const [review, setReview] = useState(false);
  const [date, setDate] = useState(tour.date || '');
  const [quote, setQuote] = useState(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [people, setPeople] = useState(null);
  const pending = useRef(null);
  const { destination, group_id, offer_id, date_range } = tour;
  const snapshot = tour.source === 'snapshot';
  const key = tourKey({ ...tour, date });
  const receipt = receipts.find(row => tourKey(row) === key);
  const toAdd = receipt || tours.find(t => !tour.date && t.offer_id === tour.offer_id && t.destination === destination && t.source === tour.source) || tour;
  const added = tours.some(row => tourKey(row) === tourKey(toAdd));
  const joins = joinsHoliday(tour, pkg);
  const joined = pkg?.offers?.includes(offer_id);
  const days = useTourDays(offer_id, pkg, joins && !joined);
  const [chosenDay, setChosenDay] = useState(null);
  const outside = pkg && ((!pkg.cities.includes(destination) && destination !== 'World Heritage') ||
    (toAdd.date && (toAdd.date < pkg.start || toAdd.date > pkg.end)));

  useEffect(() => {
    if (!review || snapshot || !date || receipt) return;
    const controller = new AbortController();
    const { signal } = controller;
    getSightseeing({ destination, group_id, date, catalogue_only: true, limit: 1 }, { signal }).then(page => {
      if (signal.aborted) return;
      const match = page.items.find(item => item.id === group_id)?.variants
        .flatMap(variant => variant.offers).find(offer => offer.id === offer_id);
      if (match?.available_spots > 0 && Number.isSafeInteger(match.price_inr)) {
        setQuote({ date, price_inr: match.price_inr, available_spots: match.available_spots, fee_basis: match.fee_basis });
      } else setError('No available quote for this offer. Choose another date.');
    }).catch(err => { if (!signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [review, snapshot, receipt, destination, group_id, offer_id, date]);

  const selected = snapshot ? tour : quote?.date === date ? { ...tour, ...quote } : null;
  // A recorded supplier price has no confirmed unit, so it is never multiplied.
  const travelers = snapshot ? 1 : people ?? (pkg?.party || 1);
  const validParty = Number.isInteger(travelers) && travelers >= 1 && travelers <= (selected?.available_spots ?? 20);
  const total = selected && selected.price_inr * (selected.fee_basis === 'per_person' ? travelers : 1);
  async function confirm() {
    if (!selected || !validParty || saving || receipt) return;
    setError('');
    setSaving(true);
    try {
      const body = { source: tour.source, destination, offer_id, date, travelers, expected_price_inr: total };
      const result = await bookSightseeing({ ...body, request_id: requestId(body, pending) });
      rememberReceipt(tour, result);
      setReview(false);
    } catch (err) {
      setError(typeof err.body?.detail === 'string' ? err.body.detail : err.message || 'Unable to confirm. Try again.');
    } finally {
      setSaving(false);
    }
  }

  /** Only days this tour really fits are offered. The date on screen comes first when it is one of them. */
  function join(offer) {
    if (days === null) return <span role="status">Checking your days…</span>;
    if (days?.length === 0) return <span className="tour-actions__full">No free day for this tour in your holiday</span>;
    const day = days ? days.find(d => d === chosenDay) || days.find(d => d === offer.date) || days[0] : offer.date;
    const next = { ...offer, date: day, review: !day || day !== offer.date };
    const label = day ? `Add to Day ${dayNumber(day, pkg)}` : 'Add to my holiday';
    return <>
      {days?.length > 1 && (
        <select aria-label="Day of your holiday" value={day} onChange={event => setChosenDay(event.target.value)}>
          {[...days].sort().map(d => <option key={d} value={d}>Day {dayNumber(d, pkg)} · {formatDate(d)}</option>)}
        </select>
      )}
      {onJoin
        ? <button type="button" className="tour-actions__confirm" onClick={event => onJoin(next, event.currentTarget)}>{label}</button>
        : <a className="tour-actions__join" href={joinHolidayHref(next, pkg)}>{label}</a>}
    </>;
  }

  return (
    <div className="tour-actions">
      <div className="tour-actions__row">
        {(!review || receipt) && (joined
          ? <a href={journeyHref('legacy', { focus: offer_id })}>In your holiday · View →</a>
          : joins
            ? !receipt && join(tour)
            : !inHoliday && pkg?.status !== 'BOOKED' && (added
              ? <a href={journeyHref('legacy') + (pkg ? '#holiday-links' : '')}>{pkg ? 'Saved · View' : 'Saved · Build my holiday'} →</a>
              : <button type="button" onClick={() => addTour(toAdd)}>Save for holiday</button>))}
        {!receipt && !review && !joinOnly && <button type="button" onClick={() => {
          setDate(tour.date || pkg?.stops.find(stop => stop.city === destination &&
            stop.check_in >= date_range?.start && stop.check_in <= date_range?.end)?.check_in || '');
          setQuote(null);
          setError('');
          setReview(true);
        }}>Book tour only</button>}
      </div>
      {added && !inHoliday && outside && <p>Outside your current route or dates. Saved separately.</p>}
      {receipt ? (
        <>
          <p role="status">Demo booking confirmed · {formatDate(receipt.date)}{receipt.travelers > 1 && ` · ${plural(receipt.travelers, 'traveller')}`} · {formatINR(receipt.price_inr)}<br />
            Find booking with <strong>{receipt.reference}</strong>
          </p>
          {!snapshot && date !== tour.date && (
            <button type="button" className="link-button" onClick={() => {
              setReview(false);
              setDate(tour.date || '');
            }}>Back to original offer</button>
          )}
        </>
      ) : review && (
        <section className="tour-actions__review" aria-label="Review sightseeing booking">
          <strong>{tour.name}</strong>
          <p>{destination} · {tour.supplier}</p>
          {snapshot ? <p>Recorded on {formatDate(date)}</p> : (
            <label>Visit date <input type="date" value={date} min={date_range?.start} max={date_range?.end}
              disabled={saving} onChange={event => {
                setDate(event.target.value);
                setError('');
                setQuote(null);
              }} /></label>
          )}
          {!snapshot && <label>Travellers <input type="number" min="1" max={selected?.available_spots ?? 20} value={people ?? (pkg?.party || 1)}
            disabled={saving} onChange={event => setPeople(event.target.value === '' ? '' : Number(event.target.value))} /></label>}
          {selected && !validParty ? <p role="alert">Choose 1 to {selected.available_spots} travellers.</p>
            : selected ? <strong>{formatINR(total)} {snapshot ? '· Recorded estimate' : selected.fee_basis === 'per_person'
              ? `total · ${formatINR(selected.price_inr)} × ${travelers}` : `· ${humanize(selected.fee_basis || 'one unit')}`}</strong>
            : date && !error && <p role="status">Checking availability…</p>}
          <p>Booked on its own, outside any holiday. Demo only: no payment or live reservation.</p>
          {error && <p role="alert">{error}</p>}
          <div className="tour-actions__row">
            {!snapshot && selected && date !== tour.date && (joinsHoliday(selected, pkg) ? !joined && join(selected) :
              <button type="button" disabled={saving} onClick={() => {
                addTour(selected, added ? tour : selected);
                setReview(false);
                setDate(tour.date || '');
              }}>{added ? 'Update saved date' : 'Save this date for holiday'}</button>
            )}
            <button type="button" className="tour-actions__confirm" disabled={!selected || !validParty || saving} onClick={confirm}>
              {saving ? 'Confirming…' : 'Confirm demo booking'}
            </button>
            <button type="button" disabled={saving} onClick={() => setReview(false)}>Cancel</button>
          </div>
        </section>
      )}
    </div>
  );
}
