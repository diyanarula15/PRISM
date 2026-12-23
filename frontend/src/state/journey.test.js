// @vitest-environment jsdom
import { expect, it } from 'vitest';
import { activatePackage, addTour, joinHolidayHref, joinsHoliday, dayNumber, chooseHotelHref, hotelStop, useJourney } from './journey.js';
import { renderHook } from '@testing-library/react';

const tour = { source: 'catalogue', destination: 'Bangkok', offer_id: 'wat-pho', date: '2027-04-06' };
const holiday = (extra) => ({ id: 'p1', status: 'PLANNED', start_date: '2027-04-05', end_date: '2027-04-12',
  travelers: { adults: 2, child_ages: [6] }, items: [], city_plan: [
    { city: 'Bangkok', check_in: '2027-04-05', check_out: '2027-04-07', nights: 2 },
    { city: 'Chiang Mai', check_in: '2027-04-07', check_out: '2027-04-12', nights: 5 }], ...extra });

it('joins a tour to its city and day, and drops it from the shortlist once it is in the itinerary', () => {
  const { result, rerender } = renderHook(() => useJourney());
  addTour(tour);
  activatePackage(holiday(), true);
  rerender();
  const { pkg } = result.current;
  expect(result.current.tours).toHaveLength(1);
  expect(pkg.party).toBe(3);
  expect(joinsHoliday(tour, pkg)).toBe(true);
  expect(dayNumber(tour.date, pkg)).toBe(2);
  expect(hotelStop('Bangkok', pkg).nights).toBe(2);
  expect(hotelStop('Dubai', pkg)).toBeUndefined();
  expect(chooseHotelHref({ canonical_id: 'h', id: 'o' }, 'Bangkok', pkg)).toBe('/?package=p1&hotel=PRISM-h&room=PRISM-o&destination=Bangkok');
  expect(joinHolidayHref(tour, pkg)).toBe('/?package=p1&tour=wat-pho&destination=Bangkok&date=2027-04-06');
  expect(joinsHoliday({ ...tour, destination: 'Dubai' }, pkg)).toBe(false);
  expect(joinsHoliday({ ...tour, source: 'snapshot' }, pkg)).toBe(false);

  activatePackage(holiday({ items: [{ details: { supplier_offer: { offer_id: 'wat-pho' } } }] }));
  rerender();
  expect(result.current.tours).toHaveLength(0);
  activatePackage(holiday({ status: 'BOOKED' }));
  rerender();
  expect(joinsHoliday(tour, result.current.pkg)).toBe(false);
});
