import { useEffect, useRef, useState } from 'react';
import { formatINR, formatLocalDateTime } from '../format.js';
import ReservationLookup from './ReservationLookup.jsx';
import { copyText } from './copyText.js';

export default function BookingConfirmation({
  reference,
  total,
  confirmedAt,
  onExport,
  busy = false,
  autoFocus = false,
  heading = 'Your holiday is booked',
  eyebrow = 'Reservation confirmed',
}) {
  const [copied, setCopied] = useState(null); // null | 'ok' | 'failed'
  const [lookupOpen, setLookupOpen] = useState(false);
  const sectionRef = useRef(null);
  const copy = async () => setCopied((await copyText(reference)) ? 'ok' : 'failed');

  useEffect(() => {
    if (!autoFocus || !sectionRef.current) return;
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    sectionRef.current.scrollIntoView?.({ behavior: reduced ? 'instant' : 'smooth', block: 'center' });
    sectionRef.current.focus?.({ preventScroll: true });
  }, [autoFocus, reference]);

  const formattedConfirmedAt = confirmedAt ? formatLocalDateTime(confirmedAt) : '';

  return (
    <section
      ref={sectionRef}
      tabIndex={-1}
      className="booking-confirmation"
      aria-labelledby="booking-confirmation-title"
    >
      {lookupOpen && <ReservationLookup initialReference={reference} onClose={() => setLookupOpen(false)} />}
      <p className="eyebrow">{eyebrow}</p>
      <h3 id="booking-confirmation-title">{heading}</h3>
      <p className="booking-confirmation__reference mono">{reference}</p>
      <p className="results__muted">
        {total != null && `${formatINR(total)} · `}
        {formattedConfirmedAt ? `Confirmed ${formattedConfirmedAt}` : 'Keep this reference to look up your itinerary.'}
      </p>
      <div className="booking-confirmation__actions">
        <button type="button" className="btn btn--small" onClick={copy}>{copied === 'ok' ? 'Copied' : 'Copy reference'}</button>
        <button type="button" className="btn btn--small" onClick={() => setLookupOpen(true)}>View reservation</button>
        <button type="button" className="btn btn--small" onClick={onExport} disabled={busy}>{busy ? 'Preparing…' : 'Download itinerary'}</button>
      </div>
      {copied === 'failed' && (
        <p className="results__muted" role="status">This browser blocked copying. Select the reference above and copy it by hand.</p>
      )}
    </section>
  );
}
