import { useEffect, useState } from 'react';
import { getFlightOptions } from '../services/travelApi.js';
import { selectChangeOption } from '../state/bookingStore.js';
import { formatDay, formatDuration, formatINR, formatLocalDateTime, formatSignedINR, formatTime, plural } from './format.js';
import './FlightComparison.css';

/** "BLR 10:00 → SIN 18:55", with the date when the flight lands on another day. */
function Times({ flight }) {
  const later = flight.arrive.slice(0, 10) !== flight.depart.slice(0, 10);
  return (
    <span className="fare__times">
      {flight.origin} <time dateTime={flight.depart}>{formatTime(flight.depart)}</time>
      {' → '}{flight.destination} <time dateTime={flight.arrive}>{formatTime(flight.arrive)}</time>
      {later && <small> {formatDay(flight.arrive)}</small>}
    </span>
  );
}

function route(flight) {
  const waits = flight.legs.slice(1).map((leg) => `${formatDuration(leg.layover_minutes)} in ${leg.from.city ?? leg.from.code}`);
  return [
    formatDuration(flight.duration_minutes),
    flight.stops === 0 ? 'nonstop' : plural(flight.stops, 'stop'),
    ...waits,
  ].filter(Boolean).join(' · ');
}

const FIRST = 4;
const SORTS = {
  best: () => 0,
  price: (a, b) => a.fare_inr - b.fare_inr,
  time: (a, b) => a.duration_minutes - b.duration_minutes,
  early: (a, b) => a.depart.localeCompare(b.depart),
};

function Details({ flight }) {
  const fee = (amount) => (amount == null ? 'see airline rules' : formatINR(amount));
  const bag = flight.cabin_bag && flight.cabin_bag.replace(' bag', ' cabin bag');
  return (
    <details className="fare__details">
      <summary>Flight details</summary>
      <ol className="fare__legs">
        {flight.legs.map((leg) => (
          <li key={leg.flight_number + leg.depart}>
            {leg.layover_minutes && <em>{formatDuration(leg.layover_minutes)} wait. </em>}
            <strong>{leg.flight_number}</strong> {leg.airline}{leg.operated_by && ` (flown by ${leg.operated_by})`}<br />
            {leg.from.city ?? leg.from.code}{leg.from.terminal && ` T${leg.from.terminal.replace(/^T/, '')}`} {formatTime(leg.depart)}
            {' → '}{leg.to.city ?? leg.to.code}{leg.to.terminal && ` T${leg.to.terminal.replace(/^T/, '')}`} {formatTime(leg.arrive)}
          </li>
        ))}
      </ol>
      {flight.also_changes?.length > 0 && <p>Also changes: {flight.also_changes.join(' · ')}</p>}
      <dl>
        {flight.checked_bag && <div><dt>Checked bag</dt><dd>{flight.checked_bag}</dd></div>}
        {bag && <div><dt>Cabin</dt><dd>{bag}</dd></div>}
        {flight.refundable != null && <div><dt>To cancel</dt><dd>{flight.refundable ? fee(flight.cancel_fee_inr) : 'non-refundable'}</dd></div>}
        <div><dt>To change</dt><dd>{fee(flight.change_fee_inr)}</dd></div>
        {flight.tax_inr != null && <div><dt>Taxes included</dt><dd>{formatINR(flight.tax_inr)}</dd></div>}
        {flight.seats_left != null && <div><dt>Seats left</dt><dd>{flight.seats_left >= 9 ? '9 or more' : flight.seats_left}</dd></div>}
      </dl>
    </details>
  );
}

function Fare({ flight, busy, chosen }) {
  const best = flight.tags.includes('Best pick');
  return (
    <li className="fare" data-pick={best || undefined} data-chosen={chosen || undefined}>
      <div className="fare__main">
        {flight.tags.length > 0 && <p className="fare__labels">{flight.tags.map((tag) => <span key={tag}>{tag}</span>)}</p>}
        <p><strong>{flight.airlines.join(' + ')}</strong> <Times flight={flight} /></p>
        <p className="results__muted">
          {route(flight)}{flight.refundable && ' · refundable'}
        </p>
        {best && <p className="fare__works">✓ Works with your holiday</p>}
        {flight.problem && <p className="fare__problem">{flight.problem}</p>}
      </div>
      <div className="fare__side">
        {flight.fare_inr != null && <strong>{formatINR(flight.fare_inr)}</strong>}
        {flight.current && <span className="change-badge">In your holiday</span>}
        {flight.command && <small>{formatSignedINR(flight.price_difference_inr)} vs yours</small>}
        {flight.command && (
          <button type="button" className="btn btn--small" disabled={busy} aria-pressed={chosen}
            aria-label={`${chosen ? 'Selected' : 'Choose'}: ${flight.flight_number}`}
            onClick={() => selectChangeOption({ catalog_id: flight.id, command: flight.command })}>
            {chosen ? 'Selected' : 'Choose'}
          </button>
        )}
      </div>
      <Details flight={flight} />
    </li>
  );
}

function Fares({ options, busy, selectedKey }) {
  const [sort, setSort] = useState('best');
  const [direct, setDirect] = useState(false);
  const possible = options.filter((flight) => !flight.problem && (!direct || flight.stops === 0)).sort(SORTS[sort]);
  const not = options.filter((flight) => flight.problem);
  const list = (flights) => (
    <ul className="fares">
      {flights.map((flight) => <Fare key={flight.id} flight={flight} busy={busy} chosen={selectedKey === `${flight.id}|`} />)}
    </ul>
  );
  return (
    <>
      {options.length > FIRST && <div className="picker-bar">
        <label><input type="checkbox" checked={direct} onChange={(event) => setDirect(event.target.checked)} /> Nonstop only</label>
        <label>Sort <select value={sort} onChange={(event) => setSort(event.target.value)}>
          <option value="best">Best first</option>
          <option value="price">Lowest price</option>
          <option value="time">Shortest</option>
          <option value="early">Earliest departure</option>
        </select></label>
      </div>}
      {list(possible.slice(0, FIRST))}
      {possible.length > FIRST && (
        <details className="fares-more"><summary>{possible.length - FIRST} more flights</summary>{list(possible.slice(FIRST))}</details>
      )}
      {not.length > 0 && (
        <details className="fares-more"><summary>Not possible for this holiday ({not.length})</summary>{list(not)}</details>
      )}
    </>
  );
}

/** Live TBO fares for one leg of the holiday. Choosing one goes through the same preview as any other change. */
export default function FlightComparison({ packageId, version, direction, busy, selectedKey }) {
  const [result, setResult] = useState({ source: 'loading' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const slow = setTimeout(() => setResult({ source: 'slow' }), 6000);
    // Leave room for TBO's login (up to 120 s) and a search, but bound a stalled proxy.
    const deadline = setTimeout(() => {
      controller.abort();
      setResult({ source: 'timeout' });
    }, 170000);
    function clearTimers() {
      clearTimeout(slow);
      clearTimeout(deadline);
    }
    async function load() {
      try {
        const answer = await getFlightOptions(packageId, direction, version, controller.signal);
        if (!controller.signal.aborted) setResult(Array.isArray(answer?.options) ? answer : { source: 'offline' });
      } catch (error) {
        if (!controller.signal.aborted) setResult({ source: error.status === 409 ? 'stale' : 'offline' });
      } finally {
        clearTimers();
      }
    }
    load();
    return () => {
      clearTimers();
      controller.abort();
    };
  }, [packageId, version, direction, attempt]);

  const { source, checked_at: checked, options } = result;
  const found = ['live', 'cached', 'saved'].includes(source);
  const status = {
    loading: 'Finding the best flights on TBO…',
    slow: 'Still searching. The first search can take about a minute.',
    timeout: 'TBO took too long to respond.',
    stale: 'This holiday has changed. Reload it to compare the latest flights.',
    offline: result.message ?? 'TBO fares are unavailable right now.',
  };
  return (
    <section className="flight-comparison" aria-label="Live flights from TBO">
      <h4>Live flights from TBO</h4>
      <p className="results__muted" role="status">
        {found ? (
          <>
            {options.length ? plural(options.length, 'flight') : 'No flights on this route and date'}
            {' · '}Prices from <time dateTime={checked}>{formatLocalDateTime(checked)}</time>
          </>
        ) : status[source] || status.offline}
      </p>
      {found && <Fares options={options} busy={busy} selectedKey={selectedKey} />}
      {(source === 'offline' || source === 'timeout' || source === 'saved') && (
        <button type="button" className="btn btn--small" onClick={() => {
          setResult({ source: 'loading' });
          setAttempt(n => n + 1);
        }}>{source === 'saved' ? 'Get fresh fares' : 'Try TBO again'}</button>
      )}
    </section>
  );
}
