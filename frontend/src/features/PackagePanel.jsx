import HolidayLinks from './HolidayLinks.jsx';
import { useJourney } from '../state/journey.js';

import { Fragment, Suspense, lazy, useEffect, useRef, useState } from 'react';
import { useStore } from '../state/store.js';
import { exportReservation } from '../services/reservationsApi.js';
import PlaneButton from './PlaneButton.jsx';
import {
  backToOptions,
  bookingStore,
  canGoBackToOptions,
  acceptCityPlan,
  dismissChangeNotice,
  exportCurrentPackage,
  generatePackage,
  openChange,
  openPackage,
  openPanel,
  packageIdFromUrl,
  retryResult,
  searchAlternative,
  startNewSearch,
} from '../state/bookingStore.js';
import ChangeDrawer from './ChangeDrawer.jsx';
import DelayRescue from './DelayRescue.jsx';
import AttractionDetails from './AttractionDetails.jsx';
import HotelDetails from './HotelDetails.jsx';
import PhotoCredits from './PhotoCredits.jsx';
import DayTimeline from './DayTimeline.jsx';
import HolidaySuppliers, { useHolidaySuppliers } from './HolidaySuppliers.jsx';
import ItineraryRipple from './ItineraryRipple.jsx';
import ItineraryConcierge from './quick-request/ItineraryConcierge.jsx';
import SaveTripButton from './saved-trips/SaveTripButton.jsx';
import PackageOptions from './package-options/PackageOptions.jsx';
import ConfirmHoliday from './reservations/ConfirmHoliday.jsx';
import BookingConfirmation from './reservations/BookingConfirmation.jsx';
import { formatDate, formatINR, formatSignedINR, formatTime, formatTravelers, humanize, plural, scrollToPlanner } from './format.js';
const TripMap = lazy(() => import('./trip-map/TripMap.jsx'));
const ExplorerAtlas = lazy(() => import('./atlas/ExplorerAtlas.jsx'));
const PRICE_ROWS = [
  ['flights', 'Flights'],
  ['hotels', 'Hotels'],
  ['airport_transfers', 'Airport transfers'],
  ['intercity_transfers', 'Transfers between cities'],
  ['attractions', 'Attractions'],
];

function Notice({ eyebrow, title, children }) {
  return (
    <div className="results__notice">
      <p className="eyebrow">{eyebrow}</p>
      <h2 className="results__title" id="results-title">
        {title}
      </h2>
      {children}
    </div>
  );
}

function Reasons({ reasons }) {
  if (!reasons?.length) return null;
  return (
    <ul className="results__reasons">
      {reasons.map((reason) => (
        <li key={reason}>{reason}</li>
      ))}
    </ul>
  );
}

function EditTrip({ label = 'Edit the trip' }) {
  return (
    <button type="button" className="btn" onClick={scrollToPlanner}>
      {label}
    </button>
  );
}

/** Back to the options list this package was chosen from (only shown when there is one). */
function BackToOptions() {
  const canGoBack = useStore(bookingStore, canGoBackToOptions);
  const count = useStore(bookingStore, (s) => s.optionsBack?.response?.options?.length ?? 0);
  if (!canGoBack) return null;
  return (
    <button type="button" className="btn back-to-options" onClick={backToOptions}>
      <span aria-hidden="true">←</span> Back to all {count > 1 ? `${count} ` : ''}options
    </button>
  );
}

/** Leave this package (it stays saved, reopen it with its id) and start a fresh search. */
function NewSearch({ label = 'Search a new trip' }) {
  return (
    <button
      type="button"
      className="btn new-search"
      onClick={() => {
        startNewSearch();
        scrollToPlanner();
      }}
    >
      {label}
    </button>
  );
}

const KIND_LABEL = { START_DATE: 'Different start date', DEPARTURE: 'Different departure city', NIGHTS: 'Different length' };

/**
 * Why no (affordable) holiday was found: the backend's explanation. A reason is worded as the
 * cause only when it blocked every option (scope ALL / REQUEST); partial ones are listed apart.
 */
function Explanation({ explanation, fallbackReasons }) {
  if (!explanation) return <Reasons reasons={fallbackReasons} />;
  // A reason the summary already states word for word is not listed again.
  const summary = explanation.summary ?? '';
  const main = explanation.reasons.filter((r) => r.scope !== 'SOME' && !summary.includes(r.message));
  const partial = explanation.reasons.filter((r) => r.scope === 'SOME');
  return (
    <div className="explanation">
      {explanation.summary && <p className="explanation__summary">{explanation.summary}</p>}
      {main.length > 0 && (
        <ul className="results__reasons">
          {main.map((r) => (
            <li key={`${r.code}:${r.message}`}>{r.message}</li>
          ))}
        </ul>
      )}
      {partial.length > 0 && (
        <details className="explanation__partial">
          <summary>What else ruled out some options</summary>
          <ul>
            {partial.map((r) => (
              <li key={`${r.code}:${r.message}`}>{r.message}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

/** "If you change X you'll find one": the nearest one-field changes that do have a holiday. */
function Alternatives({ maxTotal = null, title = 'Nearest trips that work' }) {
  const alternatives = useStore(bookingStore, (s) => s.alternatives);
  const submit = useStore(bookingStore, (s) => s.submit);
  const busy = submit.status === 'loading';
  if (alternatives.status === 'idle') return null;
  if (alternatives.status === 'loading') {
    return <p className="alternatives__status" aria-live="polite">Looking for the nearest trip that works…</p>;
  }
  if (alternatives.status === 'error') {
    return <p className="alternatives__status">Could not look for nearby trips: {alternatives.error}</p>;
  }
  // over budget: only show changes that actually cost less than the cheapest trip for this search
  const suggestions = (alternatives.data?.suggestions ?? []).filter(
    (s) => maxTotal == null || s.min_total_inr < maxTotal,
  );
  if (!suggestions.length && maxTotal != null) return null;
  if (!suggestions.length) {
    return (
      <p className="alternatives__status">
        No trip works within a week of this date, from another departure city, or with a few nights more or less.
        Try another country or fewer travelers.
      </p>
    );
  }
  return (
    <section className="alternatives" aria-labelledby="alternatives-title">
      <h3 className="eyebrow" id="alternatives-title">{title}</h3>
      <ul className="alternatives__list">
        {suggestions.map((s) => (
          <li key={`${s.kind}:${s.change.to}`} className="alternatives__item">
            <span className="alternatives__kind">{KIND_LABEL[s.kind] ?? humanize(s.kind)}</span>
            <span className="alternatives__label">{s.label}</span>
            <span className="alternatives__price">
              <span className="alternatives__from">from</span> <strong>{formatINR(s.min_total_inr)}</strong>
              {!s.within_budget && <span className="is-over"> · over budget</span>}
            </span>
            <button
              type="button"
              className="btn btn--small btn--primary"
              disabled={busy}
              onClick={() => searchAlternative(s)}
            >
              Search this trip
            </button>
          </li>
        ))}
      </ul>
      <p className="alternatives__note">Prices are the cheapest complete holiday for that search, already checked by the planner.</p>
    </section>
  );
}

function Route({ pkg }) {
  return (
    <ol className="route" aria-label="Route">
      <li className="route__stop route__stop--home">{pkg.departure.city}</li>
      {pkg.city_plan.map((stay) => (
        <li key={stay.stay_id} className="route__stop">
          <strong>{stay.city}</strong> · {plural(stay.nights, 'night')}
        </li>
      ))}
      <li className="route__stop route__stop--home">{pkg.departure.city}</li>
    </ol>
  );
}

function OverBudget({ response }) {
  const explanation = response.explanation;
  return (
    <div className="notice" role="status">
      <p className="notice__eyebrow">Over budget</p>
      {explanation ? (
        <>
          <p className="notice__title">{explanation.headline}.</p>
          <p>{explanation.summary} It is shown below.</p>
        </>
      ) : response.cheapest_total_inr != null ? (
        <>
          <p className="notice__title">No package fits your budget.</p>
          <p>
            The cheapest package that follows every travel rule costs{' '}
            <strong>{formatINR(response.cheapest_total_inr)}</strong>,{' '}
            <strong>{formatINR(response.shortfall_inr)}</strong> over your budget. It is shown below.
          </p>
        </>
      ) : (
        <>
          <p className="notice__title">This package is over your budget.</p>
          <p>
            It costs <strong>{formatINR(response.package.total_inr)}</strong>,{' '}
            <strong>{formatINR(response.shortfall_inr)}</strong> more than your budget.
          </p>
        </>
      )}
      <Reasons reasons={response.suggestions} />
      <Alternatives maxTotal={response.cheapest_total_inr ?? response.package?.total_inr} title="Cheaper searches nearby" />
      <div className="notice__actions">
        <EditTrip />
      </div>
    </div>
  );
}

function OvernightWaitNotice({ warnings, editable }) {
  const waits = (warnings ?? []).filter((w) => w.code === 'OVERNIGHT_AIRPORT_WAIT');
  if (!waits.length) return null;
  return (
    <div className="notice overnight-warning" role="status" aria-label="Overnight airport wait warning">
      <p className="notice__eyebrow">Overnight airport wait</p>
      {waits.map((w, idx) => (
        <div key={`${w.item_id || 'wait'}-${idx}`}>
          <p className="notice__title">
            {(() => {
              const land = w.arrival_time || formatTime(w.landing_local);
              const pick = w.pickup_time || formatTime(w.pickup_local);
              return land && pick
                ? `Airport wait from ${land} to ${pick} while your hotel night is paid`
                : 'Overnight wait at the airport before your transfer';
            })()}
          </p>
          <p>{w.message}</p>
          {editable && w.item_id && (
            <div className="notice__actions">
              <button
                type="button"
                className="btn btn--small btn--primary"
                onClick={() => openChange({
                  kind: 'airport_transfer',
                  item_id: w.item_id,
                  label: 'Change arrival airport transfer',
                })}
              >
                {Number.isFinite(w.same_day_extra_inr)
                  ? `Switch to same-day transfer (+${formatINR(w.same_day_extra_inr)})`
                  : 'Switch to same-day transfer'}
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function Budget({ budget }) {
  const ripple = useStore(bookingStore, (s) => s.itineraryRipple);
  const delta = ripple?.started ? ripple.totalDelta : null;
  const share = Math.min(budget.total_inr / Math.max(budget.budget_inr, 1), 1);
  return (
    <section aria-labelledby="budget-title">
      <h3 className="eyebrow" id="budget-title">
        Total
      </h3>
      <p className={`budget__total${delta ? ` is-rippling is-rippling--${ripple.id % 2}` : ''}`}>
        {formatINR(budget.total_inr)}
        {delta ? <span className="budget__delta">{formatSignedINR(delta)}</span> : null}
      </p>
      <div className="meter" aria-hidden="true">
        <div className={`meter__fill${budget.within_budget ? '' : ' meter__fill--over'}`} style={{ width: `${share * 100}%` }} />
      </div>
      <dl className="rows">
        <dt>Budget</dt>
        <dd>{formatINR(budget.budget_inr)}</dd>
        {budget.within_budget ? (
          <>
            <dt>Left</dt>
            <dd>{formatINR(budget.remaining_inr)}</dd>
          </>
        ) : (
          <>
            <dt className="is-over">Over budget by</dt>
            <dd className="is-over">{formatINR(budget.over_budget_inr)}</dd>
          </>
        )}
      </dl>
    </section>
  );
}

function Prices({ pricing }) {
  return (
    <section aria-labelledby="prices-title">
      <h3 className="eyebrow" id="prices-title">
        Price breakdown
      </h3>
      <dl className="rows">
        {PRICE_ROWS.map(([key, label]) => (
          <Fragment key={key}>
            <dt>{label}</dt>
            <dd>{formatINR(pricing[key])}</dd>
          </Fragment>
        ))}
        <dt className="rows__total">Total</dt>
        <dd className="rows__total">{formatINR(pricing.total_inr)}</dd>
      </dl>
    </section>
  );
}

function ExportButton() {
  const exporting = useStore(bookingStore, (s) => s.exporting);
  const busy = exporting.status === 'loading';
  return (
    <div className="export">
      <PlaneButton label="Export JSON" busyLabel="Preparing…" busy={busy} onClick={exportCurrentPackage} />
      <p className="export__status" aria-live="polite">
        {exporting.status === 'done' && `Downloaded ${exporting.name}`}
        {exporting.status === 'error' && <span className="is-over">{exporting.error}</span>}
      </p>
    </div>
  );
}

function SavedAs({ pkg }) {
  const [copied, setCopied] = useState(false);
  const id = pkg.id ?? pkg.package_id;
  if (!id) return null;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  // Saved trips can reopen the package by ID. Copy gives the full value.
  return (
    <p className="results__muted">
      Package ID{' '}
      <span className="mono" title={id}>
        {id.slice(0, 8)}…
      </span>{' '}
      ·{' '}
      <button type="button" className="link-button" onClick={copy} aria-label={`Copy package ID ${id}`}>
        {copied ? 'Copied' : 'Copy ID'}
      </button>
    </p>
  );
}

function ChangeNotice() {
  const notice = useStore(bookingStore, (s) => s.change.notice);
  if (!notice) return null;
  return (
    <p className="change-notice" role="status">
      {notice}{' '}
      <button type="button" className="link-button" onClick={dismissChangeNotice}>
        Dismiss
      </button>
    </p>
  );
}

function PackageView({ response, receipt, justConfirmed, onConfirmed }) {
  const pkg = response.package;
  const [reviewOpen, setReviewOpen] = useState(false);
  const [atlasOpen, setAtlasOpen] = useState(false);
  const suppliers = useHolidaySuppliers(pkg);
  const [exportingReservation, setExportingReservation] = useState(false);
  const [exportError, setExportError] = useState('');
  const reference = pkg.booking_reference ?? receipt?.reference;
  const exportBooked = async () => {
    if (!reference || exportingReservation) return;
    setExportingReservation(true);
    setExportError('');
    try {
      await exportReservation(reference);
    } catch (error) {
      setExportError(error.message);
    } finally {
      setExportingReservation(false);
    }
  };
  return (
    <div className="pkg">
      <ChangeNotice />
      <ItineraryRipple />
      <ChangeDrawer />
      <DelayRescue />
      <AttractionDetails />
      <HotelDetails />
      {atlasOpen && <Suspense fallback={<p role="status">Opening your atlas…</p>}><ExplorerAtlas key={`${pkg.id}:${pkg.version}`} pkg={pkg}
        onClose={() => setAtlasOpen(false)}
        onReload={() => { setAtlasOpen(false); openPackage(pkg.id); }}
        onApplied={(updated) => { acceptCityPlan(updated); setAtlasOpen(false); }} /></Suspense>}
      {reviewOpen && <ConfirmHoliday pkg={pkg} onClose={() => setReviewOpen(false)} onConfirmed={(conf) => { setReviewOpen(false); onConfirmed(conf); }}
        onReload={() => { setReviewOpen(false); openPackage(pkg.id); }} />}
      <header className="pkg__header pkg__header--map">
        <div>
        <p className="eyebrow">Your holiday package</p>
        <h2 className="pkg__title" id="results-title">
          {plural(pkg.nights, 'night')} in {pkg.country}
        </h2>
        <p className="pkg__facts">
          <span>
            {formatDate(pkg.start_date)} – {formatDate(pkg.end_date)}
          </span>
          <span>{formatTravelers(pkg.travelers)}</span>
          <span>
            From {pkg.departure.city} ({pkg.departure.airport})
          </span>
        </p>
        <Route pkg={pkg} />
        <div className="pkg__header-actions">
          <BackToOptions />
          {pkg.status === 'PLANNED' && <button type="button" className="btn" aria-haspopup="dialog" onClick={() => setAtlasOpen(true)}>
            <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round">
              <path d="M2 6l7-3 6 3 7-3v15l-7 3-6-3-7 3zM9 3v15m6-12v15" />
            </svg>
            Explore &amp; Change Cities
          </button>}
          <NewSearch />
        </div>
        </div>
        <Suspense fallback={null}><TripMap pkg={pkg} /></Suspense>
      </header>

      <HolidayLinks days={pkg.days} />
      {response.status === 'OVER_BUDGET' && pkg.status !== 'BOOKED' && !reference && (
        <OverBudget response={response} />
      )}

      {reference && (
        <BookingConfirmation
          reference={reference}
          total={receipt?.total_inr ?? pkg.total_inr}
          confirmedAt={receipt?.confirmed_at ?? (pkg.status === 'BOOKED' ? pkg.updated_at : undefined)}
          onExport={exportBooked}
          busy={exportingReservation}
          autoFocus={justConfirmed}
        />
      )}

      <OvernightWaitNotice warnings={pkg.warnings} editable={pkg.status === 'PLANNED'} />

      {pkg.status === 'PLANNED' && (
        <ItineraryConcierge pkg={pkg} onOpenAtlas={() => setAtlasOpen(true)} />
      )}

      <div className="pkg__grid">
        <aside className="pkg__aside" aria-label="Price and budget">
          <Budget budget={pkg.budget} />
          <Prices pricing={pkg.pricing} />
          {pkg.status === 'PLANNED' && (
            <div className="confirm-booking">
              <button type="button" className="btn btn--primary" onClick={() => setReviewOpen(true)}>Confirm Holiday</button>
              <p>Confirm this saved itinerary when you are ready to book.</p>
            </div>
          )}
          <SaveTripButton key={pkg.id ?? pkg.package_id} pkg={pkg} onViewSaved={() => openPanel('saved')} />
          {reference && (
            <p className="export__status" aria-live="polite">
              {exportingReservation && 'Preparing itinerary…'}
              {exportError && <span className="is-over">{exportError}</span>}
            </p>
          )}
          <ExportButton />
          <SavedAs pkg={pkg} />
        </aside>
        <section className="pkg__main" aria-labelledby="days-title">
          <h3 className="eyebrow" id="days-title">
            Day by day · all times local
          </h3>
          <HolidaySuppliers result={suppliers} editable={pkg.status === 'PLANNED'} />
          <DayTimeline days={pkg.days} editable={pkg.status === 'PLANNED'} suppliers={suppliers} />
          <PhotoCredits />
        </section>
      </div>
    </div>
  );
}

function Content({ result, receipt, justConfirmed, onConfirmed }) {
  const { status, response } = result;
  switch (status) {
    case 'SEARCHING':
    case 'OPTIONS':
      return <PackageOptions />; // pick your trip: several complete options, nothing saved yet
    case 'LOADING':
      return (
        <Notice eyebrow="Your package" title="Loading your holiday…">
          <p className="mono results__muted">{result.packageId}</p>
        </Notice>
      );
    case 'NOT_FOUND':
      return (
        <Notice eyebrow="Your package" title="Package not found">
          <p>{result.error}</p>
          <p className="mono results__muted">{result.packageId}</p>
          <div className="results__actions">
            <EditTrip label="Plan a new trip" />
          </div>
        </Notice>
      );
    case 'ERROR':
      return (
        <Notice eyebrow="Your package" title="Could not load this package">
          <p>{result.error}</p>
          <div className="results__actions">
            <button type="button" className="btn btn--primary" onClick={retryResult}>
              Try again
            </button>
            <EditTrip label="Plan a new trip" />
          </div>
        </Notice>
      );
    case 'INFEASIBLE':
      return (
        <Notice
          eyebrow="No package possible"
          title={response.explanation?.headline ?? 'No holiday package can be built for this trip'}
        >
          {!response.explanation && <p>Every package must follow all travel rules. This request cannot, because:</p>}
          <Explanation explanation={response.explanation} fallbackReasons={response.reasons} />
          <Alternatives />
          <div className="results__actions">
            <EditTrip />
            <NewSearch label="Start a new search" />
          </div>
        </Notice>
      );
    case 'SEARCH_INCOMPLETE':
      return (
        <Notice
          eyebrow="Search incomplete"
          title={response.explanation?.headline ?? 'The search stopped before it could finish'}
        >
          <p>{response.explanation?.summary ?? 'This is not a proof that no package exists.'}</p>
          <Reasons reasons={response.reasons} />
          <div className="results__actions">
            <button type="button" className="btn btn--primary" onClick={generatePackage}>
              Try again
            </button>
            <EditTrip />
          </div>
        </Notice>
      );
    default:
      return response?.package ? <PackageView response={response} receipt={receipt} justConfirmed={justConfirmed} onConfirmed={onConfirmed} /> : null;
  }
}

/** @returns {JSX.Element | null} */
export default function PackagePanel() {
  const result = useStore(bookingStore, (s) => s.result);
  const ref = useRef(null);
  const [receipt, setReceipt] = useState(null);
  const [confirmedPkgId, setConfirmedPkgId] = useState(null);

  useEffect(() => {
    // Opening a holiday by its address lands on it at once: a smooth scroll is cut short while the page is still loading.
    // DayTimeline scrolls instead when the link names one visit or day.
    if (window.location.hash === '#holiday-links') document.getElementById('holiday-links')?.scrollIntoView?.({ block: 'start' });
    else if (result.focus > 0 && !bookingStore.getState().claraHighlight.date) ref.current?.scrollIntoView({ behavior: result.focus === 1 && packageIdFromUrl() ? 'instant' : 'smooth', block: 'start' });
  }, [result.focus]);

  const { stay, tours } = useJourney();
  useEffect(() => {
    if (window.location.hash === '#holiday-links' && result.status === 'EMPTY') {
      document.getElementById('holiday-links')?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [result.status]);
  if (result.status === 'EMPTY') return stay || tours.length ? (
    <div className="results"><HolidayLinks /></div>
  ) : null;
  return (
    <section
      ref={ref}
      className="results"
      id="holiday"
      aria-labelledby="results-title"
      aria-busy={result.status === 'LOADING'}
    >
      {result.status === 'OPTIONS' && <HolidayLinks />}
      <Content
        result={result}
        receipt={receipt?.package_id === result.packageId ? receipt : null}
        justConfirmed={Boolean(confirmedPkgId && confirmedPkgId === result.packageId)}
        onConfirmed={(confirmation) => {
          if (bookingStore.getState().result.response?.package?.id !== result.packageId) return;
          setReceipt(confirmation);
          setConfirmedPkgId(result.packageId);
          openPackage(result.packageId);
        }}
      />
    </section>
  );
}
