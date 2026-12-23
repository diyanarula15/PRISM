// Multi-select for "Add attraction" on one day. Ticks build the selection in bookingStore; Preview sends it
// as ONE change and Apply saves it as ONE change. Every price, time and validity comes from the backend
// options; this component only displays them and edits the selection.

import { useId, useState } from 'react';
import { useStore } from '../state/store.js';
import {
  bookingStore,
  clearAttractionPreview,
  clearAttractionSelection,
  openAttractionDetails,
  previewSelectedAttractions,
  selectChangeOption,
  toggleAttractionSelection,
  updateAttractionSelection,
} from '../state/bookingStore.js';
import { formatDay, formatDuration, formatINR, formatTime, humanize, plural } from './format.js';
import FilterChips from './FilterChips.jsx';
import './AttractionPicker.css';

/** Mirrors the store's MAX_SELECTION: the backend accepts at most 8 additions in one change. */
const MAX_SELECTION = 8;
const TIMES = ['09:00', '10:00', '11:00', '12:00', '13:00', '14:00', '15:00', '16:00', '17:00', '18:00'];
const NO_DAYS = Object.freeze([]);
const NO_SELECTION = Object.freeze([]);

function facts(d = {}) {
  return [
    d.category ? humanize(d.category) : null,
    d.start && d.end ? `suggested ${formatTime(d.start)}–${formatTime(d.end)}` : null,
    d.visit_minutes ? formatDuration(d.visit_minutes) : null,
    d.open_from && d.open_until ? `open ${d.open_from}–${d.open_until}` : null,
    d.child_friendly ? 'child-friendly' : null,
  ].filter(Boolean).join(' · ');
}

function availableOffer(offer) {
  return !!offer.offer_id && !offer.unavailable_reason;
}

// The same filters as the Sightseeing page. A meal gets its own chip when a supplier says which meal it is.
const FEATURES = [
  ['free_cancellation', 'Free cancellation'], ['guided', 'Guided'], ['transfer', 'Transfers included'], ['meal', 'Meal included'],
];
const hasFeature = (offer, key) => (key.startsWith('meal:') ? offer.meals?.includes(key.slice(5)) : offer[key] === true);
const matches = (offer, filters) => filters.every((key) => hasFeature(offer, key));

/** The filters at least one ticket of the day can answer. */
function dayFilters(alternatives) {
  const offers = alternatives.flatMap((option) => option.details?.supplier_offers ?? []).filter(availableOffer);
  const meals = [...new Set(offers.flatMap((offer) => offer.meals ?? []))].sort();
  return [...FEATURES, ...meals.map((meal) => [`meal:${meal}`, humanize(meal)])]
    .filter(([key]) => offers.some((offer) => hasFeature(offer, key)));
}

function SupplierChoices({ option, offers, selected, choose, disabled, standardPrice }) {
  const group = useId();
  const suppliers = new Set(offers.map(offer => offer.supplier));
  return (
    <details className="attraction-suppliers">
      <summary>
        {plural(offers.length, 'ticket')} from {plural(suppliers.size, 'supplier')}
      </summary>
      <fieldset disabled={disabled}>
        <legend>Ticket for {option.name} · party prices</legend>
        {!option.details.supplier_only && (
          <label>
            <input type="radio" name={group} checked={!selected} disabled={!option.valid} onChange={() => choose(null)} />
            <span>Standard admission</span>
            <strong>{standardPrice}</strong>
          </label>
        )}
        {offers.map(offer => (
          <label key={offer.offer_id}>
            <input type="radio" name={group} checked={selected === offer.offer_id}
              disabled={!availableOffer(offer)} onChange={() => choose(offer)} />
            <strong>{offer.supplier}</strong>
            <strong>{Number.isFinite(offer.price_inr) ? formatINR(offer.price_inr) : 'Price unlisted'}</strong>
            <span>{offer.name}{offer.duration_minutes ? ` · ${formatDuration(offer.duration_minutes)}` : ''}</span>
            <span>{offer.inclusions?.join(' · ') || 'Inclusions unlisted'}</span>
            <span>{offer.open_from}–{offer.open_until} · {offer.pricing_unit === 'per_group' ? 'Group rate' : offer.pricing_unit === 'per_person' ? 'Per-person rate' : 'Rate unlisted'}</span>
            <span>{offer.cancellation || 'Cancellation terms unlisted'}</span>
            {offer.unavailable_reason && <span className="attraction-picker__reason">{offer.unavailable_reason}</span>}
          </label>
        ))}
      </fieldset>
    </details>
  );
}

function AttractionRow({ option, date, entry, disabled, busy, filters }) {
  const offers = [...(option.details?.supplier_offers ?? [])]
    .sort((a, b) => Number(!matches(a, filters)) - Number(!matches(b, filters)) || Number(!availableOffer(a)) - Number(!availableOffer(b)));
  const supplierOnly = option.details?.supplier_only;
  const firstOffer = offers.find(availableOffer);
  const [picked, setPicked] = useState(undefined); // undefined until the traveler picks a ticket, null for standard admission
  const fitting = filters.length ? offers.find((o) => availableOffer(o) && matches(o, filters)) : null;
  const choice = picked !== undefined ? picked : fitting?.offer_id ?? (supplierOnly || !option.valid ? firstOffer?.offer_id : null);
  const otherDate = entry && entry.date !== date;
  const selected = entry ? entry.offer_id : choice;
  const offer = !otherDate && offers.find(o => o.offer_id === selected && availableOffer(o));
  const standardPrice = option.item_price_inr === 0 ? 'Free entry' : formatINR(option.item_price_inr);
  function choose(next) {
    clearAttractionPreview();
    setPicked(next?.offer_id ?? null);
    if (entry) updateAttractionSelection(option.catalog_id, { offer_id: next?.offer_id, supplier: next?.supplier, ticketCleared: false });
  }
  const addable = !option.current && (!!offer || (!supplierOnly && !selected && option.valid));
  const reason = selected && !offer && !otherDate
    ? 'This offer is unavailable. Choose another ticket or clear the selection.'
    : addable ? null : option.reasons?.[0] ?? 'Not possible on this day';
  const city = option.details?.city ?? '';
  return (
    <li
      className={`attraction-picker__item${addable ? '' : ' is-invalid'}`}
      data-catalog-id={option.catalog_id}
      data-valid={String(addable)}
    >
      {option.details?.image_url && (
        <img className="option-thumb option-thumb--large" src={option.details.image_url} alt="" loading="lazy" />
      )}
      <label className="attraction-picker__check">
        <input
          type="checkbox"
          checked={!!entry}
          disabled={disabled || (!entry && !addable)}
          onChange={() => toggleAttractionSelection({ attraction_id: option.catalog_id, name: option.name, city, date,
            ...(supplierOnly && { supplier_only: true }),
            ...(offer && { offer_id: offer.offer_id, supplier: offer.supplier }) })}
        />
        <span className="attraction-picker__name">{option.name}</span>
      </label>
      {offer ? <p className="attraction-picker__facts">{offer.name} · {formatDuration(offer.duration_minutes)}</p>
        : facts(option.details) && <p className="attraction-picker__facts">{facts(option.details)}</p>}
      {addable && !otherDate && (
        <p className="attraction-picker__price">
          <strong>{offer ? formatINR(offer.price_inr) : standardPrice}</strong>{' '}
          {offer ? offer.supplier : 'Standard admission'}
          {offer?.moves_others && ' · moves your other visits that day'}
        </p>
      )}
      {offer && (
        <p className="attraction-picker__features">
          {FEATURES.filter(([key]) => key !== 'meal' && hasFeature(offer, key)).map(([key, label]) => <span key={key}>{label}</span>)}
          {offer.meal && <span>{offer.meals?.length ? offer.meals.map(humanize).join(', ') : 'Meal included'}</span>}
        </p>
      )}
      {otherDate && <p className="attraction-picker__facts">Open Add attraction on {formatDay(entry.date)} to choose a supplier for that day.</p>}
      {offers.length > 0 && !otherDate && (
        <SupplierChoices option={option} offers={offers} selected={selected} choose={choose}
          disabled={busy || option.current || !firstOffer} standardPrice={standardPrice} />
      )}
      {reason && <p className="attraction-picker__reason">{reason}</p>}
      <div className="attraction-picker__actions">
        <button
          type="button"
          className="btn btn--small"
          onClick={() => openAttractionDetails({ attraction_id: option.catalog_id, date, offer: offer || null, addable })}
        >
          Details
        </button>
        <button
          type="button"
          className="btn btn--small change-option-select"
          disabled={busy || otherDate || option.current || !option.command || ((supplierOnly || !!selected) && !offer)}
          onClick={() => selectChangeOption(offer ? { ...option, command: { ...option.command, offer_id: offer.offer_id } } : option)}
        >
          {offer ? 'Preview ticket' : addable ? 'Choose' : 'Why not?'}
        </button>
      </div>
    </li>
  );
}

/** @returns {JSX.Element} */
export default function AttractionPicker({ options, date, busy = false, first = null }) {
  const selection = useStore(bookingStore, (s) => s.attractionSelection ?? NO_SELECTION);
  const days = useStore(bookingStore, (s) => s.result?.response?.package?.days ?? NO_DAYS);
  const fits = (option) => Number(Boolean(first?.test(`${option.name} ${humanize(option.details?.category)}`)));
  const alternatives = first ? [...(options?.alternatives ?? [])].sort((a, b) => fits(b) - fits(a)) : options?.alternatives ?? [];
  const [filters, setFilters] = useState(NO_SELECTION);
  const ticked = new Map(selection.map((entry) => [entry.attraction_id, entry]));
  const full = selection.length >= MAX_SELECTION;
  const count = selection.length;
  // the departure day (last) takes no attractions; otherwise a day is a choice only in the attraction's city
  const dayChoicesFor = (city) => days.slice(0, -1).filter((d) => d.city === city);

  const sightseeing = [];
  const standard = [];
  const unavailable = [];
  for (const option of alternatives) {
    if (!option.current && option.details?.supplier_offers?.some(availableOffer)) sightseeing.push(option);
    else if (!option.current && option.valid && !option.details?.supplier_only) standard.push(option);
    else unavailable.push(option);
  }

  const meets = (option) => option.details.supplier_offers.some((offer) => availableOffer(offer) && matches(offer, filters));
  const fitting = filters.length ? sightseeing.filter(meets) : [];
  const others = filters.length ? sightseeing.filter((option) => !meets(option)) : sightseeing;

  function rows(group) {
    return (
      <ul className="attraction-picker__list">
        {group.map(option => (
          <AttractionRow
            key={date + option.catalog_id}
            option={option}
            date={date}
            entry={ticked.get(option.catalog_id)}
            disabled={busy || (!ticked.has(option.catalog_id) && full)}
            busy={busy}
            filters={filters}
          />
        ))}
      </ul>
    );
  }

  return (
    <div className="attraction-picker" data-count={count}>
      <FilterChips options={dayFilters(alternatives)} value={filters} setValue={setFilters} />
      {filters.length > 0 && (
        <section aria-live="polite">
          <h3>{fitting.length ? `${plural(fitting.length, 'match', 'matches')}` : 'Nothing on this day has all of these'}</h3>
          {rows(fitting)}
        </section>
      )}
      {others.length > 0 && (
        <section>
          <h3>{filters.length ? 'Other sightseeing' : 'Sightseeing'}</h3>
          <p className="attraction-picker__facts">Prices cover your whole party.</p>
          {rows(others)}
        </section>
      )}
      {standard.length > 0 && (
        <section>
          <h3>Standard admission</h3>
          {!sightseeing.length && (
            <p className="attraction-picker__facts">No matching supplier offers for this day. Prices cover your whole party.</p>
          )}
          {rows(standard)}
        </section>
      )}
      {unavailable.length > 0 && (
        <details className="attraction-picker__unavailable">
          <summary>Unavailable on this day ({unavailable.length})</summary>
          {rows(unavailable)}
        </details>
      )}

      {count > 0 && <footer className="attraction-picker__footer" aria-label="Selected attractions">
        <p className="attraction-picker__count">
          <strong>{`${count} attraction${count === 1 ? '' : 's'} selected`}</strong>
          {full && <span> · the most you can add in one change is {MAX_SELECTION}</span>}
        </p>
        <ul className="attraction-picker__selected">
            {selection.map((entry) => {
              const choices = dayChoicesFor(entry.city);
              if (!choices.some((d) => d.date === entry.date)) choices.unshift({ date: entry.date });
              return (
                <li key={entry.attraction_id} className="attraction-picker__selected-item">
                  <span className="attraction-picker__selected-name">
                    {entry.name} · {entry.supplier || (entry.supplier_only ? 'Supplier ticket' : 'Standard admission')}
                    {entry.ticketCleared && <small role="status"> · Date changed. Choose a new supplier for this day or keep standard admission.</small>}
                  </span>
                  <label className="attraction-picker__field">
                    <span>{entry.supplier_only ? 'Fixed day' : 'Day'}</span>
                    <select
                      aria-label={`Day for ${entry.name}`}
                      value={entry.date}
                      disabled={busy || entry.supplier_only}
                      onChange={(e) => updateAttractionSelection(entry.attraction_id, {
                        date: e.target.value, offer_id: undefined, supplier: undefined,
                        ticketCleared: !!entry.offer_id || entry.ticketCleared,
                      })}
                    >
                      {choices.map((d) => (
                        <option key={d.date} value={d.date}>
                          {formatDay(d.date)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="attraction-picker__field">
                    <span>Time</span>
                    <select
                      aria-label={`Time for ${entry.name}`}
                      value={entry.preferred_start ?? ''}
                      disabled={busy}
                      onChange={(e) =>
                        updateAttractionSelection(entry.attraction_id, { preferred_start: e.target.value || null })
                      }
                    >
                      <option value="">Let planner decide</option>
                      {TIMES.map((t) => (
                        <option key={t} value={t}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </label>
                </li>
              );
            })}
          </ul>
        <div className="attraction-picker__actions attraction-picker__actions--footer">
          <button
            type="button"
            className="btn btn--small attraction-picker__clear"
            disabled={busy}
            onClick={() => clearAttractionSelection()}
          >
            Clear
          </button>
          <button
            type="button"
            className="btn btn--primary btn--small attraction-picker__preview"
            disabled={busy}
            onClick={(event) => previewSelectedAttractions(event.currentTarget)}
          >
            {`Preview ${count} attraction${count === 1 ? '' : 's'}`}
          </button>
        </div>
      </footer>}
    </div>
  );
}
