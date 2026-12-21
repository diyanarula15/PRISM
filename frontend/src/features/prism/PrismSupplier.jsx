import { useEffect, useMemo, useState } from 'react';
import { useStore } from '../../state/store.js';
import { searchPrismCatalogueExperiences, searchPrismCatalogueHotels } from '../../services/prismApi.js';
import { prismStore, setPreferredAmenity, VERIFIED_AMENITY_OPTIONS } from './prismState.js';
import { humanize, plural } from '../format.js';
import { amount, clock, duration, fit, MISSING } from './prismFormat.js';
import { Reasons } from './PrismPlan.jsx';

const show = (value) => value === '' || value == null ? MISSING : value;
const yesNo = (value) => value === true ? 'Yes' : value === false ? 'No' : MISSING;
const list = (items) => Array.isArray(items) ? items.join(', ') || 'None listed' : MISSING;
const percent = (value) => Number.isFinite(value) ? `${Math.round(value * 100)}%` : MISSING;
const quality = (value) => Number.isFinite(value) ? `${value} / 5` : MISSING;
export const usable = (offer) => offer.eligible === true && offer.available === true && Number.isFinite(offer.total_price);

export function offerName(offer, kind) {
  const title = kind === 'hotel'
    ? (offer?.canonical_name ?? offer?.display_name ?? offer?.name ?? MISSING)
    : (offer?.display_name ?? offer?.name ?? MISSING);
  return [title, kind === 'hotel' && offer?.room?.name, offer?.supplier].filter(Boolean).join(' · ');
}

const DIRECTORY_PAGE_SIZE = 10;
const QUERY_DEBOUNCE_MS = 200;

// A null summary price is authoritative even after the X-Ray offers are loaded.
function directoryPrice(group, kind) {
  let price = group.from_price;
  let unit = group.from_price_unit;
  if (price === undefined) {
    for (const offer of group.offers ?? []) {
      if (usable(offer) && (price === undefined || offer.total_price < price)) {
        price = offer.total_price;
        unit = offer.pricing_unit;
      }
    }
  }
  if (!Number.isFinite(price)) {
    return group.unavailable_reason || 'No eligible offers for these dates and preferences.';
  }
  const label = kind === 'hotel' ? 'per room per night' : unit === 'per_group' ? 'per group' : 'per adult';
  return `From ${amount(price)} ${label}`;
}

// The catalogue determines relevance. Prices and eligibility always come from the dated discovery.
function useDirectoryPage({ kind, groups, destination, q, amenity, page }) {
  const [response, setResponse] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const filtered = Boolean(q || amenity);
  const byId = useMemo(() => filtered ? new Map(groups.map((g) => [g.id, g])) : null, [filtered, groups]);
  const filters = useMemo(() => filtered ? {
    destination, q, ...(kind === 'hotel' && { amenity }),
    ids_only: true, limit: DIRECTORY_PAGE_SIZE, offset: page * DIRECTORY_PAGE_SIZE,
  } : null, [filtered, destination, kind, q, amenity, page]);

  useEffect(() => {
    if (!filters) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    const search = kind === 'hotel' ? searchPrismCatalogueHotels : searchPrismCatalogueExperiences;
    const timer = setTimeout(async () => {
      try {
        const { items, total } = await search(filters, { signal });
        if (!Number.isSafeInteger(total) || total < 0 || !Array.isArray(items)) throw new Error('Invalid catalogue page');
        const ids = items.map((item) => kind === 'hotel' ? item.canonical_id : item.experience_group_id);
        if (!signal.aborted) setResponse({ filters, attempt, ids, total });
      } catch {
        if (!signal.aborted) setResponse({ filters, attempt, error: true });
      }
    }, filters.q && page === 0 ? QUERY_DEBOUNCE_MS : 0);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [filters, kind, page, attempt]);

  if (!filters) {
    const offset = page * DIRECTORY_PAGE_SIZE;
    return { total: groups.length, visible: groups.slice(offset, offset + DIRECTORY_PAGE_SIZE) };
  }
  if (response?.filters !== filters || response.attempt !== attempt) return { loading: true, visible: [] };
  if (response.error) return { retry: () => setAttempt((value) => value + 1), visible: [] };
  const visible = response.ids.map((id) => byId.get(id)).filter(Boolean);
  const changed = visible.length !== response.ids.length || (page > 0 && !visible.length);
  return { total: response.total, visible, changed };
}

export function SupplierGroups({ kind, groups, plan, selectGroup, destination = plan.hotel?.destination }) {
  const preferredAmenity = useStore(prismStore, (state) => state.preferredAmenity || '');
  const [query, setQuery] = useState('');
  const amenityFilter = kind === 'hotel' ? preferredAmenity : '';
  const [page, setPage] = useState(0);
  const ids = [plan.selection.hotel_offer_id, ...plan.selection.experience_offer_ids];
  const { loading, retry, total, visible, changed } = useDirectoryPage({
    kind, groups, destination, q: query.trim(), amenity: amenityFilter, page,
  });
  const pageCount = Math.ceil((total ?? 0) / DIRECTORY_PAGE_SIZE);

  return (
    <section className="attraction-details__section">
      <h3>{kind === 'hotel' ? 'Hotel properties' : 'Experience groups'}{total !== undefined && ` (${total})`}</h3>
      <div className="prism-operator-filters" style={{ marginBottom: '0.75rem' }}>
        <div className="field">
          <label className="field__label" htmlFor={`prism-filter-${kind}`}>
            Filter {kind === 'hotel' ? 'hotels' : 'experiences'}
          </label>
          <input
            id={`prism-filter-${kind}`}
            type="search"
            maxLength={200}
            className="field__control"
            value={query}
            placeholder={kind === 'hotel' ? 'Search by hotel name, alias, neighborhood, or supplier…' : 'Search by attraction or supplier…'}
            onChange={(event) => { setQuery(event.target.value); setPage(0); }}
          />
        </div>
        {kind === 'hotel' && (
          <div className="field">
            <label className="field__label" htmlFor="prism-filter-verified-amenity">
              Verified amenity filter
            </label>
            <select
              id="prism-filter-verified-amenity"
              className="field__control"
              value={amenityFilter}
              onChange={(event) => { setPreferredAmenity(event.target.value); setPage(0); }}
            >
              <option value="">All hotels</option>
              {VERIFIED_AMENITY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>Verified {opt.label}</option>
              ))}
            </select>
          </div>
        )}
      </div>
      {loading && <p className="attraction-details__meta" role="status">Searching supplier offers…</p>}
      {retry && (
        <div role="alert" className="attraction-details__error">
          Could not search supplier offers.{' '}
          <button type="button" className="btn btn--small" onClick={retry}>Retry</button>
        </div>
      )}
      {changed && (
        <p className="attraction-details__note" role="status">
          The catalogue changed. Run your trip search again for updated offers.
        </p>
      )}
      {!changed && total === 0 && <p className="attraction-details__note">No supplier offers match this filter.</p>}
      <ul className="prism-directory">
        {visible.map((group) => {
          const offers = group.offers ?? [];
          const inPlan = (group.offer_ids?.some((id) => ids.includes(id)))
            || offers.some((offer) => ids.includes(offer.id))
            || group.id === plan.hotel?.canonical_id;
          const supplierCount = Number.isFinite(group.supplier_count)
            ? group.supplier_count
            : new Set(offers.map((offer) => offer.supplier).filter(Boolean)).size;
          const offerCount = Number.isFinite(group.offer_count) ? group.offer_count : offers.length;
          return (
            <li key={group.id}>
              <button type="button" className="attraction-link" onClick={() => selectGroup(group.id)}>{group.name ?? MISSING}</button>
              <p className="attraction-details__meta">
                {plural(supplierCount, 'supplier')} · {plural(offerCount, 'offer')}
                {' · '}{directoryPrice(group, kind)}
                {inPlan && ' · In your trip'}
              </p>
            </li>
          );
        })}
      </ul>
      {pageCount > 1 && page < pageCount && (
        <div className="prism-buttons" style={{ marginTop: '0.75rem' }}>
          <button type="button" className="btn btn--small" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            Previous
          </button>
          <span className="attraction-details__meta">Page {page + 1} of {pageCount}</span>
          <button type="button" className="btn btn--small" disabled={page >= pageCount - 1} onClick={() => setPage((p) => p + 1)}>
            Next
          </button>
        </div>
      )}
    </section>
  );
}

function formatPriceFormula(offer) {
  if (!Number.isFinite(offer.base_price) || !Number.isFinite(offer.total_price)) return MISSING;
  const tax = Number.isFinite(offer.taxes) ? offer.taxes : 0;
  const fee = Number.isFinite(offer.mandatory_fees) ? offer.mandatory_fees : 0;
  const disc = Number.isFinite(offer.discount_amount) ? offer.discount_amount : 0;
  const taxPart = offer.tax_inclusive === true
    ? `${amount(offer.base_price)} (tax-incl.)`
    : `${amount(offer.base_price)} + ${amount(tax)} tax`;
  const feePart = fee > 0 ? ` + ${amount(fee)} fees` : '';
  const discPart = disc > 0 ? ` − ${amount(disc)} discount` : '';
  return `${taxPart}${feePart}${discPart} = ${amount(offer.total_price)}`;
}

function availabilityLabel(offer) {
  if (offer.available === false) {
    if (offer.quote_expired) return 'Quote expired';
    if (offer.min_stay_met === false) return 'Minimum stay not met';
    return 'Sold out / unavailable';
  }
  if (offer.available !== true) return MISSING;
  if (!Number.isFinite(offer.total_price)) return 'Price missing (cannot select)';
  if (offer.eligible !== true) return offer.explanations?.[0] || 'Not eligible for this trip';
  return 'Available';
}

function trustLabel(offer) {
  if (Number.isFinite(offer.trust_score)) {
    const sample = Number.isFinite(offer.trust_sample_size) ? ` (n=${offer.trust_sample_size})` : '';
    const low = offer.trust_low_sample ? ' · low sample' : '';
    return `${percent(offer.trust_score)}${sample}${low}`;
  }
  return percent(offer.reliability);
}

function quoteFreshness(offer) {
  const verified = offer.quoted_at || offer.verified_at;
  const expires = offer.expires_at;
  if (!verified && !expires) return MISSING;
  const fmt = (ts) => (typeof ts === 'string' && ts.length >= 16 ? ts.slice(0, 16).replace('T', ' ') + 'Z' : String(ts));
  if (verified && expires) return `${fmt(verified)} · exp ${fmt(expires)}`;
  return verified ? fmt(verified) : `Expires ${fmt(expires)}`;
}

function offerSubheader(offer, kind) {
  if (kind === 'hotel') {
    const parts = [
      offer.meal || 'Room only',
      offer.refundable === true ? 'Free cancel' : offer.refundable === false ? 'Non-refundable' : null,
      offer.payment || null,
    ].filter(Boolean);
    return parts.join(' · ') || offer.canonical_name || offer.name || MISSING;
  }
  return offer.display_name ?? offer.name ?? MISSING;
}

const commonRows = [
  ['Price reconciliation', (offer) => formatPriceFormula(offer)],
  ['Base price', (offer) => amount(offer.base_price)],
  ['Taxes', (offer) => offer.tax_inclusive === true && Number.isFinite(offer.taxes) ? `${amount(offer.taxes)} (included in base)` : amount(offer.taxes)],
  ['Mandatory fees', (offer) => amount(offer.mandatory_fees)],
  ['Discount', (offer) => Number.isFinite(offer.discount_amount) && offer.discount_amount > 0 ? `−${amount(offer.discount_amount)}` : 'None'],
  ['Meal', (offer) => show(offer.meal)],
  ['Cancellation', (offer) => show(offer.cancellation)],
  ['Refundable', (offer) => yesNo(offer.refundable)],
  ['Payment', (offer) => show(offer.payment)],
  ['Quality', (offer) => quality(offer.quality)],
  ['Quote verified / expires', (offer) => quoteFreshness(offer)],
  ['Supplier Trust Radar', (offer) => trustLabel(offer)],
  ['Offer rank score', (offer) => fit(offer.score)],
  ['Ranking reason', (offer) => {
    const rx = offer.ranking_explanation;
    if (!rx) return list(offer.explanations);
    return (
      <div className="prism-rank-explain">
        <div>{rx.compact_summary}</div>
        {rx.missing_evidence?.length > 0 && (
          <div className="attraction-details__meta">
            Unknown / weak evidence: {rx.missing_evidence.map((m) => `${humanize(m.field)} (${m.status})`).join(', ')}
          </div>
        )}
        {rx.audit_metadata?.explanation_fingerprint && (
          <div className="attraction-details__meta">
            <code>{rx.ranking_version}</code> · <code>{offer.id}</code> · fp <code>{rx.audit_metadata.explanation_fingerprint}</code>
          </div>
        )}
      </div>
    );
  }],
  ['Rank breakdown notes', (offer) => list(offer.explanations)],
];

const hotelRows = [
  ['Room type', (offer) => show(offer.room?.name)],
  ['Category', (offer) => show(offer.room?.category)],
  ['Room occupancy', (offer) => Number.isFinite(offer.room?.occupancy) ? plural(offer.room.occupancy, 'adult') : MISSING],
  ['Bed', (offer) => show(offer.room?.bed)],
  ['Room size', (offer) => Number.isFinite(offer.room?.size_sqm) ? `${offer.room.size_sqm} m²` : MISSING],
  ['Room amenities', (offer) => list(offer.room?.amenities)],
  ['Hotel amenities', (offer) => list(offer.amenities)],
  ['Address', (offer) => show(offer.address)],
];

const classifications = {
  equivalent: 'Exact equivalent variant',
  different_inclusions: 'Same core experience, different inclusions',
  related: 'Related experience',
  different: 'Different experience',
  insufficient_evidence: 'Uncertain equivalence',
};

function ExperienceFingerprintCell({ relation }) {
  const fp = relation?.fingerprint;
  if (!fp) return list(relation?.evidence);
  return (
    <div className="prism-fingerprint">
      <div><strong>{fp.result_label}</strong></div>
      {fp.shared?.length > 0 && <div className="attraction-details__meta">Shared: {fp.shared.join(', ')}</div>}
      {fp.different?.length > 0 && <div className="attraction-details__meta">Different: {fp.different.join(', ')}</div>}
      {fp.unknown?.length > 0 && <div className="attraction-details__meta">Unknown: {fp.unknown.join(', ')}</div>}
      {fp.commercial_differences?.length > 0 && (
        <div className="attraction-details__meta">Commercial: {fp.commercial_differences.join(', ')}</div>
      )}
    </div>
  );
}

function experienceRows(relations) {
  return [
    ['Match', (offer) => {
      const relation = relations?.find((item) => item.offer_id === offer.id);
      return classifications[relation?.classification] ?? MISSING;
    }],
    ['Experience fingerprint', (offer) => {
      const relation = relations?.find((item) => item.offer_id === offer.id);
      return <ExperienceFingerprintCell relation={relation} />;
    }],
    ['Matching evidence', (offer) => list(relations?.find((item) => item.offer_id === offer.id)?.evidence)],
    ['Duration', (offer) => duration(offer.duration_minutes)],
    ['Earliest start', (offer) => clock(offer.start_minute)],
    ['Latest finish', (offer) => clock(offer.end_minute)],
    ['Transfers included', (offer) => yesNo(offer.transfers)],
    ['Guide included', (offer) => yesNo(offer.guide)],
    ['Access', (offer) => show(offer.access)],
    ['Equipment', (offer) => list(offer.equipment)],
    ['Included attractions', (offer) => list(offer.included_attractions)],
    ['Interests', (offer) => list(offer.interests?.map(humanize))],
    ['Description', (offer) => show(offer.description)],
  ];
}

function ComparisonTable({ title, offers, group, kind, plan, replaceOfferId, preview }) {
  const current = kind === 'hotel' ? plan.selection.hotel_offer_id : replaceOfferId;
  const active = kind === 'hotel' ? [plan.selection.hotel_offer_id] : plan.selection.experience_offer_ids;
  const currentLocked = plan.selection.locked_offer_ids?.includes(current);
  const action = kind === 'hotel' ? 'Preview ripple: hotel change' : replaceOfferId ? 'Preview ripple: replacement' : 'Preview ripple: addition';
  const rows = kind === 'hotel' ? hotelRows : experienceRows(group.relations);
  const showUnits = kind === 'experience' && offers.some((offer) => offer.pricing_unit === 'per_group');

  function offerAction(offer) {
    if (active.includes(offer.id)) return 'In your trip';
    if (!usable(offer)) return 'Unavailable for selection';
    if (currentLocked) return 'Unlock current offer to change';
    return (
      <button
        type="button"
        className="btn btn--small"
        aria-label={`${action}: ${offerName(offer, kind)}`}
        onClick={(event) => preview({
          change_kind: kind,
          offer_id: offer.id,
          ...(replaceOfferId && { replace_offer_id: replaceOfferId }),
        }, event.currentTarget)}
      >
        {action}
      </button>
    );
  }

  const comparisonRows = [
    [
      kind === 'hotel' ? 'Total per room per night' : showUnits ? 'Experience price' : 'Total per adult',
      (offer) => (
        <div>
          <strong>
            {offer.price_varies_by_night ? `avg. ${amount(offer.total_price)}` : amount(offer.total_price)}
            {showUnits && Number.isFinite(offer.total_price) && (offer.pricing_unit === 'per_group' ? ' per group' : ' per adult')}
          </strong>
          {kind === 'hotel' && Number.isFinite(offer.stay_total_per_room) && Number.isFinite(offer.dated_nights) && (
            <div className="attraction-details__meta">
              Exact stay total: {amount(offer.stay_total_per_room)} ({plural(offer.dated_nights, 'night')})
            </div>
          )}
          {kind === 'experience' && offer.price_varies_by_date && Number.isFinite(offer.min_dated_price) && Number.isFinite(offer.max_dated_price) && (
            <div className="attraction-details__meta">
              By date: {amount(offer.min_dated_price)}–{amount(offer.max_dated_price)} (priced on scheduled date)
            </div>
          )}
        </div>
      ),
    ],
    ['Availability', (offer) => availabilityLabel(offer)],
    ['Change trip', offerAction],
    ...commonRows,
    ...rows,
  ];

  return (
    <div className="prism-table-scroll" role="region" aria-label={`${title} comparison`} tabIndex={0}>
      <table className="prism-table prism-table--offers">
        <caption>{title}</caption>
        <thead>
          <tr>
            <th scope="col">Offer details</th>
            {offers.map((offer) => (
              <th scope="col" key={offer.id}>
                <div>{offer.supplier ?? MISSING}</div>
                {(offer.is_recommended || offer.is_lowest_price) && (
                  <div className="prism-chip-row" style={{ margin: '0.25rem 0' }}>
                    {offer.is_recommended && <span className="prism-chip prism-chip--match">Recommended</span>}
                    {offer.is_lowest_price && <span className="prism-chip">Lowest price</span>}
                  </div>
                )}
                <span>{offerSubheader(offer, kind)}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {comparisonRows.map(([label, render]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              {offers.map((offer) => <td key={offer.id}>{render(offer)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function HotelRates({ group, plan, preview }) {
  const roomGroups = new Map();
  for (const offer of group.offers) {
    const key = offer.room_group_id ?? offer.id;
    roomGroups.set(key, [...(roomGroups.get(key) ?? []), offer]);
  }
  const active = group.offers.find((offer) => offer.id === plan.selection.hotel_offer_id);
  const [room, setRoom] = useState(active?.room_group_id ?? active?.id ?? roomGroups.keys().next().value);
  const offers = roomGroups.get(room);
  if (!offers?.length) return null;

  const roomSummary = group.room_explanations?.[room]?.traveler_explanation;

  return (
    <>
      {roomGroups.size > 1 && (
        <div className="prism-buttons" role="group" aria-label="Matching room types">
          {[...roomGroups].map(([key, rates]) => (
            <button type="button" className="btn btn--small" key={key} aria-pressed={key === room} onClick={() => setRoom(key)}>
              {rates[0].room?.name ?? MISSING}
            </button>
          ))}
        </div>
      )}
      {roomSummary && <p className="attraction-details__note">{roomSummary}</p>}
      <ComparisonTable title={offers[0].room?.name ?? MISSING} offers={offers} group={group} kind="hotel" plan={plan} preview={preview} />
    </>
  );
}

export function SupplierComparison({ kind, group, plan, replaceOfferId, preview }) {
  const replacement = plan.experiences?.find((offer) => offer.id === replaceOfferId);
  return (
    <section className="attraction-details__section">
      {replacement && <p className="attraction-details__note">Replacing {offerName(replacement, 'experience')}.</p>}
      <h3>{kind === 'hotel' ? 'Rates by matching room' : 'Supplier offers and inclusions'}</h3>
      {group.traveler_explanation && <p>{group.traveler_explanation}</p>}
      <p className="attraction-details__note">
        Group match confidence {percent(group.confidence)}. Totals reconcile Base + Taxes + Mandatory fees − Discount.
      </p>
      <details className="prism-details">
        <summary>
          Matching evidence (entity match{group.algorithm_version || group.match_algorithm_version ? ` · ${group.algorithm_version || group.match_algorithm_version}` : ''})
        </summary>
        <p className="attraction-details__meta">
          Canonical ID: <code>{group.id}</code>
          {group.ranking_version ? <> · Offer ranking version: <code>{group.ranking_version}</code> (shown separately in table below)</> : null}
        </p>
        {group.reason_codes?.length > 0 && (
          <div className="prism-chip-row" style={{ margin: '0.5rem 0' }}>
            {group.reason_codes.map((code) => <span key={code} className="prism-chip prism-chip--match">{code}</span>)}
          </div>
        )}
        <Reasons items={group.evidence} />
        {!group.evidence?.length && <p>{MISSING}</p>}
      </details>
      {kind === 'hotel' ? <HotelRates group={group} plan={plan} preview={preview} /> : (
        <ComparisonTable
          title={group.name ?? MISSING}
          offers={group.offers}
          group={group}
          kind={kind}
          plan={plan}
          replaceOfferId={replaceOfferId}
          preview={preview}
        />
      )}
    </section>
  );
}
