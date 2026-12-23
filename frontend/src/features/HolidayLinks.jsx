import { useState } from 'react';
import { journeyHref, joinsHoliday, linkStay, previewStayHref, removeTour, stayCities, tourKey, useJourney } from '../state/journey.js';
import { openChange, previewTour } from '../state/bookingStore.js';
import { formatDate, formatINR } from './format.js';
import { addDays } from './price-landscape/dateUtils.js';
import TourActions from './sightseeing/TourActions.jsx';
import './HolidayLinks.css';

export default function HolidayLinks({ days = [] }) {
  const { pkg, stay, tours } = useJourney();
  const stops = pkg?.stops.filter(s => stayCities.includes(s.city)) || [];
  const [city, setCity] = useState('');
  const stop = stops.find(s => s.city === city) || stops[0];
  const end = stay && addDays(stay.start, stay.days - 1);
  const matches = stay && stops.some(s => s.city === stay.destination && stay.start >= s.check_in && end <= s.check_out);
  const hasChoices = !!stay || tours.length > 0;
  const hotel = pkg?.status === 'PLANNED' && days.flatMap(d => d.events)
    .find(event => event.kind === 'CHECK_IN' && (!stop || event.city === stop.city));
  const booked = pkg?.status === 'BOOKED';
  const canJoin = tours.some(tour => joinsHoliday(tour, pkg));
  if (!pkg && !hasChoices) return null;
  return (
    <section className="holiday-links" id="holiday-links" aria-label="Holiday selections">
      <div className="holiday-links__bar">
        <h3>{booked ? 'More for your trip' : pkg ? 'Add to your holiday' : 'Your holiday shortlist'}</h3>
        {stops.length > 1 && <select aria-label="Explore a stop" value={stop.city} onChange={event => setCity(event.target.value)}>
          {stops.map(s => <option key={s.stay_id || s.city}>{s.city}</option>)}
        </select>}
        <a className="btn btn--small" href={journeyHref('sightseeing', { destination: stop?.city, date: stop?.check_in })}>
          {stop ? 'Explore ' + stop.city : 'Browse sightseeing'}
        </a>
        {hotel ? <button type="button" className="btn btn--small" onClick={event => openChange(
          { kind: 'hotel', stay_id: hotel.item_id, label: 'Change hotel: ' + hotel.name }, event.currentTarget)}>
          Compare hotels{hotel.city && ' in ' + hotel.city}
        </button> : !pkg && <a className="btn btn--small" href={journeyHref('prism')}>Browse hotels</a>}
      </div>
      {pkg && !stop && <p>No supplier tours are listed for this route yet. Use “Add attraction” on any day.</p>}
      {!pkg && <p>Choose a holiday above to carry these picks into your itinerary.</p>}
      {booked && <p>This holiday is booked and can’t be edited. Extra tours are booked on their own.</p>}
      {hasChoices && !booked && <p>{canJoin ? 'Saved ideas are not in your price yet. Add one to a day to include it in the total and the booking.'
        : 'Saved ideas are not part of your holiday price or booking.'}</p>}
      {stay && <div className="holiday-links__item">
        <div>
          <strong>{stay.hotel} · {stay.destination}</strong>
          <p>{formatDate(stay.start)} – {formatDate(end)} · Stay plan {formatINR(stay.total)}
            {stay.reference && ' · Booked ' + stay.reference}</p>
          {pkg && !matches && <p>Alternative stay outside this route or date range.</p>}
        </div>
        <a className="btn btn--small" href={'/?demo=prism&prism_itinerary=' + encodeURIComponent(stay.id)}>Open stay plan</a>
        <button className="link-button" onClick={() => linkStay(null)}>Unlink</button>
      </div>}
      {tours.map(tour => {
        const day = tour.source === 'catalogue' && days.find(d => d.date === tour.date && d.city === tour.destination);
        const included = stay?.offers?.includes(tour.offer_id);
        return <div className="holiday-links__item" key={tourKey(tour)}>
          <div>
            <strong>{tour.name}</strong>
            <p>{tour.destination} · {tour.supplier} · {formatINR(tour.price_inr)}{!tour.reference && tour.fee_basis === 'per_person' && ' per person'}
              {tour.source === 'snapshot' ? ' recorded on ' : ' · '}{formatDate(tour.date) || 'Choose a date'}
              {day ? ' · Day ' + day.day_number : pkg && tour.date && !joinsHoliday(tour, pkg) ? ' · Separate from itinerary' : ''}</p>
            {included && <p>Already in your linked stay plan. Check that booking before booking separately.</p>}
            {!included && tour.source === 'catalogue' && !stay?.reference && stay?.destination === tour.destination &&
              <a className="link-button" href={previewStayHref(tour)}>Preview in linked stay →</a>}
          </div>
          <TourActions tour={tour} onJoin={previewTour} />
          <button className="link-button" aria-label={'Remove ' + tour.name} onClick={() => removeTour(tour)}>Remove</button>
        </div>;
      })}
    </section>
  );
}
