import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('../services/reservationsApi.js', () => ({
  exportReservation: vi.fn(),
  getReservation: vi.fn(),
  confirmHoliday: vi.fn(),
}));
vi.mock('../services/prismApi.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    getPrismReservation: vi.fn(),
    savePrismItinerary: vi.fn(),
    confirmPrismItinerary: vi.fn(),
    listPrismItineraries: vi.fn().mockResolvedValue({ itineraries: [] }),
  };
});

import { getReservation } from '../services/reservationsApi.js';
import { confirmPrismItinerary, getPrismReservation, savePrismItinerary } from '../services/prismApi.js';
import ReservationLookup from './reservations/ReservationLookup.jsx';
import ReservationDetails from './reservations/ReservationDetails.jsx';
import ChangeDrawer from './ChangeDrawer.jsx';
import PackagePanel from './PackagePanel.jsx';
import RequestForm from './RequestForm.jsx';
import { PlanView } from './prism/PrismPlan.jsx';
import { prismStore } from './prism/prismState.js';
import { bookingStore, EMPTY_FORM } from '../state/bookingStore.js';
import { buildPrismHandoffUrl } from './format.js';

const initialBooking = bookingStore.getState();
const initialPrism = prismStore.getState();

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  bookingStore.setState(initialBooking);
  prismStore.setState(initialPrism);
});

describe('UX think-aloud fixes (frontend regressions)', () => {
  it('ensures invisible planner form never swallows Skip to planner clicks in hud.css', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/hud/hud.css'), 'utf8');
    expect(css).toMatch(/\[data-stage="cabin"\] \.slot--preferences > \*,[\s\S]*pointer-events:\s*none;/);
    expect(css).toMatch(/\[data-stage="cabin"\] \.slot--preferences,[\s\S]*visibility:\s*hidden;/);
    expect(css).toMatch(/\.cue\s*\{[\s\S]*z-index:\s*3;/);
  });

  it('shows dynamic available date window hint and hotel-only handoff link in RequestForm', () => {
    bookingStore.setState({
      ...initialBooking,
      meta: {
        status: 'ready',
        error: null,
        data: {
          departure_airports: [{ airport: 'BOM', city: 'Mumbai' }],
          countries: [{ code: 'TH', name: 'Thailand' }],
          allowed_dates: { first_night: '2027-04-01', last_departure: '2027-04-20' },
          nights: { min: 3, max: 14 },
        },
      },
      form: { ...EMPTY_FORM, country: 'Thailand', nights: '3', adults: '2', start_date: '2027-04-10' },
    });

    render(<RequestForm />);
    expect(screen.getByText(/Available: 1 Apr 2027 – 17 Apr 2027/i)).toBeTruthy();
    const handoff = screen.getByRole('link', { name: /Plan hotels & stays/i });
    expect(handoff.getAttribute('href')).toBe('/?demo=prism&destination=Bangkok&start_date=2027-04-10&days=4&adults=2');
  });

  it('builds PRISM hotel-only handoff URLs cleanly across countries', () => {
    expect(buildPrismHandoffUrl({ country: 'Japan', start_date: '2027-04-10', nights: 4, adults: 2, budget: '80,000' }))
      .toBe('/?demo=prism&destination=Kyoto&start_date=2027-04-10&days=5&adults=2&budget=80000');
  });

  it('hides OverBudget banner once booked and shows OvernightWaitNotice when warning is present', () => {
    const basePkg = {
      id: 'pkg-th-1',
      version: 1,
      status: 'PLANNED',
      country: 'Thailand',
      start_date: '2027-04-10',
      end_date: '2027-04-13',
      nights: 3,
      total_inr: 41664,
      departure: { city: 'Mumbai', airport: 'BOM' },
      travelers: { adults: 2, child_ages: [] },
      city_plan: [{ stay_id: 'stay:1', city: 'Bangkok', nights: 3 }],
      budget: { total_inr: 41664, budget_inr: 40000, within_budget: false, over_budget_inr: 1664, remaining_inr: 0 },
      pricing: { flights: 26000, hotels: 9000, airport_transfers: 800, intercity_transfers: 0, attractions: 5864, total_inr: 41664 },
      warnings: [{
        code: 'OVERNIGHT_AIRPORT_WAIT',
        severity: 'warning',
        item_id: 'leg:arrival',
        arrival_time: '21:45',
        pickup_time: '05:30',
        wait_minutes: 465,
        same_day_transfer_name: 'Suvarnabhumi airport taxi to Silom',
        same_day_extra_inr: 738,
        message: 'Your arrival transfer picks up at 05:30 the next morning (7h 45m overnight wait).',
      }],
      days: [],
    };

    bookingStore.setState({
      ...initialBooking,
      result: {
        status: 'OVER_BUDGET',
        packageId: 'pkg-th-1',
        response: { status: 'OVER_BUDGET', package: basePkg, cheapest_total_inr: 41664, shortfall_inr: 1664 },
        error: null,
        focus: 0,
      },
    });

    const { rerender } = render(<PackagePanel />);
    expect(screen.getByText(/Overnight airport wait/i)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Switch to same-day transfer \(\+₹738\)/i })).toBeTruthy();
    expect(screen.getByText(/No package fits your budget/i)).toBeTruthy();

    // Once confirmed/booked, OverBudget must NOT render above the booking confirmation
    bookingStore.setState({
      ...initialBooking,
      result: {
        status: 'OVER_BUDGET',
        packageId: 'pkg-th-1',
        response: {
          status: 'OVER_BUDGET',
          package: { ...basePkg, status: 'BOOKED', booking_reference: '9876543210', updated_at: '2027-04-01T10:00:00Z' },
          cheapest_total_inr: 41664,
          shortfall_inr: 1664,
        },
        error: null,
        focus: 0,
      },
    });
    rerender(<PackagePanel />);
    expect(screen.queryByText(/No package fits your budget/i)).toBeNull();
    expect(screen.getByText('9876543210')).toBeTruthy();
  });

  it('requests resized 240px hotel thumbnails eagerly in ChangeDrawer', () => {
    bookingStore.setState({
      ...initialBooking,
      change: {
        status: 'options',
        target: { kind: 'hotel', label: 'Change hotel' },
        options: {
          kind: 'hotel',
          alternatives: [{
            catalog_id: 'h-1',
            room_id: 'r-1',
            name: 'Riverside Grand',
            room_name: 'Deluxe King',
            valid: true,
            current: false,
            command: { kind: 'CHANGE_HOTEL', stay_id: 's1', hotel_id: 'h-1', room_id: 'r-1' },
            details: { image_url: '/api/hotels/h-1/image', stars: 4 },
          }],
        },
        preview: null,
        error: null,
      },
    });

    render(<ChangeDrawer />);
    const img = document.querySelector('img.option-thumb');
    expect(img.getAttribute('src')).toBe('/api/hotels/h-1/image?w=240');
    expect(img.getAttribute('loading')).toBe('eager');
    expect(screen.getByRole('button', { name: /Choose Riverside Grand · Deluxe King/i })).toBeTruthy();
  });

  it('strips spaces/hyphens in ReservationLookup and falls back to PRISM reservations on 404', async () => {
    const user = userEvent.setup();
    const err404 = Object.assign(new Error('Not found'), { status: 404 });
    getReservation.mockRejectedValueOnce(err404);
    getPrismReservation.mockResolvedValueOnce({
      reference: '1234567890',
      source: 'prism',
      itinerary_id: 'itin-1',
      status: 'BOOKED',
      confirmed_at: '2027-04-01T12:00:00Z',
      trip: {
        destination: 'Bangkok',
        start_date: '2027-04-10',
        end_date: '2027-04-13',
        total_inr: 15000,
        traveler: { adults: 2, children: 0 },
        items: [{ item_id: 'h1', type: 'HOTEL', name: 'Silom Boutique', room_name: 'King Room', price_inr: 15000 }],
      },
    });

    render(<ReservationLookup onClose={() => {}} />);
    await user.type(screen.getByRole('textbox', { name: 'Reservation reference' }), '1234 5678-90');
    await user.click(screen.getByRole('button', { name: 'Find booking' }));

    expect(await screen.findByRole('heading', { name: 'Trip to Bangkok' })).toBeTruthy();
    expect(getReservation).toHaveBeenCalledWith('1234567890');
    expect(getPrismReservation).toHaveBeenCalledWith('1234567890');
  });

  it('omits arrival city next to departure time for FLIGHT items in ReservationDetails', () => {
    render(
      <ReservationDetails
        reservation={{
          reference: '5555555555',
          status: 'BOOKED',
          trip: {
            country: 'Thailand',
            start_date: '2027-04-10',
            end_date: '2027-04-13',
            total_inr: 50000,
            traveler: { adults: 2, children: 0 },
            items: [{
              item_id: 'flight:arrival',
              type: 'FLIGHT',
              name: 'Thai Airways TG318 (BOM → BKK)',
              city: 'Bangkok',
              start: '2027-04-10T16:15',
              end: '2027-04-10T21:45',
              price_inr: 25000,
            }],
          },
        }}
      />,
    );
    const meta = document.querySelector('.reservation-item__meta');
    expect(meta.textContent).toContain('Departs 10 Apr 2027 · 16:15');
    expect(meta.textContent).not.toMatch(/^Bangkok/);
  });

  it('allows booking and confirming a ground-only stay directly inside PrismPlan', async () => {
    const user = userEvent.setup();
    savePrismItinerary.mockResolvedValueOnce({
      itinerary_id: 'itin-bkk-1',
      name: 'Bangkok Balanced',
      revision: 1,
      status: 'SAVED',
    });
    confirmPrismItinerary.mockResolvedValueOnce({
      reference: '7777888899',
      itinerary_id: 'itin-bkk-1',
      source: 'prism',
      status: 'BOOKED',
      total_inr: 14200,
      confirmed_at: '2027-04-01T12:00:00Z',
      trip: { destination: 'Bangkok', items: [] },
    });

    const prefs = { destination: 'Bangkok', start_date: '2027-04-10', days: 4, adults: 2, budget: 60000, interests: ['food'], pace: 'balanced' };
    const plan = {
      id: 'plan-1',
      label: 'Balanced',
      feasible: true,
      hotel: { id: 'h-offer-1', name: 'Silom Boutique', supplier: 'Direct', room: { name: 'Deluxe King', occupancy: 2 } },
      experiences: [],
      selection: { hotel_offer_id: 'h-offer-1', experience_offer_ids: [], locked_offer_ids: [] },
      schedule: [{ day: 1, date: '2027-04-10', events: [] }, { day: 4, date: '2027-04-13', events: [] }],
      metrics: { accommodation: 14200, activities: 0, transport: 0, total: 14200, travel_minutes: 0, fit_score: 90 },
    };
    const discovery = { preferences: prefs, plans: [plan], recommended: plan, hotel_groups: [], experience_groups: [] };
    prismStore.setState({ ...initialPrism, discovery, plan });

    render(<PlanView plan={plan} discovery={discovery} open={vi.fn()} openContent={vi.fn()} motion={null} />);

    await user.click(screen.getByRole('button', { name: /Book & confirm stay/i }));
    await screen.findByRole('heading', { name: /Book & confirm this stay/i });
    await user.click(screen.getByRole('button', { name: /Confirm & book stay/i }));

    expect(await screen.findByText('7777888899')).toBeTruthy();
    expect(screen.getByText(/Your Bangkok stay is booked/i)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Book & confirm stay/i })).toBeNull();
  });
});
