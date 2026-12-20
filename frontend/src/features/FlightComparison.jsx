import { useEffect, useState } from 'react';
import { getFlightOptions } from '../services/travelApi.js';
import { formatDay, formatLocalDateTime, formatTime } from './format.js';
import './FlightComparison.css';

function FlightTime({ time }) {
  return time ? <time dateTime={time}>{formatDay(time)} {formatTime(time)}</time> : 'Time unavailable';
}

export default function FlightComparison({ packageId, version, direction }) {
  const [comparison, setComparison] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    getFlightOptions(packageId, direction, version, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setComparison(result);
      },
      () => {
        if (!controller.signal.aborted) setComparison({ source: 'offline' });
      },
    );
    return () => controller.abort();
  }, [packageId, version, direction]);

  const available = comparison?.source === 'live' || comparison?.source === 'cached';
  const checked = comparison?.checked_at;

  return (
    <section className="flight-comparison" aria-label="One-way flight comparison">
      <h4>One-way flight comparison</h4>
      <p className="results__muted" role="status">
        {!comparison ? 'Checking TBO staging…' : available ? (
          <>
            TBO staging · {comparison.source === 'cached' ? 'Cached search' : 'Fresh search'}
            {checked && <> · Checked <time dateTime={checked}>{formatLocalDateTime(checked)}</time></>}
          </>
        ) : 'TBO staging comparison unavailable. You can still use the package choices.'}
      </p>
      {available && (comparison.options.length > 0 ? (
        <>
          <p className="results__muted">Local airport times. Fares are for your party, for comparison only.</p>
          <ul className="flight-comparison__options">
            {comparison.options.map((option, index) => (
              <li key={index}>
                <p><strong>{option.airline} {option.flight_number}</strong> · {option.origin} → {option.destination}</p>
                <p>Departs <FlightTime time={option.depart} /> · Arrives <FlightTime time={option.arrive} /></p>
                <p>{option.fare != null && option.currency ? `${option.currency} ${option.fare} for your party` : 'Fare unavailable'}</p>
              </li>
            ))}
          </ul>
        </>
      ) : <p className="results__muted">No comparison fares for this flight.</p>)}
    </section>
  );
}
