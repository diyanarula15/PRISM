import { describe, expect, it, vi } from 'vitest';
import { offerElsewhere, requestKind, withTripDays } from './claraPages.js';

vi.mock('../../state/journey.js', () => ({ journeyHref: () => '/?package=p1' }));

const phrases = {
  holiday: [
    'Book a holiday from Bangalore to Singapore for 2 people',
    '7 nights in Singapore from Bengaluru, 10 April, 3.5 lakh',
    'a week in Singapore for two',
    'plan a trip to Bali',
    'cheap flights to Dubai',
    'plan a 5 day holiday in Dubai from Bangalore',
    'I want to fly from Delhi to Bali with my wife',
    'family vacation to Japan in April',
    'honeymoon in Bali for 6 nights with flights and hotel',
    '5 day trip to Dubai',
    'hotel and flights to Kyoto',
    'book a night in Dubai',
    'Bangalore, from Bangalore to Singapore in April',
  ],
  stays: [
    'hotels in Dubai with a pool',
    'hotel near Marina Bay for 3 nights',
    'a room in Kyoto for two nights',
    '4 star resort in Bali under 8000 a night',
    'find somewhere to stay in Bangkok',
    'I only need a hotel in Singapore, no flights',
    'cheap accommodation in Jaipur',
  ],
  sightseeing: [
    'Desert safari in Dubai with dinner and hotel pickup',
    'day trip from Kyoto with lunch',
    'book a night safari on 12 April with transfers',
    'evening tour with local food for 2 on 12 April',
    'holiday activities in Dubai',
    'things to do on our honeymoon in Bali',
    'tours near my hotel in Singapore',
    'what can we do in Singapore for free',
    'museums in Kyoto',
    'tickets for the theme park',
    'one night safari ticket',
  ],
};

describe('requestKind', () => {
  for (const [kind, list] of Object.entries(phrases)) {
    it.each(list)(`reads "%s" as ${kind}`, (text) => expect(requestKind(text)).toBe(kind));
  }
  it.each(['Louvre in Paris', 'Burj Khalifa', 'with dinner', 'something cheaper', 'Kyoto', 'on 12 April', ''])(
    'does not guess for "%s"', (text) => expect(requestKind(text)).toBe(null));
});

describe('offerElsewhere', () => {
  it('stays silent on the right page and for anything unclear', () => {
    for (const [kind, list] of Object.entries(phrases)) for (const text of list) expect(offerElsewhere(text, kind)).toBe(null);
    for (const page of Object.keys(phrases)) expect(offerElsewhere('something cheaper', page)).toBe(null);
  });
  it('offers the page that does the job, with the request carried over', () => {
    expect(offerElsewhere('cheap flights to Dubai', 'sightseeing').href).toBe('/?view=trips&ask=cheap+flights+to+Dubai');
    expect(offerElsewhere('hotels in Dubai', 'sightseeing').href).toBe('/?demo=prism&ask=hotels+in+Dubai');
    expect(offerElsewhere('museums in Kyoto', 'holiday').href).toBe('/?view=sightseeing&ask=museums+in+Kyoto');
    expect(offerElsewhere('museums in Kyoto', 'stays').href).toBe('/?view=sightseeing&ask=museums+in+Kyoto');
  });
  it('sends questions about the planned holiday back to it', () => {
    const pkg = { country: 'Singapore' };
    for (const text of ['what is my total', 'change the hotel', 'show my itinerary', 'when is our flight']) {
      expect(offerElsewhere(text, 'sightseeing', { pkg })).toMatchObject({ href: '/?package=p1', label: 'Open my Singapore holiday →' });
    }
    expect(offerElsewhere('show my itinerary', 'sightseeing')?.href).not.toBe('/?package=p1');
    for (const text of ['my budget is 5000', 'tours near our hotel', 'after our flight lands, what can we do']) {
      expect(offerElsewhere(text, 'sightseeing', { pkg })?.href).not.toBe('/?package=p1');
    }
  });
  it('drops the offer when the request filled this page’s own form, unless it asks for flights', () => {
    expect(offerElsewhere('5 days in Kyoto for 2, temples and street food', 'stays', { filled: 4 })).toBe(null);
    expect(offerElsewhere('7 nights in Singapore for 2 in a nice hotel', 'holiday', { filled: 3 })).toBe(null);
    expect(offerElsewhere('flights and hotel in Bali for 2', 'stays', { filled: 2 }).kind).toBe('holiday');
  });
});

describe('withTripDays', () => {
  const pkg = { start: '2027-04-10', end: '2027-04-16', cities: ['Singapore', 'Bali'],
    stops: [{ city: 'Singapore', check_in: '2027-04-10', check_out: '2027-04-13' }, { city: 'Bali', check_in: '2027-04-13', check_out: '2027-04-16' }] };
  it.each([
    ['something for day 3', 'something in Singapore on 2027-04-12'],
    ['food tour on day 4 of my trip', 'food tour in Bali on 2027-04-13'],
    ['museums on the second day', 'museums in Singapore on 2027-04-11'],
    ['what can we do on the last day', 'what can we do in Bali on 2027-04-16'],
    ['tours for my holiday', 'tours for my holiday in Singapore'],
    ['temples for my trip in Bali', 'temples for my trip in Bali'],
    ['day 20', 'day 20'],
    ['half day tour', 'half day tour'],
  ])('turns "%s" into "%s"', (text, expected) => expect(withTripDays(text, pkg)).toBe(expected));
  it('changes nothing without a holiday', () => expect(withTripDays('something for day 3', null)).toBe('something for day 3'));
});
