import { Fragment, lazy, memo, Suspense, useEffect, useId, useState } from 'react';
import { useStore } from '../../state/store.js';
import { hotelStop, joinsHoliday, journeyHref, linkStay, chooseHotelHref, useJourney } from '../../state/journey.js';
import TourActions from '../sightseeing/TourActions.jsx';
import SupplierTag from '../SupplierTag.jsx';
import { addDays } from '../price-landscape/dateUtils.js';
import { formatDate, formatDay, humanize, plural } from '../format.js';
import BookingConfirmation from '../reservations/BookingConfirmation.jsx';
import ReservationModal from '../reservations/ReservationModal.jsx';
import {
  amount, clock, duration, MISSING, metricRows, signedAmount, signedDuration, signedFit,
} from './prismFormat.js';
import {
  clearPrismBookingError,
  confirmCurrentPrismTrip,
  itineraryRevision,
  keepsLocks,
  loadPrismCatalogueStatus,
  loadSavedPrismTrips,
  openPrismContent,
  openSavedPrismTrip,
  prismStore,
  revalidateCurrentPrismTrip,
  revertCurrentPrismTrip,
  sameSelection,
  saveCurrentPrismTrip,
  selectPrismPlan,
  togglePrismLock,
} from './prismState.js';
import '../package-options/PackageOptions.css';
import RealityCheckPanel from './RealityCheckPanel.jsx';
import { AnimatedMetric } from './RippleMotion.jsx';

const StayGravityMap = lazy(() => import('./StayGravityMap.jsx'));

export function Reasons({ items }) {
  if (!items?.length) return null;
  return (
    <ul className="results__reasons">
      {[...new Set(items)].map((item) => <li key={item}>{item}</li>)}
    </ul>
  );
}

export const PlanChoices = memo(function PlanChoices({ options, plan, recommended }) {
  const booked = useStore(prismStore, (state) => state.savedItinerary?.status === 'BOOKED' || state.booking?.status === 'confirmed');
  const choices = (options ?? []).filter((option) => option.feasible);
  if (booked) return null;
  const hasLocks = plan.selection.locked_offer_ids?.length > 0;
  if (!choices.length) return null;
  const lowestTotal = Math.min(...choices.map((option) => option.metrics?.total).filter(Number.isFinite));
  const highestFit = Math.max(...choices.map((option) => option.metrics?.fit_score).filter(Number.isFinite));

  return (
    <section className="prism-choices" aria-labelledby="prism-choices-title">
      <h3 className="eyebrow" id="prism-choices-title">Feasible plans</h3>
      {hasLocks && <p className="results__muted">Choose a plan that keeps every locked offer.</p>}
      <ul className={`package-options__grid package-options__grid--${choices.length} prism-choices__list`}>
        {choices.map((option) => {
          const selected = sameSelection(option, plan);
          const blocked = !keepsLocks(option, plan);
          const aboveLowest = Number.isFinite(option.metrics?.total) ? option.metrics.total - lowestTotal : null;
          const tradeoff = aboveLowest === 0 ? 'Lowest ground trip total' :
            Number.isFinite(aboveLowest) ? `${amount(aboveLowest)} above the lowest total` : '';
          const bestFit = option.metrics?.fit_score === highestFit;
          return (
            <li key={option.id} className="package-options__item">
              <article className="option-card">
                <header className="option-card__head">
                  <h4 className="option-card__title">{option.label}</h4>
                  {sameSelection(option, recommended) && <span className="option-card__badge">Recommended</span>}
                </header>
                <p className="option-card__total">{amount(option.metrics?.total)}</p>
                <p className="option-card__meta">{duration(option.metrics?.travel_minutes)} transit</p>
                <p className="option-card__meta">{option.hotel?.canonical_name ?? option.hotel?.name ?? MISSING}</p>
                {Boolean(option.experiences?.length) && (
                  <p className="option-card__meta">{option.experiences.slice(0, 2).map((offer) => offer.display_name ?? offer.name ?? MISSING).join(' · ')}</p>
                )}
                {choices.length > 1 && tradeoff && (
                  <p className="option-card__meta">{tradeoff}{bestFit && ' · Highest preference fit'}</p>
                )}
                <div className="option-card__actions">
                  <button
                    type="button"
                    className="btn btn--small"
                    aria-label={`Select ${option.label}`}
                    aria-pressed={selected}
                    disabled={blocked}
                    onClick={(event) => selectPrismPlan(option, `${option.label} selected.`, event.currentTarget)}
                  >
                    {selected ? 'Selected' : 'Select plan'}
                  </button>
                </div>
              </article>
            </li>
          );
        })}
      </ul>
    </section>
  );
});

function CatalogueProvenance() {
  const catalogue = useStore(prismStore, (state) => state.catalogue);
  const info = catalogue.data;

  return (
    <details
      className="prism-details"
      onToggle={(event) => {
        if (event.currentTarget.open && catalogue.status !== 'loading') {
          loadPrismCatalogueStatus();
        }
      }}
    >
      <summary>Catalogue provenance &amp; storage</summary>
      {catalogue.status === 'loading' && !info && <p className="results__muted">Loading persisted catalogue metadata…</p>}
      {catalogue.status === 'error' && <p className="results__muted" role="alert">{catalogue.error}</p>}
      {info && (
        <dl className="rows">
          <dt>Storage</dt><dd>{humanize(info.storage)} (rev {info.catalogue_revision})</dd>
          <dt>Data mode</dt><dd>{info.data_modes?.length ? info.data_modes.map(humanize).join(', ') : MISSING}</dd>
          <dt>Canonical properties</dt><dd>{info.counts?.canonical_properties ?? MISSING}</dd>
          <dt>Room groups</dt><dd>{info.counts?.room_groups ?? MISSING}</dd>
          <dt>Experience groups</dt><dd>{info.counts?.experience_groups ?? MISSING}</dd>
          <dt>Active offers</dt><dd>{(info.counts?.active_hotel_offers ?? 0) + (info.counts?.active_experience_offers ?? 0)}</dd>
          <dt>Offer versions</dt><dd>{info.counts?.offer_versions ?? MISSING}</dd>
          <dt>Quarantined records</dt><dd>{info.counts?.quarantined_records ?? 0}</dd>
          <dt>Saved PRISM plans</dt><dd>{info.counts?.saved_itineraries ?? 0}</dd>
          {info.counts?.destinations != null && <><dt>Destinations</dt><dd>{info.counts.destinations}</dd></>}
          {info.counts?.suppliers != null && <><dt>Suppliers</dt><dd>{info.counts.suppliers}</dd></>}
          {(info.counts?.hotel_rate_quotes != null || info.counts?.experience_quotes != null) && (
            <><dt>Dated quotes</dt><dd>{((info.counts.hotel_rate_quotes ?? 0) + (info.counts.experience_quotes ?? 0)).toLocaleString('en-IN')}</dd></>
          )}
          {info.counts?.operational_events != null && <><dt>Operational events</dt><dd>{info.counts.operational_events.toLocaleString('en-IN')}</dd></>}
        </dl>
      )}
    </details>
  );
}

function SavedTripsDisclosure() {
  const savedTrips = useStore(prismStore, (state) => state.savedTrips);
  const savedItinerary = useStore(prismStore, (state) => state.savedItinerary);
  return (
    <details
      className="prism-details"
      onToggle={(event) => {
        if (event.currentTarget.open) loadSavedPrismTrips();
      }}
    >
      <summary>Saved PRISM itineraries{savedTrips.length ? ` (${savedTrips.length})` : ''}</summary>
      {!savedTrips.length ? (
        <p className="results__muted">No saved PRISM itineraries yet. Click &ldquo;Save trip&rdquo; to persist edits across reloads.</p>
      ) : (
        <ul className="results__reasons">
          {savedTrips.map((item) => (
            <li key={item.itinerary_id}>
              <button
                type="button"
                className="attraction-link"
                onClick={() => openSavedPrismTrip(item.itinerary_id)}
              >
                {item.name}
              </button>
              {' · '}{item.destination} · {amount(item.total_inr)} · rev #{itineraryRevision(item)}
              {savedItinerary?.itinerary_id === item.itinerary_id && ' (active)'}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

function downloadJsonFile(filename, data) {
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

function ConfirmPrismModal({ plan, preferences, onClose, onConfirmed }) {
  const booking = useStore(prismStore, (state) => state.booking);
  const [travelerName, setTravelerName] = useState('');
  const [ackOverBudget, setAckOverBudget] = useState(false);
  const total = plan.metrics?.total;
  const budget = preferences.budget;
  const overBudget = Number.isFinite(total) && Number.isFinite(budget) && total > budget;
  const busy = booking.status === 'confirming';
  const hotel = plan.hotel;
  const nights = Math.max(1, Number(preferences.days || 1) - 1);
  const endDate = plan.schedule?.at(-1)?.date;

  const submitConfirm = async (acceptPriceChange = false) => {
    if (busy || (overBudget && !ackOverBudget)) return;
    const receipt = await confirmCurrentPrismTrip({
      travelerName,
      acknowledgeOverBudget: ackOverBudget,
      acceptPriceChange,
    });
    if (receipt) {
      onConfirmed?.(receipt);
      onClose();
    }
  };

  return (
    <ReservationModal
      titleId="prism-confirm-title"
      onClose={() => { clearPrismBookingError(); onClose(); }}
      closeDisabled={busy}
    >
      <button
        className="reservation-dialog__close"
        type="button"
        aria-label="Close booking review"
        onClick={() => { clearPrismBookingError(); onClose(); }}
        disabled={busy}
      >
        ×
      </button>
      <p className="eyebrow">Final review · Hotels &amp; stays (no flights)</p>
      <h2 id="prism-confirm-title">Book &amp; confirm this stay?</h2>
      <p>
        {plural(preferences.days, 'day')} ({plural(nights, 'night')}) in {preferences.destination},{' '}
        {formatDate(preferences.start_date)}{endDate ? ` – ${formatDate(endDate)}` : ''}
      </p>
      <dl className="reservation-review__facts">
        <div><dt>Hotel</dt><dd>{hotel?.canonical_name ?? hotel?.name ?? MISSING}</dd></div>
        {hotel?.room?.name && <div><dt>Room</dt><dd>{hotel.room.name}</dd></div>}
        <div><dt>Guests</dt><dd>{plural(preferences.adults, 'adult')}</dd></div>
        <div><dt>Experiences</dt><dd>{plural(plan.experiences?.length ?? 0, 'activity', 'activities')}</dd></div>
        <div><dt>Ground total</dt><dd>{amount(total)}</dd></div>
        <div><dt>Budget</dt><dd>{amount(budget)}</dd></div>
        {overBudget && (
          <div className="is-over">
            <dt>Over budget by</dt>
            <dd>{amount(total - budget)}</dd>
          </div>
        )}
      </dl>
      <section className="reservation-review__included" aria-label="Included in this ground stay">
        <h3>Price breakdown (no flights)</h3>
        <dl className="rows">
          <dt>Accommodation</dt><dd>{amount(plan.metrics?.accommodation)}</dd>
          <dt>Experiences</dt><dd>{amount(plan.metrics?.activities)}</dd>
          <dt>Local ground transport</dt><dd>{amount(plan.metrics?.transport)}</dd>
        </dl>
      </section>
      <div className="field" style={{ marginTop: '0.75rem' }}>
        <label className="field__label" htmlFor="prism-traveler-name">Lead guest name (optional)</label>
        <input
          id="prism-traveler-name"
          type="text"
          className="field__control"
          maxLength={120}
          placeholder="e.g. Aarav Sharma"
          value={travelerName}
          disabled={busy}
          onChange={(e) => setTravelerName(e.target.value)}
        />
      </div>
      <p className="results__muted" style={{ marginTop: '0.6rem' }}>
        Quotes are revalidated live against the supplier catalogue before confirming. Once booked, this stay is locked and gets a 10-digit reference you can open in &ldquo;Find booking&rdquo;.
      </p>
      <p className="reservation-dialog__note">Simulated ground-only booking · flights not included · confirmation is immediate.</p>
      {overBudget && (
        <label className="reservation-review__ack">
          <input
            type="checkbox"
            checked={ackOverBudget}
            onChange={(event) => setAckOverBudget(event.target.checked)}
          />
          I understand this stay is over my budget and want to proceed.
        </label>
      )}
      {booking.error && <p className="reservation__error" role="alert">{booking.error}</p>}
      <div className="reservation-dialog__actions">
        <button
          type="button"
          className="btn"
          onClick={() => { clearPrismBookingError(); onClose(); }}
          disabled={busy}
        >
          Go back
        </button>
        {booking.priceChanged ? (
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => submitConfirm(true)}
            disabled={busy || (overBudget && !ackOverBudget)}
          >
            {busy ? 'Confirming…' : 'Accept updated price & book'}
          </button>
        ) : (
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => submitConfirm(false)}
            disabled={busy || (overBudget && !ackOverBudget)}
          >
            {busy ? 'Confirming…' : 'Confirm & book stay'}
          </button>
        )}
      </div>
      <p className="reservation__live" aria-live="polite">{busy ? 'Revalidating quotes and confirming your stay…' : ''}</p>
    </ReservationModal>
  );
}

function PriceAndFit({ plan, preferences, optimalityScope, solverStats, supplierTrust, motion, booked, onOpenConfirm }) {
  const total = plan.metrics?.total;
  const budget = preferences.budget;
  const hasAmounts = Number.isFinite(total) && Number.isFinite(budget);
  const savedItinerary = useStore(prismStore, (state) => state.savedItinerary);
  const persistence = useStore(prismStore, (state) => state.persistence);
  const savedRev = itineraryRevision(savedItinerary);
  const trustEntries = Object.entries(supplierTrust ?? {})
    .filter(([, info]) => Number.isFinite(info?.trust_score))
    .sort((a, b) => b[1].trust_score - a[1].trust_score);
  const scopeLabel = optimalityScope === 'restricted_candidate_set'
    ? 'Pre-filtered frontier'
    : optimalityScope === 'timeout_limited'
      ? 'Best found, not proven'
      : 'Exact optimum';

  return (
    <aside className="pkg__aside" aria-label="Price and preference fit">
      <section>
        <h3 className="eyebrow">Ground trip total</h3>
        <p className={`budget__total${motion?.changes.metrics.total ? ' prism-ripple-value' : ''}`}>
          <AnimatedMetric from={motion?.before.metrics.total} to={total} format={amount} runId={motion?.id} delay={250} />
          {Number.isFinite(motion?.changes.metrics.total?.delta) && <span className="prism-metric-delta">
            {metricRows.find(([key]) => key === 'total')[3](motion.changes.metrics.total.delta)}
          </span>}
        </p>
        {hasAmounts && (
          <div className="meter" aria-hidden="true">
            <div className="meter__fill" style={{ width: `${Math.min(total / budget, 1) * 100}%` }} />
          </div>
        )}
        <dl className="rows">
          <dt>Budget</dt><dd>{amount(budget)}</dd>
          <dt>Budget left</dt><dd className={motion?.changes.metrics.total ? 'prism-ripple-value' : undefined}>
            <AnimatedMetric from={motion && Number.isFinite(motion.before.metrics.total) ? budget - motion.before.metrics.total : null}
              to={hasAmounts ? budget - total : null} format={amount} runId={motion?.id} delay={250} />
          </dd>
          {metricRows.filter(([key]) => key !== 'total').map(([key, label, format, signed]) => (
            <Fragment key={key}><dt>{label}</dt><dd className={motion?.changes.metrics[key] ? 'prism-ripple-value' : undefined}>
              <AnimatedMetric from={motion?.before.metrics[key]} to={plan.metrics?.[key]} format={format} runId={motion?.id} delay={250} />
              {Number.isFinite(motion?.changes.metrics[key]?.delta) && <span className="prism-metric-delta">
                {signed(motion.changes.metrics[key].delta)}
              </span>}
            </dd></Fragment>
          ))}
        </dl>
        <p className="results__muted">Transit totals cover round trips and chained same-day legs between your hotel and outings.</p>
        <div className="prism-buttons" style={{ marginTop: '0.75rem' }}>
          {!booked && (
            <button
              type="button"
              className="btn btn--small btn--primary"
              disabled={persistence.status === 'saving'}
              onClick={onOpenConfirm}
            >
              Book &amp; confirm stay
            </button>
          )}
          {!booked && (
            <button
              type="button"
              className="btn btn--small"
              disabled={persistence.status === 'saving'}
              onClick={() => saveCurrentPrismTrip()}
            >
              {persistence.status === 'saving'
                ? 'Saving…'
                : savedItinerary
                  ? `Saved · rev #${savedRev}`
                  : 'Save trip'}
            </button>
          )}
          {booked && savedItinerary?.booking_reference && (
            <span className="prism-chip prism-chip--match">
              Booked · Ref {savedItinerary.booking_reference}
            </span>
          )}
          {savedItinerary && !booked && (
            <button
              type="button"
              className="btn btn--small"
              disabled={persistence.status === 'revalidating'}
              onClick={() => revalidateCurrentPrismTrip()}
            >
              {persistence.status === 'revalidating' ? 'Checking…' : 'Revalidate quotes'}
            </button>
          )}
          {savedItinerary && !booked && Number.isInteger(savedRev) && savedRev > 1 && (
            <button
              type="button"
              className="btn btn--small"
              disabled={persistence.status === 'reverting'}
              onClick={() => revertCurrentPrismTrip(savedRev - 1)}
            >
              Revert to rev #{savedRev - 1}
            </button>
          )}
        </div>
        {persistence.error && <p className="prism-error" role="alert" style={{ marginTop: '0.5rem' }}>{persistence.error}</p>}
        {persistence.revalidation && (
          <p className="attraction-details__meta" style={{ marginTop: '0.5rem' }}>
            Revalidation: {persistence.revalidation.all_valid
              ? 'All pinned quotes valid.'
              : `${persistence.revalidation.changed_count ?? 1} quote/availability change(s) found.`}
          </p>
        )}
      </section>
      {trustEntries.length > 0 && (
        <details className="prism-details">
          <summary>Supplier Trust Radar ({trustEntries.length} suppliers)</summary>
          <dl className="rows">
            {trustEntries.map(([name, info]) => (
              <Fragment key={name}>
                <dt>{name}</dt>
                <dd>{Math.round(info.trust_score * 100)}% (n={info.sample_size}{info.low_sample ? ', low sample' : ''})</dd>
              </Fragment>
            ))}
          </dl>
        </details>
      )}
      <details className="prism-details">
        <summary>Why this plan fits{plan.travel_dna_summary?.active ? ' · Travel DNA' : ''}</summary>
        {optimalityScope && <p className="results__muted">Search scope: {scopeLabel}</p>}
        {plan.travel_dna_summary?.score_meaning && (
          <p className="results__muted" style={{ marginTop: '0.35rem' }}>
            {plan.travel_dna_summary.score_meaning}
          </p>
        )}
        {plan.explanation_bundle?.pricing_reconciliation?.formula && (
          <p className="attraction-details__meta" style={{ marginTop: '0.35rem' }}>
            <strong>Reconciled total:</strong> {plan.explanation_bundle.pricing_reconciliation.formula}
          </p>
        )}
        {plan.explanation_bundle?.hard_constraint_outcomes?.length > 0 && (
          <div className="prism-explain-block">
            <p className="eyebrow">Hard constraints checked</p>
            <div className="prism-chip-row">
              {plan.explanation_bundle.hard_constraint_outcomes.map((hc) => (
                <span
                  key={`${hc.code}-${hc.label}`}
                  className={`prism-chip ${hc.status === 'passed' ? 'prism-chip--match' : hc.status === 'violated' ? 'prism-chip--different' : 'prism-chip--warn'}`}
                  title={hc.detail}
                >
                  {hc.status === 'passed' ? 'Pass' : hc.status === 'violated' ? 'Conflict' : 'Unknown'}: {hc.label}
                </span>
              ))}
            </div>
          </div>
        )}
        {plan.travel_dna_summary?.hard_constraints_active?.length > 0 && !plan.explanation_bundle?.hard_constraint_outcomes?.length && (
          <div className="prism-chip-row" style={{ margin: '0.4rem 0' }}>
            {plan.travel_dna_summary.hard_constraints_active.map((label) => (
              <span key={label} className="prism-chip prism-chip--match">{label}</span>
            ))}
          </div>
        )}
        <Reasons items={plan.explanations} />
        {plan.travel_dna_summary?.contributions?.length > 0 ? (
          <dl className="rows">
            {plan.travel_dna_summary.contributions.map((item) => (
              <Fragment key={item.key}>
                <dt title={item.detail}>{item.label}</dt>
                <dd>{item.earned} / {item.max_points}</dd>
              </Fragment>
            ))}
          </dl>
        ) : Boolean(Object.keys(plan.score_breakdown ?? {}).length) && (
          <dl className="rows">
            {Object.entries(plan.score_breakdown).map(([key, value]) => (
              <Fragment key={key}>
                <dt>{humanize(key)}</dt><dd>{value ?? MISSING}</dd>
              </Fragment>
            ))}
          </dl>
        )}
        {plan.explanation_bundle?.tradeoff_vs_alternatives?.length > 0 && (
          <div className="prism-explain-block">
            <p className="eyebrow">Exact trade-offs vs other plans</p>
            <ul className="results__reasons">
              {plan.explanation_bundle.tradeoff_vs_alternatives.map((tr) => (
                <li key={tr.compared_plan_id}>{tr.summary}</li>
              ))}
            </ul>
          </div>
        )}
        {plan.explanation_bundle?.missing_or_weak_evidence?.length > 0 && (
          <div className="prism-explain-block">
            <p className="eyebrow">Weak or missing evidence (not fabricated)</p>
            <ul className="results__reasons">
              {plan.explanation_bundle.missing_or_weak_evidence.map((mw) => (
                <li key={mw.field}>
                  <strong>{humanize(mw.field)} ({mw.status}):</strong> {mw.detail}
                </li>
              ))}
            </ul>
          </div>
        )}
        {plan.explanation_bundle?.audit_trace && (
          <details className="prism-details" style={{ marginTop: '0.5rem' }}>
            <summary>Inspection &amp; version trace</summary>
            <dl className="rows">
              <dt>Plan ID</dt><dd><code>{plan.explanation_bundle.audit_trace.plan_id}</code></dd>
              <dt>Hotel offer ID</dt><dd><code>{plan.explanation_bundle.audit_trace.hotel_offer_id}</code></dd>
              <dt>Ranking / Match</dt>
              <dd>
                <code>{plan.explanation_bundle.audit_trace.ranking_version}</code> ·{' '}
                <code>{plan.explanation_bundle.audit_trace.match_algorithm_version}</code>
              </dd>
              <dt>Explanation fingerprint</dt>
              <dd><code>{plan.explanation_bundle.audit_trace.explanation_fingerprint}</code></dd>
              {plan.explanation_bundle.audit_trace.catalogue_revision != null && (
                <><dt>Catalogue rev</dt><dd>#{plan.explanation_bundle.audit_trace.catalogue_revision}</dd></>
              )}
              {solverStats?.solve_mode && (
                <>
                  <dt>Solve mode (#28)</dt>
                  <dd>
                    <code>{solverStats.solve_mode}</code>
                    {solverStats.reused_layers?.length ? ` (reused: ${solverStats.reused_layers.join(', ')})` : ''}
                  </dd>
                </>
              )}
              {solverStats?.input_fingerprint && (
                <><dt>Input fingerprint</dt><dd><code>{solverStats.input_fingerprint}</code></dd></>
              )}
            </dl>
          </details>
        )}
      </details>
      <SavedTripsDisclosure />
      <CatalogueProvenance />
    </aside>
  );
}

function LockOffer({ plan, offer, kind }) {
  const locked = plan.selection.locked_offer_ids?.includes(offer.id) ?? false;
  const labelName = offer.canonical_name ?? offer.display_name ?? offer.name;
  return (
    <button
      className="btn btn--small change-trigger"
      type="button"
      aria-label={`Lock ${kind}: ${labelName}`}
      aria-pressed={locked}
      onClick={() => togglePrismLock(offer.id)}
    >
      {locked ? `Unlock ${kind}` : `Lock ${kind}`}
    </button>
  );
}

function SupplierButton({ kind, offer, groups, open }) {
  const group = groups?.find((item) =>
    (offer.canonical_id && item.id === offer.canonical_id)
    || item.offer_ids?.includes(offer.id)
    || item.offers?.some(({ id }) => id === offer.id),
  );
  return (
    <button
      className="btn btn--small change-trigger"
      type="button"
      aria-haspopup="dialog"
      aria-label={`Swap & preview ripple: ${offer.canonical_name ?? offer.display_name ?? offer.name}`}
      onClick={(event) => open(event, kind, group?.id, kind === 'experience' ? offer.id : undefined)}
    >
      Swap & preview ripple
    </button>
  );
}

const Stay = memo(function Stay({ plan, preferences, groups, open, openContent, motion, booked = false }) {
  const [mapOpen, setMapOpen] = useState(false);
  const hotel = plan.hotel;
  if (!hotel) return null;
  const occupancy = hotel.room?.occupancy;
  const rooms = occupancy > 0 ? Math.ceil(preferences.adults / occupancy) : null;
  const nights = preferences.days - 1;
  const stayTitle = hotel.canonical_name ?? hotel.name ?? MISSING;
  const gravity = plan.stay_gravity;
  const trustPct = Number.isFinite(hotel.trust_score)
    ? `${Math.round(hotel.trust_score * 100)}%`
    : Number.isFinite(hotel.reliability)
      ? `${Math.round(hotel.reliability * 100)}%`
      : null;
  const trustLabelText = Number.isFinite(hotel.trust_score)
    ? `Trust Radar ${trustPct}${hotel.trust_low_sample ? ' (low sample)' : ''}`
    : trustPct
      ? `Trust Radar ${trustPct} (fixture baseline)`
      : null;
  const methodLabel = gravity?.estimation_method === 'stored_route_estimates'
    ? 'stored routes'
    : gravity?.estimation_method === 'hybrid_stored_and_haversine'
      ? 'stored + estimated routes'
      : 'estimated routes';
  return (
    <section className={`day prism-stay${motion?.changes.hotelChanged ? ' prism-ripple-card' : ''}`}
      data-ripple-entity="hotel" aria-labelledby="prism-stay-title">
      <header className="day__header">
        <span className="day__number">Your stay</span>
        <h3 className="day__title" id="prism-stay-title">{stayTitle}</h3>
        {motion?.changes.hotelChanged && <span className="prism-updated">Updated</span>}
      </header>
      <SupplierTag suppliers={groups?.find((group) => group.id === hotel.canonical_id)?.supplier_count} />
      <p className="event__detail">
        {[
          hotel.supplier ?? MISSING,
          hotel.room?.name ?? MISSING,
          rooms ? plural(rooms, 'room') : MISSING,
          plural(nights, 'night'),
          Number.isFinite(plan.metrics?.accommodation) ? `${amount(plan.metrics.accommodation)} stay total` : null,
          trustLabelText,
        ].filter(Boolean).join(' · ')}
      </p>
      {gravity && Number.isFinite(gravity.avg_road_km_to_activities) && (
        <p className="attraction-details__meta" style={{ marginTop: '0.25rem' }}>
          About {gravity.avg_road_km_to_activities} km ({Math.round(gravity.avg_one_way_minutes)} min) from your activities
        </p>
      )}
      {gravity && (gravity.activity_reachability?.length > 0 || gravity.daily_legs?.length > 0) && (
        <details
          className="prism-details prism-gravity-details"
          style={{ marginTop: '0.45rem' }}
          open={mapOpen}
          onToggle={(ev) => setMapOpen(ev.currentTarget.open)}
        >
          <summary>
            Stay Gravity map &amp; daily route legs
            {Number.isFinite(gravity.easy_count)
              ? ` (${gravity.easy_count} easy · ${gravity.moderate_count ?? 0} moderate · ${gravity.distant_count ?? 0} distant${gravity.unknown_count ? ` · ${gravity.unknown_count} unknown` : ''})`
              : ''}
          </summary>
          {mapOpen && (
            <p className="attraction-details__meta">{gravity.convenience_score}/100 location score ({methodLabel})</p>
          )}
          {mapOpen && (
            <Suspense fallback={<p className="results__muted" role="status">Loading Stay Gravity &amp; route map…</p>}>
              <StayGravityMap gravity={gravity} planLabel={stayTitle} />
            </Suspense>
          )}
        </details>
      )}
      <div className="prism-buttons">
        {!booked && <SupplierButton kind="hotel" offer={hotel} groups={groups} open={open} />}
        {!booked && <LockOffer kind="hotel" plan={plan} offer={hotel} />}
        {hotel.canonical_id && (
          <button
            type="button"
            className="btn btn--small change-trigger"
            aria-haspopup="dialog"
            onClick={(event) => {
              openContent?.(event.currentTarget);
              openPrismContent('hotel', hotel.canonical_id);
            }}
          >
            Property details &amp; amenities
          </button>
        )}
      </div>
    </section>
  );
});

export function timeRange(event) {
  return Number.isFinite(event.start_minute) && Number.isFinite(event.end_minute)
    ? `${clock(event.start_minute)}–${clock(event.end_minute)}`
    : MISSING;
}

const EMPTY_ACK = [];

const Schedule = memo(function Schedule({ plan, destination, groups, open, openContent, motion, booked = false }) {
  const { pkg } = useJourney();
  const acknowledged = useStore(
    prismStore,
    (state) => state.acknowledgedWarnings[plan?.id] ?? EMPTY_ACK,
  );
  const previousEvents = new Map((motion?.before.schedule ?? []).flatMap((day) => day.events).map((event) => [event.offer_id, event]));
  const changedIds = new Set(motion?.changes.activityIds ?? []);
  const activeSoftWarnings = (plan.reality_check?.warnings ?? []).filter(
    (w) => w.severity !== 'hard_violation' && !acknowledged.includes(w.id),
  );
  const warningsByDay = new Map();
  for (const w of activeSoftWarnings) {
    if (w.day != null) {
      warningsByDay.set(w.day, [...(warningsByDay.get(w.day) ?? []), w]);
    }
  }
  return (
    <ol className="days">
      {(plan.schedule ?? []).map((day) => {
        const dayWarnings = warningsByDay.get(day.day) ?? [];
        return (
          <li className="day" key={day.day}>
            <header className="day__header">
              <span className="day__number">Day {day.day}</span>
              <h4 className="day__title">{formatDay(day.date) || MISSING}</h4>
              {dayWarnings.length > 0 && (
                <span className="prism-chip prism-chip--different" title={dayWarnings.map((w) => w.title).join(' · ')}>
                  {plural(dayWarnings.length, 'comfort note')}
                </span>
              )}
            </header>
            {day.events?.length ? (
              <ol className="events">
                {day.events.map((event) => {
                  const offer = plan.experiences?.find(({ id }) => id === event.offer_id);
                  const previous = previousEvents.get(event.offer_id);
                  const changed = changedIds.has(event.offer_id);
                  return (
                    <li className={`event prism-event${changed ? ' prism-ripple-card' : ''}`} key={event.offer_id}
                      data-ripple-entity={event.offer_id}>
                      <div className="event__time">
                        <AnimatedMetric from={previous?.start_minute} to={event.start_minute} format={clock} runId={motion?.id} delay={350} />
                        –<AnimatedMetric from={previous?.end_minute} to={event.end_minute} format={clock} runId={motion?.id} delay={350} />
                      </div>
                      <div className="event__body">
                        <p className="event__name"><span className="event__tag">Visit</span>{event.name ?? MISSING}</p>
                        {changed && <span className="prism-updated">Updated</span>}
                        <ul className="event__facts">
                          <li>{offer?.supplier ?? MISSING}</li>
                          {Number.isFinite(event.scheduled_total_price) && (
                            <li>Dated quote {amount(event.scheduled_total_price)}</li>
                          )}
                          <li>Round-trip / leg transit <AnimatedMetric from={previous?.travel_minutes} to={event.travel_minutes}
                            format={duration} runId={motion?.id} delay={350} /></li>
                          <li>{offer?.transfers === true && event.transport_cost === 0 ? 'Transport included' : <>
                            Transport <AnimatedMetric from={previous?.transport_cost} to={event.transport_cost}
                              format={amount} runId={motion?.id} delay={350} />
                          </>}</li>
                        </ul>
                        <SupplierTag suppliers={groups?.find((group) => group.id === offer?.canonical_id)?.supplier_count} />
                        {offer && !booked && joinsHoliday({ source: 'catalogue', destination }, pkg) && (
                          <TourActions joinOnly tour={{ source: 'catalogue', destination, offer_id: offer.id, group_id: offer.canonical_id,
                            name: offer.display_name ?? offer.name, supplier: offer.supplier, date: event.scheduled_date ?? day.date }} />
                        )}
                        {offer && (
                          <div className="prism-buttons">
                            {!booked && <SupplierButton kind="experience" offer={offer} groups={groups} open={open} />}
                            {!booked && <LockOffer kind="experience" plan={plan} offer={offer} />}
                            {offer.canonical_id && (
                              <button
                                type="button"
                                className="btn btn--small change-trigger"
                                aria-haspopup="dialog"
                                onClick={(ev) => {
                                  openContent?.(ev.currentTarget);
                                  openPrismContent('experience', offer.canonical_id);
                                }}
                              >
                                Experience details
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ol>
            ) : <p className="event__detail">Free time</p>}
          </li>
        );
      })}
    </ol>
  );
});

const LAST_RIPPLE_ROWS = [
  ['total', 'Trip total', signedAmount],
  ['accommodation', 'Accommodation', signedAmount],
  ['activities', 'Experiences', signedAmount],
  ['transport', 'Ground transport', signedAmount],
  ['travel_minutes', 'Travel time', signedDuration],
  ['fit_score', 'Preference fit', signedFit],
  ['mandatory_fees', 'Mandatory fees', signedAmount],
];

function LastRippleChip() {
  const lastRipple = useStore(prismStore, (state) => state.lastRipple);
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();
  if (!lastRipple) return null;
  const { delta, summary } = lastRipple;
  const rows = LAST_RIPPLE_ROWS.filter(([key]) => Number.isFinite(delta?.[key]));
  const total = Number.isFinite(delta?.total) ? signedAmount(delta.total) : 'unknown';
  return (
    <div className="prism-last-ripple">
      <button
        type="button"
        className="prism-chip prism-chip--match"
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => setExpanded((value) => !value)}
      >
        Last ripple impact: Total {total}
      </button>
      {expanded && (
        <div id={panelId} className="prism-last-ripple__panel">
          {summary && <p className="results__muted">{summary}</p>}
          {rows.length ? (
            <ul className="results__reasons">
              {rows.map(([key, label, format]) => <li key={key}>{label}: {format(delta[key])}</li>)}
            </ul>
          ) : <p className="results__muted">No metric deltas were reported for this change.</p>}
        </div>
      )}
    </div>
  );
}

function staySummary(saved) {
  const { preferences } = saved;
  const plan = saved.plan ?? saved.plan_snapshot;
  return {
    id: saved.itinerary_id, name: saved.name, destination: preferences.destination,
    start: preferences.start_date, days: preferences.days,
    adults: preferences.adults, offers: saved.selection?.experience_offer_ids, reference: saved.booking_reference,
    hotel: plan?.hotel?.canonical_name ?? plan?.hotel?.name ?? saved.name,
    total: saved.confirmed_total_inr ?? saved.total_inr ?? plan?.metrics?.total,
  };
}

function HolidayConnection({ plan, preferences, saved }) {
  const { pkg, stay } = useJourney();
  const persistence = useStore(prismStore, state => state.persistence);
  const stop = hotelStop(preferences.destination, pkg);
  const linked = Boolean(saved && stay?.id === saved.itinerary_id);
  const busy = ['saving', 'revalidating', 'reverting'].includes(persistence.status);
  const end = addDays(preferences.start_date, preferences.days - 1);
  const mismatch = pkg && !pkg.stops.some(stop => stop.city === preferences.destination &&
    preferences.start_date >= (stop.check_in || pkg.start) && end <= (stop.check_out || pkg.end));

  useEffect(() => {
    if (!linked) return;
    const next = staySummary(saved);
    if (Object.keys(next).some(key => next[key] !== stay[key])) linkStay(next);
  }, [linked, saved, stay]);

  async function attach() {
    const itinerary = saved && persistence.status !== 'error' ? saved : await saveCurrentPrismTrip();
    if (itinerary && prismStore.getState().plan === plan) linkStay(staySummary(itinerary));
  }

  return (
    <section className="prism-visit" aria-label="Holiday connection">
      <div>
        <strong>{linked ? 'Linked to your holiday' : stop ? `For your ${pkg.country} holiday` : 'Keep this stay with your holiday'}</strong>
        <p className="results__muted">{stop ? 'Use this hotel and any of these tours in your holiday, or keep the whole plan as a separate stay.'
          : 'This plan has a separate booking. Linking keeps your package hotel and total unchanged.'}</p>
        {!stop && mismatch && <p role="status">The destination or dates fall outside your holiday. Keep this as an alternative.</p>}
      </div>
      <div className="prism-buttons">
        {stop && plan.hotel && <a className="btn btn--small btn--primary" href={chooseHotelHref(plan.hotel, preferences.destination, pkg)}>Use this hotel in my holiday</a>}
        {!linked && <button type="button" className="btn btn--small" disabled={busy}
          onClick={attach}>{busy ? 'Saving…' : stay ? 'Replace linked stay' : stop ? 'Keep as separate stay' : 'Add to holiday'}</button>}
        <a className="btn btn--small" href={journeyHref('legacy')}>{pkg ? 'Return to holiday' : 'Build my holiday'}</a>
        <a className="btn btn--small" href={journeyHref('sightseeing', { destination: preferences.destination, date: preferences.start_date })}>Sightseeing →</a>
      </div>
    </section>
  );
}

export function PlanView({ plan, discovery, open, openContent, motion }) {
  const savedItinerary = useStore(prismStore, (state) => state.savedItinerary);
  const booking = useStore(prismStore, (state) => state.booking);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [justConfirmedRef, setJustConfirmedRef] = useState(null);
  const { preferences, hotel_groups: hotels, experience_groups: experiences } = discovery;
  const endDate = plan.schedule?.at(-1)?.date;
  const reference = booking?.receipt?.reference ?? savedItinerary?.booking_reference ?? null;
  const booked = Boolean(reference || savedItinerary?.status === 'BOOKED');
  const receiptTotal = booking?.receipt?.total_inr ?? savedItinerary?.confirmed_total_inr ?? plan.metrics?.total;
  const receiptConfirmedAt = booking?.receipt?.confirmed_at ?? savedItinerary?.confirmed_at;

  const exportBookedStay = () => {
    if (!reference) return;
    const doc = booking?.receipt?.trip ?? savedItinerary?.trip ?? {
      reference,
      destination: preferences.destination,
      preferences,
      plan,
    };
    downloadJsonFile(`prism-reservation-${reference}.json`, doc);
  };

  return (
    <>
      {confirmOpen && (
        <ConfirmPrismModal
          plan={plan}
          preferences={preferences}
          onClose={() => setConfirmOpen(false)}
          onConfirmed={(receipt) => setJustConfirmedRef(receipt?.reference ?? null)}
        />
      )}
      <div className="prism-plan-head">
        <h3 className="day__title">{plan.label}</h3>
        <p className="pkg__facts">
          <span>{formatDate(preferences.start_date)}{endDate && ` – ${formatDate(endDate)}`}</span>
          <span>{plural(preferences.adults, 'adult')}</span>
          <span>{booked ? 'Booked · ground-only stay' : 'Feasible · within budget'}</span>
        </p>
        <LastRippleChip />
      </div>
      {plan.feasible && <HolidayConnection plan={plan} preferences={preferences} saved={savedItinerary} />}
      {reference && (
        <BookingConfirmation
          reference={reference}
          total={receiptTotal}
          confirmedAt={receiptConfirmedAt}
          onExport={exportBookedStay}
          autoFocus={justConfirmedRef === reference}
          eyebrow="Stay confirmed · Ground-only (no flights)"
          heading={`Your ${preferences.destination} stay is booked`}
        />
      )}
      <div className="pkg__grid">
        <PriceAndFit
          plan={plan}
          preferences={preferences}
          optimalityScope={discovery.optimality_scope}
          solverStats={discovery.solver_stats}
          supplierTrust={discovery.supplier_trust}
          motion={motion}
          booked={booked}
          onOpenConfirm={() => setConfirmOpen(true)}
        />
        <div className="pkg__main">
          {plan.contextual_observations?.length > 0 && (
            <details className="prism-details" style={{ marginBottom: '0.75rem' }}>
              <summary>Simulated local advisories ({plan.contextual_observations.length})</summary>
              <ul className="results__reasons">
                {plan.contextual_observations.map((ob, idx) => (
                  <li key={`${ob.observation_type}-${idx}`}>
                    [{humanize(ob.observation_type)} · {ob.severity}] {ob.advisory || ob.condition}
                    {ob.is_synthetic ? ' (simulated sample context)' : ''}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {!booked && (
            <section className="prism-supplier" aria-labelledby="prism-supplier-title">
              <h3 className="eyebrow" id="prism-supplier-title">Supplier X-Ray</h3>
              <div className="prism-buttons">
                <button type="button" className="btn" aria-haspopup="dialog" onClick={(event) => open(event, 'hotel')}>
                  Browse hotels
                </button>
                <button type="button" className="btn" aria-haspopup="dialog" onClick={(event) => open(event, 'experience')}>
                  Browse experiences
                </button>
              </div>
              <p className="results__muted">Locks keep selected offers when you change this trip.</p>
            </section>
          )}
          <Stay plan={plan} preferences={preferences} groups={hotels} open={open} openContent={openContent} motion={motion} booked={booked} />
          <RealityCheckPanel plan={plan} plans={discovery.plans} />
          <h3 className="eyebrow">Day by day · {preferences.destination || 'Bali'} local time</h3>
          <Schedule plan={plan} destination={preferences.destination} groups={experiences} open={open} openContent={openContent} motion={motion} booked={booked} />
        </div>
      </div>
    </>
  );
}
