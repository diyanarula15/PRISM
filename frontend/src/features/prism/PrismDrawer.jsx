import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useStore } from '../../state/store.js';
import { duration, amount, fit, groundOnly, MISSING, metricRows, visitNote } from './prismFormat.js';
import { Reasons, timeRange } from './PrismPlan.jsx';
import { dismissRipple, keepsLocks, loadPrismGroupOffers, previewPrismChange, prismStore, selectPrismPlan } from './prismState.js';
import { offerName, SupplierComparison, SupplierGroups, usable } from './PrismSupplier.jsx';
import '../AttractionDetails.css';
import { RippleImpact } from './RippleMotion.jsx';

function useDrawerFocus(dialog, close, opener, fallback) {
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const node = dialog.current;

    function onKeyDown(event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
      }
      if (event.key !== 'Tab') return;

      const controls = [...node.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), a[href], summary, [tabindex="0"]')]
        .filter((element) => !element.closest('[hidden]') &&
          (!element.closest('details:not([open])') || element.matches('summary')));
      const first = controls[0];
      const last = controls.at(-1);
      const active = document.activeElement;
      if ((!controls.includes(active)) || (event.shiftKey ? active === first : active === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    }

    function onFocus(event) {
      if (!node.contains(event.target)) node.focus({ preventScroll: true });
    }

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('focusin', onFocus);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('focusin', onFocus);
      document.body.style.overflow = previousOverflow;
      (opener?.isConnected ? opener : fallback.current)?.focus({ preventScroll: true });
    };
  }, [dialog, close, opener, fallback]);
}

function CompareMetrics({ data }) {
  return (
    <div className="prism-table-scroll" role="region" aria-label="Trip metrics comparison" tabIndex={0}>
      <table className="prism-table prism-table--metrics">
        <caption>Before and after</caption>
        <thead>
          <tr><th scope="col">Metric</th><th scope="col">Before</th><th scope="col">After</th><th scope="col">Change</th></tr>
        </thead>
        <tbody>
          {metricRows.map(([key, label, format, signed]) => (
            <tr key={key}>
              <th scope="row">{label}</th>
              <td>{format(data.before.metrics?.[key])}</td>
              <td>{format(data.after.metrics?.[key])}</td>
              <td>{signed(data.delta?.[key])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ScheduleSummary({ title, plan }) {
  return (
    <div>
      <h4>{title}</h4>
      <p className="attraction-details__note">Hotel · {offerName(plan.hotel, 'hotel')}</p>
      <ul className="results__reasons">
        {(plan.schedule ?? []).flatMap((day) => day.events.map((event) => (
          <li key={`${day.day}:${event.offer_id}`}>
            Day {day.day} · {timeRange(event)} · {event.name ?? MISSING} · {duration(event.travel_minutes)} travel
          </li>
        )))}
      </ul>
    </div>
  );
}

function RippleAlternatives({ alternatives, plan, apply, visit }) {
  const options = (alternatives ?? []).filter((option) => option.feasible && keepsLocks(option, plan));
  if (!options.length) return null;
  return (
    <section className="attraction-details__section">
      <h3>Feasible alternatives</h3>
      <ul className="prism-directory">
        {options.map((option) => (
          <li key={option.id}>
            <strong>{option.label}</strong>
            {visit && <p className="attraction-details__note">{visitNote(option, visit)}</p>}
            <p className="attraction-details__meta">
              {amount(option.metrics?.total)} · {duration(option.metrics?.travel_minutes)} travel · {fit(option.metrics?.fit_score)} fit
            </p>
            <p className="attraction-details__note">Hotel · {offerName(option.hotel, 'hotel')}</p>
            <p className="attraction-details__note">Experiences · {option.experiences?.map((offer) => offerName(offer, 'experience')).join(', ') || 'None scheduled'}</p>
            <Reasons items={option.explanations?.slice(0, 1)} />
            <button
              type="button"
              className="btn btn--small"
              aria-label={`Apply ${option.label}: ${offerName(option.hotel, 'hotel')} · ${amount(option.metrics?.total)}`}
              onClick={(event) => apply(option, `${option.label} applied.`, event.currentTarget)}
            >
              Apply plan
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function RippleView({ ripple, plan, offer, kind, apply, visit }) {
  if (ripple.status === 'loading') return <p role="status">Checking how this offer changes your trip…</p>;
  if (ripple.status === 'error') {
    return (
      <div>
        <p className="attraction-details__error" role="alert">{ripple.error}</p>
        <button type="button" className="btn" onClick={(event) => previewPrismChange(ripple.change, event.currentTarget)}>Retry preview</button>
      </div>
    );
  }
  const { data } = ripple;
  return (
    <>
      <section className="attraction-details__section" aria-label="Requested change">
        <h3>Requested offer</h3>
        <p className="prism-offer-title">{offerName(offer, kind)}</p>
        {visit && <p className="prism-visit">{visitNote(data.after, visit)}</p>}
        <RippleImpact before={data.before} after={data.after} changes={ripple.changes}
          origin={ripple.origin} runId={ripple.runId} />
        <details className="prism-details prism-impact-details" open>
          <summary>View detailed impact</summary>
          <CompareMetrics data={data} />
          {data.impact_deltas?.length > 0 && (
            <details className="prism-details">
              <summary>Structured entity impact deltas ({data.impact_deltas.length})</summary>
              <ul className="results__reasons">
                {data.impact_deltas.map((item, idx) => (
                  <li key={`${item.stable_entity_id}-${item.delta_category}-${idx}`}>
                    <strong>{item.delta_category.replace(/_/g, ' ')}</strong>
                    {item.previous_value || item.updated_value ? `: ${item.previous_value ?? MISSING} → ${item.updated_value ?? MISSING}` : ''}
                    {Number.isFinite(item.numeric_delta) ? ` (${item.unit === 'INR' ? amount(item.numeric_delta) : `${item.numeric_delta} ${item.unit || ''}`})` : ''}
                    {' '}<code>{item.reason_code}</code>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {data.explanations?.length > 0 && <details className="prism-details">
            <summary>Why these metrics changed</summary>
            <Reasons items={data.explanations} />
          </details>}
          <details className="prism-details">
            <summary>Schedule comparison · {plan.hotel?.destination || 'local'} time</summary>
            <div className="prism-schedules">
              <ScheduleSummary title="Before" plan={data.before} />
              <ScheduleSummary title="After" plan={data.after} />
            </div>
          </details>
        </details>
      </section>
      <RippleAlternatives alternatives={data.alternatives} plan={plan} apply={apply} visit={visit} />
    </>
  );
}

export default function PrismDrawer({ drawer, plan, discovery, close, fallback }) {
  const ripple = useStore(prismStore, (state) => state.ripple);
  const groupOffersStatus = useStore(prismStore, (state) => state.groupOffersStatus);
  const { kind, opener } = drawer;
  const [groupId, setGroupId] = useState(drawer.groupId);
  const groups = (kind === 'hotel' ? discovery.hotel_groups : discovery.experience_groups) ?? [];
  const group = groups.find((item) => item.id === groupId);
  const offersReady = Boolean(group && Array.isArray(group.offers));
  const loadingGroup = Boolean(
    group && !offersReady && groupOffersStatus?.groupId === group.id && groupOffersStatus?.status !== 'error',
  );
  const groupError = Boolean(
    group && !offersReady && groupOffersStatus?.groupId === group.id && groupOffersStatus?.status === 'error',
  );

  useEffect(() => {
    if (group && !Array.isArray(group.offers)) {
      loadPrismGroupOffers(kind, group.id);
    }
  }, [kind, group]);

  const replacement = drawer.replaceOfferId ?? (kind === 'experience'
    ? group?.offers?.find((offer) => plan.selection.experience_offer_ids.includes(offer.id))?.id
    : undefined);
  const isPreview = ripple.status !== 'idle';
  const previewRun = ripple.runId;
  const offer = group?.offers?.find((item) => item.id === ripple.change?.offer_id);
  const dialog = useRef(null);
  const body = useRef(null);
  const title = useRef(null);
  const previewOpener = useRef(null);
  const titleId = useId();

  // Only preview a verified member of this attraction. The user must explicitly
  // apply it, just as when opening a supplier comparison from the timeline.
  const visit = drawer.visit?.offerId && drawer.visit.groupId === groupId ? drawer.visit : null;
  const requested = visit && group?.offers?.find((item) => item.id === visit.offerId);
  const blocked = visit && offersReady && (!requested || !usable(requested));
  const previewed = useRef(false);
  useEffect(() => {
    if (previewed.current || !requested || blocked || requested.id === replacement) return;
    previewed.current = true;
    previewPrismChange({
      change_kind: 'experience', offer_id: requested.id,
      ...(replacement && { replace_offer_id: replacement }),
    });
  }, [requested, blocked, replacement]);

  useDrawerFocus(dialog, close, opener, fallback);
  useLayoutEffect(() => {
    body.current.scrollTop = 0;
    if (!isPreview && previewOpener.current?.isConnected) {
      previewOpener.current.focus();
      previewOpener.current = null;
    } else {
      title.current.focus({ preventScroll: true });
    }
  }, [groupId, isPreview, previewRun]);

  function preview(change, trigger) {
    previewOpener.current = trigger;
    previewPrismChange(change, trigger);
  }

  function apply(candidate, notice, trigger) {
    if (selectPrismPlan(candidate, notice, trigger)) close();
  }

  const destination = discovery?.preferences?.destination || 'Bali';
  return createPortal((
    <>
      <div className="attraction-details__backdrop" aria-hidden="true" onClick={close} />
      <aside className="attraction-details prism-drawer" ref={dialog} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <header className="attraction-details__header">
          <div className="attraction-details__titles">
            <h2 className="attraction-details__title" id={titleId} ref={title} tabIndex={-1}>
              {isPreview ? 'Ripple Preview' : 'Supplier X-Ray'}
            </h2>
            <p className="attraction-details__sub">{group?.name ?? (kind === 'hotel' ? `${destination} hotels` : `${destination} experiences`)}</p>
            <p className="attraction-details__sub">{groundOnly}</p>
          </div>
          <button type="button" className="attraction-details__close" aria-label="Close" onClick={close}>✕</button>
        </header>
        <div className="attraction-details__body" ref={body} aria-busy={ripple.status === 'loading'}>
          <div hidden={isPreview}>
            {blocked && (
              <p className="prism-visit" role="status">
                Your selected offer is unavailable for this trip. Check the other offers or change the trip dates.
              </p>
            )}
            {group ? (
              offersReady ? (
                <SupplierComparison key={group.id} kind={kind} group={group} plan={plan} replaceOfferId={replacement} preview={preview} />
              ) : groupError ? (
                <section className="attraction-details__section">
                  <p className="attraction-details__error" role="alert">{groupOffersStatus.error}</p>
                  <button type="button" className="btn btn--small" onClick={() => loadPrismGroupOffers(kind, group.id)}>
                    Retry loading offers
                  </button>
                </section>
              ) : (
                <p className="results__muted" role="status">
                  {loadingGroup ? 'Loading supplier offers…' : 'Preparing supplier offers…'}
                </p>
              )
            ) : (
              <SupplierGroups key={`${destination}:${kind}`} destination={destination} kind={kind} groups={groups} plan={plan} selectGroup={setGroupId} />
            )}
          </div>
          {isPreview && <RippleView ripple={ripple} plan={plan} offer={offer} kind={kind} apply={apply} visit={visit} />}
        </div>
        {(isPreview || group) && (
          <footer className="prism-drawer__footer">
            {isPreview ? (
              <button type="button" className="btn" onClick={dismissRipple}>Back to supplier offers</button>
            ) : (
              <button type="button" className="btn" onClick={() => setGroupId(undefined)}>
                {kind === 'hotel' ? 'Browse all hotels' : 'Browse all experiences'}
              </button>
            )}
            {ripple.status === 'ready' && (
              <button
                type="button"
                className="btn btn--primary"
                disabled={!ripple.data.after.feasible || !keepsLocks(ripple.data.after, plan)}
                onClick={(event) => apply(ripple.data.after, `Change applied to your ${destination} trip.`, event.currentTarget)}
              >
                Apply change
              </button>
            )}
          </footer>
        )}
      </aside>
    </>
  ), document.body);
}
