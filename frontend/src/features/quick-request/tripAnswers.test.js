import { describe, expect, it } from 'vitest';
import { parseItineraryCommand } from './itineraryActions.js';
import { freestDay } from './tripAnswers.js';

const visit = (date, start, end, id, name, price = 0, city = 'Tokyo') => ({
  kind: 'ATTRACTION', item_id: `visit:${id}`, catalog_id: id, name, city, start: `${date}T${start}`, end: `${date}T${end}`, price_inr: price, quantity: 2,
});
const day = (day_number, date, city, day_type, events) => ({ day_number, date, city, day_type, events });
/** Six days: Tokyo, then Kyoto. Day 5 is empty. */
const PKG = {
  id: 'p1', version: 1, status: 'PLANNED', country: 'Japan', start_date: '2027-04-10', end_date: '2027-04-15', nights: 5,
  travelers: { adults: 2, child_ages: [6] }, total_inr: 300000, budget_inr: 350000, budget_remaining: 50000,
  pricing: { flights: 120000, hotels: 150000, airport_transfers: 6000, intercity_transfers: 4000, attractions: 20000 },
  city_plan: [{ city: 'Tokyo', nights: 3, hotel_name: 'Grand Sumida Hotel' }, { city: 'Kyoto', nights: 2, hotel_name: 'Gion House' }],
  days: [
    day(1, '2027-04-10', 'Tokyo', 'ARRIVAL', [
      { kind: 'FLIGHT', item_id: 'flight:arrival', name: 'AV 1 BLR to HND', start: '2027-04-10T01:00', end: '2027-04-10T12:00', price_inr: 60000 },
      { kind: 'CHECK_IN', item_id: 'stay:1', name: 'Grand Sumida Hotel', city: 'Tokyo', start: '2027-04-10', price_inr: 90000, display_details: { nights: 3, check_in_from: '15:00' } }]),
    day(2, '2027-04-11', 'Tokyo', 'FULL_DAY', [
      visit('2027-04-11', '09:00', '10:30', 'sensoji', 'Senso-ji Temple'),
      visit('2027-04-11', '11:00', '13:00', 'natmus', 'Tokyo National Museum', 4000),
      visit('2027-04-11', '19:30', '22:00', 'safari', 'Night Safari', 9000)]),
    day(3, '2027-04-12', 'Tokyo', 'FULL_DAY', [visit('2027-04-12', '10:00', '12:00', 'tower', 'Tokyo Tower', 5000)]),
    day(4, '2027-04-13', 'Kyoto', 'FULL_DAY', [
      { kind: 'CHECK_IN', item_id: 'stay:2', name: 'Gion House', city: 'Kyoto', start: '2027-04-13', price_inr: 60000 },
      visit('2027-04-13', '10:00', '12:00', 'kinkaku', 'Kinkaku-ji', 2000, 'Kyoto')]),
    day(5, '2027-04-14', 'Kyoto', 'FULL_DAY', []),
    day(6, '2027-04-15', 'Kyoto', 'DEPARTURE', [{ kind: 'FLIGHT', item_id: 'flight:return', name: 'AV 2 KIX to BLR', start: '2027-04-15T14:00', end: '2027-04-15T21:00', price_inr: 60000 }]),
  ],
};
const places = ['Japan', 'Tokyo', 'Kyoto', 'Osaka', 'Dubai', 'Bali'];
const ask = (text, extra) => parseItineraryCommand(text, { pkg: PKG, places, ...extra });

describe('Clara answers questions about the open holiday', () => {
  it.each([
    ['what is on day 2?', /^Day 2 is Sun 11 Apr in Tokyo, with 3 visits, from 09:00/],
    ['what are we doing on 12 April', /^Day 3 is/],
    ['the plan for Tuesday', /^Day 4 is/],
    ['what about the last day', /^Day 6 is/],
    ['day 5', /^Day 5 is .*nothing planned yet/],
    ['what is on day 12', /has 6 days, so there is no Day 12/],
    ['how much does it cost', /₹3,00,000 for everyone. That leaves ₹50,000/],
    ['how much budget is left', /leaves ₹50,000/],
    ['it is too expensive', /places to save/],
    ['where are we staying', /2 hotels/],
    ['when do we fly home', /^AV 2 KIX to BLR on Thu 15 Apr leaves at 14:00/],
    ['when do we land', /^AV 1 BLR to HND .* lands at 12:00/],
    ['when is the night safari', /^Night Safari is on Day 2.* from 19:30 to 22:00. It costs ₹9,000 for 2 people/],
    ['is the tokyo tower included', /^Tokyo Tower is on Day 3/],
    ['is the eiffel cruise included', /can’t find that/],
    ['how many nights', /away for 5 nights/],
    ['who is travelling', /2 adults · 1 child \(6\)/],
    ['which day is free', /Day 5, Wed 14 Apr, with nothing planned/],
    ['this is too busy', /^Day 2 has 3 visits, the most of any day/],
    ['do we need a visa', /don’t have that information/],
    ['change the dates', /change them in the search form/],
    ['make it 5 nights', /change them in the search form/],
    ['cancel the trip', /Nothing is booked yet/],
    ['remove the hotel', /can’t take them out/],
    ['I hate museums', /^Tokyo National Museum is on Day 2. Shall I swap it or take it off/],
  ])('"%s"', (text, reply) => {
    const { kind, answer } = ask(text);
    expect(kind).toBe('ANSWER');
    expect(answer.speech).toMatch(reply);
  });

  it('points to the right page for a place this holiday does not visit', () => {
    expect(ask('hotels in Dubai').answer.link.href).toBe('/?demo=prism&ask=hotels+in+Dubai');
    expect(ask('show me tours in Bali').answer.link.href).toBe('/?view=sightseeing&ask=show+me+tours+in+Bali');
    expect(ask('plan another trip to Bali').answer.link.href).toBe('/?view=trips&ask=plan+another+trip+to+Bali');
    expect(ask('find a cheaper hotel in Kyoto').kind).toBe('SWAP_HOTEL');
  });

  it('finds the most open day by visits, then by time', () => {
    expect(freestDay(PKG).day_number).toBe(5);
    expect(freestDay({ days: PKG.days.slice(0, 4) }).day_number).toBe(3);
  });
});

describe('Clara changes only what was clearly meant', () => {
  const target = (command) => [command.kind, command.named?.ev.name, command.toDay?.day_number ?? command.dayNumber ?? null];
  it.each([
    ['remove the night safari', ['REMOVE_ATTRACTION', 'Night Safari', null]],
    ['take the tower off', ['REMOVE_ATTRACTION', 'Tokyo Tower', null]],
    ['swap the temple for a museum', ['SWAP_ATTRACTION', 'Senso-ji Temple', null]],
    ['shift the attraction on day 3 to something else', ['SWAP_ATTRACTION', 'Tokyo Tower', 3]],
    ['move night safari to day 3', ['MOVE_ATTRACTION', 'Night Safari', 3]],
    ['shift the tower a day earlier', ['MOVE_ATTRACTION', 'Tokyo Tower', 2]],
    ['can we do the tower on day 2 instead', ['MOVE_ATTRACTION', 'Tokyo Tower', 2]],
    ['show me tours for day 3', ['BROWSE_ATTRACTIONS', undefined, 3]],
    ['what else can we do on day 4', ['BROWSE_ATTRACTIONS', undefined, 4]],
    ['add something on day 5', ['ADD_ATTRACTION', undefined, 5]],
    ['swap the attraction on day 5', ['ADD_ATTRACTION', undefined, 5]],
    ['find a cheaper hotel', ['SWAP_HOTEL', undefined, null]],
    ['is there a direct flight home', ['SWAP_FLIGHT', undefined, null]],
    ['what if our flight is 2 hours late', ['DELAY_RESCUE', undefined, null]],
    ['how do I book this', ['CONFIRM_HELP', undefined, null]],
  ])('"%s"', (text, expected) => expect(target(ask(text))).toEqual(expected));

  it.each([
    ['remove an attraction on day 2', /Day 2 has 3 visits. Which one/],
    ['swap an attraction', /Which one do you mean/],
    ['remove the eiffel tower', /can’t find “eiffel tower”/],
    ['move night safari to day 5', /is in Tokyo, and you are in Kyoto on Day 5/],
    ['move night safari', /Which day should Night Safari move to/],
    ['add the night safari on day 3', /already on Day 2/],
  ])('asks first: "%s"', (text, reply) => {
    const { kind, answer } = ask(text);
    expect(kind).toBe('ANSWER');
    expect(answer.speech).toMatch(reply);
  });

  it('understands "it" and "and on day 4?" from what was just discussed', () => {
    const { answer } = ask('when is the night safari');
    expect(target(ask('take it off', { previous: { visit: answer.visit } }))).toEqual(['REMOVE_ATTRACTION', 'Night Safari', null]);
    expect(target(ask('move it to day 3', { previous: { visit: answer.visit } }))).toEqual(['MOVE_ATTRACTION', 'Night Safari', 3]);
    const museums = ask('add a museum on day 3');
    expect(ask('what about day 4', { previous: museums })).toMatchObject({ kind: 'ADD_ATTRACTION', dayNumber: 4, pref: { categories: ['museum'] } });
  });
});

describe('Clara compares the list of holidays', () => {
  const options = [
    { option_id: 'a', cities: ['Tokyo'], total_inr: 300000, metrics: { travel_minutes: 400, weighted_hotel_stars: 3 } },
    { option_id: 'b', cities: ['Tokyo', 'Kyoto'], total_inr: 250000, metrics: { travel_minutes: 900, weighted_hotel_stars: 4.5 } },
  ];
  const choose = (text, previous) => parseItineraryCommand(text, { options, previous });
  it('answers a question and opens only what was chosen', () => {
    const cheapest = choose('which is the cheapest?');
    expect(cheapest).toMatchObject({ kind: 'ANSWER', answer: { option: options[1] } });
    expect(cheapest.answer.speech).toBe('Option 2, Tokyo → Kyoto, is the cheapest: ₹2,50,000.');
    expect(choose('open it', { option: options[1] })).toEqual({ kind: 'CHOOSE_OPTION', option: options[1] });
    expect(choose('open option 1')).toEqual({ kind: 'CHOOSE_OPTION', option: options[0] });
    expect(choose('the second one')).toEqual({ kind: 'CHOOSE_OPTION', option: options[1] });
    expect(choose('option 7').answer.speech).toMatch(/no option 7/);
    expect(choose('I want a beach').kind).toBe('UNKNOWN');
  });
});
