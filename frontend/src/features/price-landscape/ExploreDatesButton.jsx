/**
 * price-landscape/ExploreDatesButton.jsx - the entry point next to the request form.
 *
 * Uses the SAME request the form would send (bookingStore.toRequestBody); there is no second
 * traveler model. Generating for a chosen date sets the form's start date and runs the normal
 * package generation, which saves a NEW package and opens it - an existing package is never
 * modified here.
 */

import { useEffect, useState } from 'react';
import { useStore } from '../../state/store.js';
import { bookingStore, closePanel, generatePackage, setField, toRequestBody } from '../../state/bookingStore.js';
import PriceLandscape from './PriceLandscape.jsx';

export default function ExploreDatesButton() {
  const form = useStore(bookingStore, (s) => s.form);
  const meta = useStore(bookingStore, (s) => s.meta);
  const panel = useStore(bookingStore, (s) => s.panel);
  const busy = useStore(bookingStore, (s) => s.submit.status === 'loading');
  const [trip, setTrip] = useState(null);
  const [snapshotMeta, setSnapshotMeta] = useState({ hadBudget: true });

  // Flexible dates work even when `start_date` is not chosen yet, when the heatmap shines most.
  const ready = Boolean(form.departure && form.country && form.nights && form.adults);
  const country = meta.data?.countries?.find(
    (c) => c.name.toLowerCase() === String(form.country).toLowerCase() || c.code === form.country);

  function buildSnapshot(sourceForm) {
    const body = toRequestBody(sourceForm);
    const hadBudget = body.budget != null && Number(body.budget) > 0;
    return {
      hadBudget,
      body: {
        ...body,
        start_date: body.start_date || meta.data?.allowed_dates?.first_night || '2027-04-01',
        budget: hadBudget ? body.budget : 350000,
      },
    };
  }

  // "Explore dates" in top nav OR Concierge flexible-dates action opens the same Price Landscape dialog
  useEffect(() => {
    if (panel === 'landscape' && ready && !busy && !trip) {
      const snap = buildSnapshot(form);
      setSnapshotMeta({ hadBudget: snap.hadBudget });
      setTrip(snap.body);
    }
  }, [busy, form, meta.data, panel, ready, trip]);

  function close() {
    if (bookingStore.getState().panel === 'landscape') closePanel();
    setTrip(null);
  }

  async function generateFor(date) {
    const latest = bookingStore.getState();
    if (latest.submit.status === 'loading') throw new Error('A holiday search is already running.');
    const latestBody = toRequestBody(latest.form);
    const quotedTrip = {
      ...latestBody,
      start_date: trip.start_date,
      ...(snapshotMeta.hadBudget ? {} : { budget: trip.budget }),
    };
    if (JSON.stringify(quotedTrip) !== JSON.stringify(trip)) {
      throw new Error('Trip details changed. Close and reopen flexible dates to see the updated prices.');
    }
    setField('start_date', date);
    if (latestBody.budget == null || Number(latestBody.budget) <= 0) {
      close();
      return;
    }
    const result = await generatePackage({ objective: 'MINIMUM_COST' });
    if (!result) {
      throw new Error(bookingStore.getState().submit.message ?? 'The holiday could not be generated.');
    }
    close();
  }

  return (
    <>
      <button
        type="button"
        className="btn pl-entry"
        disabled={!ready || busy}
        aria-describedby={ready ? undefined : 'pl-entry-hint'}
        onClick={() => {
          const snap = buildSnapshot(form);
          setSnapshotMeta({ hadBudget: snap.hadBudget });
          setTrip(snap.body); // a snapshot: editing the form does not refetch mid-browse
        }}
      >
        <svg className="pl-entry__icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <rect x="2.5" y="4" width="15" height="13.5" rx="2.5" stroke="currentColor" strokeWidth="1.6" />
          <path d="M2.5 8.5h15M6.5 2v3.5M13.5 2v3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          <circle cx="13" cy="13" r="1.6" fill="currentColor" />
        </svg>
        Explore flexible dates
        <span className="pl-entry__arrow" aria-hidden="true">→</span>
      </button>
      {!ready && (
        <span id="pl-entry-hint" className="pl-entry__hint">Fill in from, to, nights and adults to compare flexible dates.</span>
      )}
      {trip && (
        <PriceLandscape
          trip={trip}
          window={meta.data?.allowed_dates ?? null}
          countryName={country?.name}
          onClose={close}
          onGenerate={generateFor}
        />
      )}
    </>
  );
}
