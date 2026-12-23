import { SupplierOfferSummary } from './SupplierOfferSummary.jsx';
import { journeyHref, stayCities, useJourney } from '../state/journey.js';
// The backend returns events in itinerary order; this component only formats them.

import { useEffect, useRef } from 'react';
import { useStore } from '../state/store.js';
import {
  bookingStore,
  openAttractionDetails,
  openChange,
  openDelayRescue,
  openHotelDetails,
  previewRemoveAttraction,
} from '../state/bookingStore.js';
import { formatDay, formatDuration, formatINR, formatLocalDateTime, formatTime, humanize, plural } from './format.js';
import { rippleStep } from './itineraryRipple.js';
import { EventSupplier } from './HolidaySuppliers.jsx';
import './AttractionDetails.css'; // styles the attraction name button below

const DAY_TITLE = {
  ARRIVAL: (day) => `Arrive in ${day.city}`,
  FULL_DAY: (day) => day.city,
  CITY_CHANGE: (day) => `${day.from_city} → ${day.city}`,
  DEPARTURE: (day) => `Fly home from ${day.city}`,
};

const TAG = { FLIGHT: 'Flight', TRANSFER: 'Transfer', CHECK_IN: 'Hotel', CHECK_OUT: 'Hotel', ATTRACTION: 'Visit' };

/** Local time, plus the date when it is not the day being shown (e.g. the overnight flight out). */
function LocalTime({ iso, day }) {
  return (
    <>
      {formatTime(iso)}
      {iso.slice(0, 10) !== day && <small>{formatDay(iso)}</small>}
    </>
  );
}

// Returns the time, title, and details shown for an event.
function describe(event, day, preview = false) {
  const d = event.display_details ?? {};
  switch (event.kind) {
    case 'FLIGHT':
      return [
        // both ends of the flight, each in its own airport's local time
        <span className="event__flight-times">
          <span className="event__flight-time">
            <span className="event__flight-label">Dep</span>
            <LocalTime iso={event.start} day={day} />
          </span>
          <span className="event__flight-time">
            <span className="event__flight-label">Arr</span>
            <LocalTime iso={event.end} day={day} />
          </span>
        </span>,
        `${d.flight_number} · ${d.from.code} → ${d.to.code}`,
        // departure and landing times are already in the time column (each airport's local time)
        [
          d.airline,
          `${d.from.city} → ${d.to.city}`,
          formatDuration(d.duration_minutes),
          d.stops == null ? null : d.stops === 0 ? 'Non-stop' : plural(d.stops, 'stop'),
          plural(event.quantity, 'seat'),
          d.live_offer?.checked_bag && d.live_offer.checked_bag !== 'none' ? `${d.live_offer.checked_bag} checked` : null,
          d.live_offer ? `TBO fare checked ${formatLocalDateTime(d.live_offer.checked_at)}` : null,
        ],
      ];
    case 'TRANSFER':
      return [
        <LocalTime iso={event.start} day={day} />,
        event.name,
        [
          humanize(d.mode),
          `${d.from_point} → ${d.to_point}`,
          `${formatDuration(d.duration_minutes)}, arrives ${formatTime(event.end)}`,
          plural(event.quantity, d.unit === 'vehicles' ? 'vehicle' : 'ticket'),
        ],
      ];
    // Stays are booked by date, so hotel rows carry no clock time: the hotel's check-in/check-out
    // hours are policies, and in the time column they would read as out-of-order times.
    case 'CHECK_IN':
      return [
        '',
        preview ? (
          `Check in · ${event.name}`
        ) : (
          <>
            Check in ·{' '}
            <button
              type="button"
              className="attraction-link"
              aria-haspopup="dialog"
              onClick={() => openHotelDetails({ hotel_id: event.catalog_id, stay_id: event.item_id })}
            >
              {event.name}
            </button>
          </>
        ),
        [
          d.stars ? `${d.stars}★` : null,
          d.area,
          `${d.room?.name ?? 'Room'} × ${d.rooms}`,
          d.room?.meal,
          d.room?.supplier && `Sold by ${d.room.supplier}`,
          `${plural(d.nights, 'night')}, ${formatDay(event.start)} – ${formatDay(event.end)}`,
          d.check_in_from ? `Check-in from ${d.check_in_from}` : null,
        ],
      ];
    case 'CHECK_OUT':
      return ['', `Check out · ${event.name}`, [d.check_out_until ? `Check-out by ${d.check_out_until}` : null]];
    case 'ATTRACTION':
      return [
        `${formatTime(event.start)}–${formatTime(event.end)}`,
        preview ? event.name : <button
          type="button"
          className="attraction-link"
          aria-haspopup="dialog"
          onClick={() => openAttractionDetails({
            attraction_id: event.catalog_id, item_id: event.item_id, date: day, offer: d.supplier_offer,
          })}
        >
          {event.name}
        </button>,
        [humanize(d.category), formatDuration(d.supplier_offer?.duration_minutes ?? d.visit_minutes),
          !d.supplier_offer && plural(event.quantity, 'ticket')],
      ];
    default:
      return [formatTime(event.start), event.name, []];
  }
}

/** The change/remove buttons for one event, or null when the event cannot be changed. */
function EventActions({ event }) {
  const id = event.item_id;
  const open = (target) => (e) => openChange(target, e.currentTarget);
  const button = (label, kind, extra, target) => (
    <button
      type="button"
      className="btn btn--small change-trigger"
      data-change-kind={kind}
      {...extra}
      aria-label={`${label}: ${event.name}`}
      onClick={open({ kind, label: `${label}: ${event.name}`, ...target })}
    >
      {label}
    </button>
  );
  switch (event.kind) {
    case 'FLIGHT':
      return id === 'flight:return'
        ? button('Change flight', 'return_flight', {}, {})
        : button('Change flight', 'arrival_flight', {}, {});
    case 'CHECK_IN':
      return button('Change hotel', 'hotel', { 'data-stay-id': id }, { stay_id: id });
    case 'TRANSFER': {
      const kind = id === 'leg:arrival' || id === 'leg:departure' ? 'airport_transfer' : 'intercity_transfer';
      return button('Change transfer', kind, { 'data-item-id': id }, { item_id: id });
    }
    case 'ATTRACTION':
      return (
        <button
          type="button"
          className="btn btn--small change-trigger"
          data-remove-item={id}
          aria-label={`Remove: ${event.name}`}
          onClick={(e) => previewRemoveAttraction(id, e.currentTarget, `Remove: ${event.name}`)}
        >
          Remove
        </button>
      );
    default:
      return null;
  }
}

/** Opens the delay-resilience panel for the arrival flight. Read-only for booked packages. */
function DelayButton({ event }) {
  return (
    <button
      type="button"
      className="btn btn--small change-trigger delay-trigger"
      aria-label={`Delay resilience: ${event.name}`}
      onClick={(e) => openDelayRescue(e.currentTarget)}
    >
      Delay resilience
    </button>
  );
}

// A link from another page jumps straight there: a smooth scroll is cut short while the page is still loading.
function bringIntoView(element, { instant, itemId }) {
  const still = instant || window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  element?.scrollIntoView?.({ behavior: still ? 'instant' : 'smooth', block: itemId ? 'center' : 'start' });
}

function Event({ event, day, editable, preview, highlight, ripple, supplier }) {
  const rowRef = useRef(null);
  const [time, title, detail] = describe(event, day, preview);
  const price = event.price_inr == null ? '' : event.price_inr === 0 ? 'Free' : formatINR(event.price_inr);
  const isHighlighted = !preview && Boolean(highlight?.itemId && highlight.itemId === event.item_id
    && (!highlight.date || highlight.date === day)); // a hotel is on two days: check-in and check-out
  const step = rippleStep(ripple, event);
  const highlightCls = isHighlighted ? ` event--clara-${highlight.kind || 'inspecting'}` : '';

  useEffect(() => {
    if (isHighlighted) bringIntoView(rowRef.current, highlight);
  }, [isHighlighted, highlight?.kind]);

  const photo = event.kind === 'ATTRACTION' && event.display_details?.image_url;
  return (
    <li
      ref={rowRef}
      className={`event event--${event.kind.toLowerCase()}${highlightCls}${step == null ? '' : ` is-rippling is-rippling--${ripple.id % 2}`}`}
      style={step == null ? undefined : { '--ripple-delay': `${step * 70}ms` }}
      data-item-id={event.item_id}
    >
      <div className="event__time">{time}</div>
      <div className={`event__body${photo ? ' event__body--photo' : ''}`}>
        {photo && <img className="event__photo" src={photo} alt="" loading="lazy" decoding="async" />}
        {isHighlighted && (
          <p className="event__clara-pill" role="status">
            <span className="event__clara-dot" aria-hidden="true" />
            <span>{highlight.kind === 'arrived' ? highlight.label : `Clara · ${highlight.label || (highlight.kind === 'updated' ? 'Updated live' : 'Inspecting')}`}</span>
          </p>
        )}
        <p className="event__name">
          <span className="event__tag">{TAG[event.kind] ?? event.type}</span>
          {title}
        </p>
        {detail.filter(Boolean).length > 0 && (
          <ul className="event__facts">
            {detail.filter(Boolean).map((fact) => (
              <li key={fact}>{fact}</li>
            ))}
          </ul>
        )}
        {event.display_details?.supplier_offer && <SupplierOfferSummary offer={event.display_details.supplier_offer} />}
        {event.kind !== 'CHECK_OUT' && <EventSupplier item={supplier} event={event} editable={editable} />}
        {editable && <EventActions event={event} />}
        {!preview && event.item_id === 'flight:arrival' && <DelayButton event={event} />}
      </div>
      <div className="event__price">{price}</div>
    </li>
  );
}

/**
 * @param {{ editable?: boolean, days: Array<{ date: string, day_number: number, day_type: string, city: string,
 *   from_city: string|null, overnight: {item_id: string, name: string}|null, events: object[] }> }} props
 *   preview: an unsaved option (pick-your-trip): no delay, change or detail buttons, since no package exists yet.
 * @returns {JSX.Element}
 */
export default function DayTimeline({ days, editable = false, preview = false, suppliers = null }) {
  const highlight = useStore(bookingStore, (s) => s.claraHighlight);
  const saved = useStore(bookingStore, (s) => s.itineraryRipple);
  const { tours, stay } = useJourney();
  const ripple = !preview && saved?.started ? saved : null;
  const dayRefs = useRef({});
  useEffect(() => {
    if (!preview && highlight?.date && !highlight.itemId) {
      bringIntoView(dayRefs.current[highlight.date], highlight);
    }
  }, [preview, highlight?.date, highlight?.itemId]);

  return (
    <ol className="days">
      {days.map((day) => {
        const dayLit = !preview && Boolean(highlight?.date === day.date && !highlight.itemId);
        return (
        <li
          key={day.date}
          ref={(el) => { dayRefs.current[day.date] = el; }}
          className={`day${dayLit ? ` day--clara-${highlight.kind || 'inspecting'}` : ''}${ripple?.removedDates.includes(day.date) ? ` is-rippling is-rippling--${ripple.id % 2}` : ''}`}
          data-day-date={day.date}
        >
          <header className="day__header">
            <span className="day__number">Day {day.day_number}</span>
            <h4 className="day__title">
              {formatDay(day.date)} · {DAY_TITLE[day.day_type]?.(day) ?? day.city}
            </h4>
            {day.overnight && <span className="day__night">Night at {day.overnight.name}</span>}
          </header>
          {!preview && stayCities.includes(day.city) && <div>
            <a className="link-button holiday-day-link" href={journeyHref('sightseeing', { destination: day.city, date: day.date })}>
              Explore tours for this day →
            </a>
            {tours.filter(t => t.source === 'catalogue' && t.destination === day.city && t.date === day.date).map(t =>
              <p className="results__muted" key={t.offer_id}><a href="#holiday-links">Separate tour · {t.name} {t.reference || '· Shortlisted'}</a></p>)}
            {stay?.destination === day.city && stay.start === day.date &&
              <p className="results__muted"><a href="#holiday-links">Linked stay · {stay.hotel}</a></p>}
          </div>}
          <ol className="events">
            {day.events.map((event) => (
              <Event key={`${event.kind}:${event.item_id}`} event={event} day={day.date} editable={editable && !preview} preview={preview} highlight={highlight} ripple={ripple}
                supplier={suppliers?.items.find((item) => item.item_id === event.item_id)} />
            ))}
          </ol>
          {editable && !preview && day.day_type !== 'DEPARTURE' && (
            <button
              type="button"
              className="btn btn--small change-trigger change-trigger--add"
              data-change-kind="attraction"
              data-date={day.date}
              onClick={(e) =>
                openChange({ kind: 'attraction', date: day.date, label: `Add attraction on ${formatDay(day.date)}` }, e.currentTarget)
              }
            >
              Add attraction
            </button>
          )}
        </li>
        );
      })}
    </ol>
  );
}
