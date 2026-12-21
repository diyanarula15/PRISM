import { formatDate, formatDay, formatINR, humanize, plural } from '../format.js';
import { WEEK } from './sightseeingState.js';
import { addDays } from '../price-landscape/dateUtils.js';

function Day({ day, selected, choose }) {
  const available = day.status === 'available';
  return (
    <button disabled={!available} aria-pressed={selected} onClick={() => choose(day.date)}>
      <span>{formatDay(day.date)}</span>
      {available ? <>
        <strong>{plural(day.attractions, 'attraction')}</strong>
        <span>{plural(day.listings, 'listing')}</span>
        {day.fee_basis && Number.isFinite(day.min_price_inr) && (
          <small>From {formatINR(day.min_price_inr)} {humanize(day.fee_basis).toLowerCase()}</small>
        )}
      </> : <strong>{day.status === 'unavailable' ? 'Sold out or closed' : 'Unverified'}</strong>}
    </button>
  );
}

export default function AvailabilityWeek({ state, store }) {
  const { calendar, filters, result } = state;
  const { start, days, error, loading } = calendar;
  const range = result.date_range;
  const selected = days.findIndex(day => day.date === filters.date);
  const blocked = selected >= 0 && days[selected].status !== 'available';
  const choose = date => store.filter('date', date);
  // Prefer a later date when two dates are equally close.
  let nearest;
  if (blocked) {
    for (let distance = 1; distance < days.length && !nearest; distance++) {
      nearest = [days[selected + distance], days[selected - distance]].find(day => day?.status === 'available');
    }
  }

  function tryOtherLanguages() {
    const { language, ...rest } = filters;
    store.update({ ...rest, guided: true });
  }

  return (
    <section className="sg-week" id="sg-week" aria-label="Compare visit dates" aria-busy={loading}>
      {loading ? <p role="status">Checking stored availability…</p> : error ? (
        <p role="alert">{error} <button className="btn btn--small" onClick={() => store.compareDates(start)}>Retry dates</button></p>
      ) : <>
        <div className="sg-week-head">
          <h3>Availability · {formatDate(start)} – {formatDate(days.at(-1)?.date)}</h3>
          <div>
            <button aria-label="Earlier dates" disabled={start <= range.start}
              onClick={() => store.compareDates(addDays(start, -WEEK) < range.start ? range.start : addDays(start, -WEEK))}>←</button>
            <button aria-label="Later dates" disabled={days.at(-1)?.date >= range.end}
              onClick={() => store.compareDates(addDays(start, WEEK))}>→</button>
          </div>
        </div>
        <div className="sg-week-days">
          {days.map(day => <Day key={day.date} day={day} selected={day.date === filters.date} choose={choose} />)}
        </div>
        {blocked && !result.total && (nearest || filters.language) && (
          <div className="sg-nearest">
            {nearest && <>
              Nearest date with your filters
              <button onClick={() => choose(nearest.date)}>Try {formatDay(nearest.date)} →</button>
            </>}
            {nearest && filters.language && <span>or</span>}
            {filters.language && (
              <button onClick={tryOtherLanguages}>Keep {formatDay(filters.date)}, check other guide languages</button>
            )}
          </div>
        )}
        <p className="sg-week-note">Based on stored quotes. Starting prices appear only when listings use the same pricing unit.</p>
      </>}
    </section>
  );
}
