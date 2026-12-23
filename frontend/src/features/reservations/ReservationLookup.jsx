import { useJourney } from '../../state/journey.js';
import { useRef, useState } from 'react';
import { exportReservation, getReservation } from '../../services/reservationsApi.js';
import { formatDate, formatINR, plural } from '../format.js';
import { getPrismReservation, getSightseeingBooking } from '../../services/prismApi.js';
import ReservationDetails from './ReservationDetails.jsx';
import ReservationModal from './ReservationModal.jsx';
import { copyText } from './copyText.js';

const INVALID_REFERENCE = 'Enter a 10-digit booking reference or an SG- sightseeing reference.';

function downloadJsonBlob(filename, data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function ReservationLookup({ onClose, initialReference = '' }) {
  const { receipts } = useJourney();
  const [reference, setReference] = useState(initialReference);
  const [reservation, setReservation] = useState(null);
  const [status, setStatus] = useState('idle');
  const [error, setError] = useState('');
  const [downloadStatus, setDownloadStatus] = useState('idle');
  const [copied, setCopied] = useState(false);
  const inFlight = useRef(false);
  const lookupRevision = useRef(0);

  const lookup = async (event, value = reference) => {
    event.preventDefault();
    if (inFlight.current) return;
    lookupRevision.current += 1;
    const digits = value.toUpperCase().replace(/[\s-]+/g, '');
    const sightseeing = /^SG[0-9]{10}$/.test(digits);
    const normalized = sightseeing ? 'SG-' + digits.slice(2) : digits;
    setReservation(null);
    setDownloadStatus('idle');
    setCopied(false);
    if (!sightseeing && !/^[0-9]{10}$/.test(normalized)) {
      setStatus('error');
      setError(INVALID_REFERENCE);
      return;
    }
    inFlight.current = true;
    setStatus('loading');
    setError('');
    try {
      if (sightseeing) {
        setReservation(await getSightseeingBooking(normalized));
        setStatus('done');
        return;
      }
      let found;
      try {
        found = await getReservation(normalized);
      } catch (legacyErr) {
        if (legacyErr?.status === 404) {
          found = await getPrismReservation(normalized);
        } else {
          throw legacyErr;
        }
      }
      setReservation(found);
      setStatus('done');
    } catch (err) {
      setStatus('error');
      setError(err.message || 'Could not find this reservation.');
    } finally {
      inFlight.current = false;
    }
  };

  const tour = reservation?.reference?.startsWith('SG-');
  const downloadTrip = async () => {
    if (downloadStatus === 'loading') return;
    const mine = lookupRevision.current;
    setDownloadStatus('loading');
    setError('');
    try {
      const ref = reservation.reference ?? reference.replace(/[\s-]+/g, '');
      if (tour || reservation?.source === 'prism' || reservation?.itinerary_id) {
        downloadJsonBlob(`prism-reservation-${ref}.json`, reservation.trip ?? reservation);
      } else {
        await exportReservation(ref);
      }
      if (mine === lookupRevision.current) setDownloadStatus('done');
    } catch (err) {
      if (mine !== lookupRevision.current) return;
      setDownloadStatus('error');
      setError(err.message || 'Could not download the itinerary.');
    }
  };

  const copyReference = async () => {
    const mine = lookupRevision.current;
    const copiedReference = await copyText(reservation.reference ?? reference.replace(/[\s-]+/g, ''));
    if (mine === lookupRevision.current) setCopied(copiedReference ? true : 'failed');
  };

  return (
    <ReservationModal titleId="lookup-title" onClose={onClose} className="reservation-dialog--lookup">
        <button className="reservation-dialog__close" type="button" aria-label="Close reservation lookup" onClick={onClose}>×</button>
        <p className="eyebrow">Your booking</p>
        <h2 id="lookup-title">Look up a reservation</h2>
        <form className="reservation-lookup" onSubmit={lookup}>
          <label htmlFor="reservation-reference">Reservation reference</label>
          <div className="reservation-lookup__row">
            <input
              id="reservation-reference"
              value={reference}
              placeholder="10 digits or SG-…"
              onChange={(event) => {
                lookupRevision.current += 1;
                setReference(event.target.value);
                setReservation(null);
                setDownloadStatus('idle');
                setCopied(false);
                setStatus('idle');
                setError('');
              }}
              autoComplete="off"
              spellCheck={false}
              required
              disabled={status === 'loading'}
            />
            <button type="submit" className="btn btn--primary" disabled={status === 'loading'}>{status === 'loading' ? 'Searching…' : 'Find booking'}</button>
          </div>
        </form>
        {receipts.length > 0 && !reservation && (
          <details open>
            <summary>Recent sightseeing bookings on this device</summary>
            {receipts.map(row => <p key={row.reference}>
              <button type="button" className="link-button" disabled={status === 'loading'}
                onClick={event => { setReference(row.reference); setCopied(false); lookup(event, row.reference); }}>
                {row.name} · {formatDate(row.date)} · {row.reference}
              </button>
            </p>)}
          </details>
        )}
        {error && <p className="reservation__error" role="alert">{error}</p>}
        {reservation && (
          <>
            <p className="reservation-lookup__found">Reservation <span className="mono">{reservation.reference}</span> · {tour ? 'Demo sightseeing booking' : reservation.status}</p>
            <button type="button" className="link-button" onClick={copyReference}>{copied === true ? 'Reference copied' : 'Copy reference'}</button>
            {copied === 'failed' && <span className="results__muted" role="status"> This browser blocked copying; select the reference and copy it by hand.</span>}
            {tour ? (
              <section>
                <h3>{reservation.name}</h3>
                <p>{reservation.destination} · {formatDate(reservation.date)} · {plural(reservation.travelers ?? 1, 'traveller')} · {reservation.supplier}</p>
                <p>{formatINR(reservation.price_inr)} · {reservation.source === 'snapshot' ? 'Recorded estimate' : 'Sample price'}</p>
                <p>No payment or live reservation was made.</p>
              </section>
            ) : <ReservationDetails reservation={reservation} />}
            <div className="reservation-dialog__actions">
              <button type="button" className="btn" onClick={downloadTrip} disabled={downloadStatus === 'loading'}>{downloadStatus === 'loading' ? 'Preparing…' : 'Download JSON'}</button>
              {downloadStatus === 'done' && <span role="status">Download started</span>}
            </div>
          </>
        )}
        <p className="reservation__live" aria-live="polite">{status === 'loading' ? 'Looking up your reservation…' : ''}</p>
    </ReservationModal>
  );
}
