// "Change hotel": one card per hotel, best pick first. Every other room and supplier is in its dropdown.

import { useState } from 'react';
import { selectChangeOption } from '../state/bookingStore.js';
import { formatINR, formatSignedINR, plural } from './format.js';
import FilterChips from './FilterChips.jsx';
import SupplierTag from './SupplierTag.jsx';
import './FlightComparison.css';
import './HotelPicker.css';

const FIRST = 6;

// A rate or its hotel answers a filter. Half board includes breakfast.
const FILTERS = [
  ['breakfast', 'Breakfast included', (rate) => /breakfast|half board|full board/i.test(rate.meal)],
  ['dinner', 'Dinner included', (rate) => /half board|full board/i.test(rate.meal)],
  ['free', 'Free cancellation', (rate) => rate.free === true],
  ['stars', '4★ and up', (rate, hotel) => hotel.details.stars >= 4],
  ['rated', 'Rated 8+', (rate, hotel) => hotel.details.rating >= 8],
];
const meets = (rate, hotel, filters) => !rate.reason && FILTERS.every(([key, , test]) => !filters.includes(key) || test(rate, hotel));

/** One entry per hotel: its rates in the backend's order, each one room from one supplier. */
function groupHotels(alternatives, stayId) {
  const hotels = new Map();
  for (const option of alternatives) {
    const command = { kind: 'CHANGE_HOTEL', stay_id: stayId, hotel_id: option.catalog_id };
    const rates = option.details.supplier_offers
      ? option.details.supplier_offers.map((offer) => ({
        key: offer.offer_id, room: offer.name, meal: offer.meal, supplier: offer.supplier, price: offer.price_inr, best: offer.best,
        terms: offer.cancellation, free: offer.free_cancellation, reason: offer.unavailable_reason ?? (option.valid ? null : option.reasons[0]),
        command: { ...command, room_id: offer.offer_id }, current: option.current && option.room_id === offer.offer_id,
      }))
      : [{
        key: option.room_id, room: option.room_name, price: option.item_price_inr, free: option.details.refundable,
        terms: option.details.refundable ? 'Refundable' : 'Non-refundable', reason: option.valid ? null : option.reasons[0],
        command: { ...command, room_id: option.room_id }, current: option.current,
      }];
    const hotel = hotels.get(option.catalog_id);
    if (!hotel) {
      hotels.set(option.catalog_id, { id: option.catalog_id, name: option.name, details: option.details, affected: option.affected_items ?? [], tags: option.details.tags ?? [], over: option.over_budget_inr, rates });
    } else {
      hotel.rates.push(...rates);
      hotel.tags = [...new Set([...hotel.tags, ...(option.details.tags ?? [])])];
    }
  }
  for (const hotel of hotels.values()) {
    // The room already booked leads its card, then rooms that can be booked.
    hotel.rates.sort((a, b) => Boolean(b.current) - Boolean(a.current) || Boolean(a.reason) - Boolean(b.reason));
  }
  return [...hotels.values()];
}

/** Hotel photos come in any width up to 640. Twice the shown width keeps them sharp. */
const photo = (url) => (url.startsWith('/api/hotels/') ? `${url}${url.includes('?') ? '&' : '?'}w=320` : url);

function Terms({ rate }) {
  return (
    <p className="results__muted">
      {[rate.room, rate.meal].filter(Boolean).join(' · ')}
      {rate.terms && <><br />{rate.free && '✓ '}{rate.terms}</>}
    </p>
  );
}

function Rate({ rate, hotel, busy, chosen, paid }) {
  return (
    <div className="fare__side">
      {rate.price != null && <strong>{formatINR(rate.price)}</strong>}
      {rate.current && <span className="change-badge">In your holiday</span>}
      {!rate.current && !rate.reason && paid != null && <small>{formatSignedINR(rate.price - paid)} vs yours</small>}
      {!rate.current && !rate.reason && (
        <button type="button" className="btn btn--small" disabled={busy} aria-pressed={chosen}
          aria-label={`${chosen ? 'Selected' : 'Choose'}: ${hotel.name}, ${rate.room}${rate.supplier ? `, ${rate.supplier}` : ''}`}
          onClick={() => selectChangeOption({ catalog_id: hotel.id, room_id: rate.key, command: rate.command })}>
          {chosen ? 'Selected' : 'Choose'}
        </button>
      )}
    </div>
  );
}

function Hotel({ hotel, busy, selectedKey, paid, filters }) {
  const lead = filters.length ? hotel.rates.find((r) => meets(r, hotel, filters)) ?? hotel.rates[0] : hotel.rates[0];
  const [rate, ...others] = [lead, ...hotel.rates.filter((r) => r !== lead)];
  const { details } = hotel;
  const chosen = (r) => selectedKey === `${hotel.id}|${r.key}`;
  return (
    <li className="fare hotel-card" data-pick={hotel.tags.includes('Best pick') || undefined} data-chosen={hotel.rates.some(chosen) || undefined} data-hotel={hotel.id}>
      {details.image_url && <img src={photo(details.image_url)} alt="" loading="lazy" decoding="async" />}
      <div className="fare__main">
        {hotel.tags.length > 0 && <p className="fare__labels">{hotel.tags.map((tag) => <span key={tag}>{tag}</span>)}</p>}
        <strong className="hotel-card__name">{hotel.name}</strong>
        <p className="results__muted">
          {[details.stars && `${details.stars}★`, details.area, details.rating && `rated ${details.rating}`].filter(Boolean).join(' · ')}
        </p>
        <Terms rate={rate} />
        {rate.supplier && <p>{rate.supplier}</p>}
        {rate.best && <SupplierTag suppliers={rate.best.suppliers} saving={rate.best.saving_inr} />}
        {rate.reason && <p className="fare__problem">{rate.reason}</p>}
      </div>
      <Rate rate={rate} hotel={hotel} busy={busy} chosen={chosen(rate)} paid={paid} />
      {(others.length > 0 || hotel.affected.length > 0) && (
        <details className="fare__details">
          <summary>{others.length > 0 ? `${plural(others.length, 'more price')} for this hotel` : 'What else changes'}</summary>
          {hotel.affected.length > 0 && !rate.reason && (
            <ul className="hotel-card__also">{hotel.affected.map((item) => <li key={item.item_id}>{item.summary}</li>)}</ul>
          )}
          {others.map((r) => (
            <div className="hotel-card__rate" key={r.key} data-chosen={chosen(r) || undefined}>
              <div>
                {r.supplier && <strong>{r.supplier}</strong>}
                <Terms rate={r} />
                {r.best && <SupplierTag best={r.best.suppliers > 1} suppliers={r.best.suppliers} saving={r.best.saving_inr} />}
                {r.reason && <p className="fare__problem">{r.reason}</p>}
              </div>
              <Rate rate={r} hotel={hotel} busy={busy} chosen={chosen(r)} paid={paid} />
            </div>
          ))}
        </details>
      )}
    </li>
  );
}

export default function HotelPicker({ options, busy, selectedKey }) {
  const [sort, setSort] = useState('best');
  const hotels = groupHotels(options.alternatives, options.target_item_id);
  const [filters, setFilters] = useState([]);
  const paid = options.alternatives.find((option) => option.current)?.item_price_inr;
  const possible = hotels.filter((hotel) => !hotel.rates[0].reason);
  const chips = FILTERS.filter(([, , test]) => possible.some((hotel) => hotel.rates.some((rate) => !rate.reason && test(rate, hotel))));
  // The price that counts is the cheapest rate that answers the filters.
  const price = (hotel) => Math.min(...hotel.rates.filter((rate) => meets(rate, hotel, filters)).map((rate) => rate.price));
  const byPrice = (a, b) => price(a) - price(b);
  // The backend's order is made without filters. Among hotels that have what was asked for, the best is the lowest price.
  const sorts = { best: filters.length ? byPrice : () => 0, price: byPrice, rating: (a, b) => (b.details.rating ?? 0) - (a.details.rating ?? 0) };
  const matching = possible.filter((hotel) => hotel.rates.some((rate) => meets(rate, hotel, filters))).sort(sorts[sort]);
  const rest = possible.filter((hotel) => !matching.includes(hotel));
  const not = hotels.filter((hotel) => hotel.rates[0].reason);
  const list = (rows) => (
    <ul className="fares">
      {rows.map((hotel) => <Hotel key={hotel.id} hotel={hotel} busy={busy} selectedKey={selectedKey} paid={paid} filters={filters} />)}
    </ul>
  );
  return (
    <section className="hotel-picker" aria-label="Hotels">
      <FilterChips options={chips} value={filters} setValue={setFilters} />
      <div className="picker-bar">
        <p className="results__muted" aria-live="polite">
          {filters.length ? plural(matching.length, 'match', 'matches') : `${plural(possible.length, 'hotel')} for your dates`} · price for the whole stay
        </p>
        <label>Sort <select value={sort} onChange={(event) => setSort(event.target.value)}>
          <option value="best">Best first</option>
          <option value="price">Lowest price</option>
          <option value="rating">Highest rated</option>
        </select></label>
      </div>
      {list(matching.slice(0, FIRST))}
      {matching.length > FIRST && (
        <details className="fares-more"><summary>{matching.length - FIRST} more hotels</summary>{list(matching.slice(FIRST))}</details>
      )}
      {rest.length > 0 && (
        <details className="fares-more"><summary>Other hotels ({rest.length})</summary>{list(rest)}</details>
      )}
      {not.length > 0 && (
        <details className="fares-more"><summary>Not possible for this holiday ({not.length})</summary>{list(not)}</details>
      )}
    </section>
  );
}
