/**
 * What Clara can tell the traveler about the holiday (or the list of holidays) on screen.
 *
 * Every answer is read from the open package. A fact the package does not hold is never guessed.
 * An answer is `{ speech, rows?, focus?, link?, quickPicks? }`: `rows` are [left, right] pairs shown as a small
 * table under the words, and `focus` is the item or date to light up in the itinerary.
 */
import { journeyHref } from '../../state/journey.js';
import { formatDate, formatDay, formatDuration, formatINR, formatTime, formatTravelers, humanize, plural } from '../format.js';
import { pageLink, requestKind } from './claraPages.js';

const WORD_DAYS = ['one|first|1st', 'two|second|2nd', 'three|third|3rd', 'four|fourth|4th', 'five|fifth|5th',
  'six|sixth|6th', 'seven|seventh|7th', 'eight|eighth|8th', 'nine|ninth|9th', 'ten|tenth|10th'];
const MONTHS = 'jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec';
const WEEKDAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];

const fold = (text) => String(text ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const stem = (word) => (word.length > 4 ? word.replace(/s$/, '') : word);
const tokens = (text) => (fold(text).match(/[a-z0-9]+/g) ?? []).filter((w) => w.length > 2 && !/^(?:the|and|for|with)$/.test(w)).map(stem);
const list = (items) => (items.length > 1 ? `${items.slice(0, -1).join(', ')} and ${items.at(-1)}` : items[0] ?? '');
export const visitsOn = (day) => (day?.events ?? []).filter((e) => e.kind === 'ATTRACTION');
const allVisits = (pkg) => (pkg.days ?? []).flatMap((day) => visitsOn(day).map((ev) => ({ day, ev })));
const findEvents = (pkg, kind) => (pkg.days ?? []).flatMap((day) => (day.events ?? []).filter((e) => e.kind === kind).map((ev) => ({ day, ev })));

/**
 * Every day of the trip the words name: "day 3", "the third day", "last day", "12 April", "on Monday".
 * Returns day numbers in the order they were said. A number past the end of the trip is returned as it is.
 */
export function daysNamed(text, pkg) {
  const days = pkg?.days ?? [];
  const said = fold(text);
  const found = [];
  const add = (pattern, pick) => {
    for (const hit of said.matchAll(new RegExp(pattern, 'g'))) {
      const day = pick(hit);
      if (day) found.push([hit.index, day]);
    }
  };
  const byDate = (test) => days.find(({ date }) => date && test(date))?.day_number;
  add(String.raw`\bday\s*(\d{1,2})\b`, (m) => Number(m[1]));
  WORD_DAYS.forEach((words, i) => add(String.raw`\b(?:day (?:${words})|(?:${words}) day)\b`, () => i + 1));
  add(String.raw`\b(?:last|final|departure) day\b`, () => days.at(-1)?.day_number);
  add(String.raw`\barrival day\b`, () => days[0]?.day_number);
  const onDate = (day, month) => byDate((date) => Number(date.slice(8)) === Number(day)
    && (!month || MONTHS.split('|').indexOf(month) === Number(date.slice(5, 7)) - 1));
  add(String.raw`\b(\d{1,2})(?:st|nd|rd|th)?(?: of)? (${MONTHS})[a-z]*\b`, (m) => onDate(m[1], m[2]));
  add(String.raw`\b(${MONTHS})[a-z]* (\d{1,2})(?:st|nd|rd|th)?\b`, (m) => onDate(m[2], m[1]));
  add(String.raw`\b(?:on )?the (\d{1,2})(?:st|nd|rd|th)\b(?! day)`, (m) => onDate(m[1]));
  add(String.raw`\b(${WEEKDAYS.join('|')})(?:day|sday|nesday|rsday|urday)\b`, (m) => {
    const matches = days.filter(({ date }) => date && new Date(`${date}T00:00:00Z`).getUTCDay() === WEEKDAYS.indexOf(m[1]));
    return matches.length === 1 ? matches[0].day_number : null;
  });
  return [...new Set(found.sort((a, b) => a[0] - b[0]).map(([, day]) => day))];
}

// Kinds of place. "The temple" can point at a visit, but "swap the zoo for a temple" asks for a new one.
const KIND_WORDS = new Set(tokens('temple shrine museum gallery park garden gardens beach market tower palace island mosque church '
  + 'arcade street quay bay river city centre center national'));
// "How many nights" is not the Night Safari, so these only count beside another word of the name.
const TIME_WORDS = new Set(['night', 'evening', 'morning', 'day']);

/**
 * The visits the words point at. One match is a clear target, several need a "which one?".
 * A full name wins. Otherwise the visits sharing the most words win, so "night safari" is not "Night Market".
 */
export function visitsNamed(text, pkg, { kinds = true } = {}) {
  const said = fold(text);
  const words = new Set(tokens(text));
  const places = new Set(tokens([pkg?.country, ...(pkg?.city_plan ?? []).map((stay) => stay.city), 'hotel tour visit day'].join(' ')));
  let best = 0;
  let matches = [];
  for (const visit of allVisits(pkg ?? {})) {
    const name = fold(visit.ev.name);
    if (name.length < 3) continue;
    const shared = [...new Set(tokens(name))].filter((w) => words.has(w) && !places.has(w));
    const naming = shared.some((w) => !TIME_WORDS.has(w) && (kinds || !KIND_WORDS.has(w)));
    const score = said.includes(name) ? 100 + name.length
      : naming ? shared.filter((w) => !KIND_WORDS.has(w)).length * 3 + shared.length : 0;
    if (!score || score < best) continue;
    if (score > best) { best = score; matches = []; }
    matches.push(visit);
  }
  return matches;
}

/** Days with the most room first: the fewest visits, then the least time already taken. Full days come before travel days. */
export function daysByRoom(pkg) {
  const days = (pkg?.days ?? []).filter((d) => d.day_type !== 'DEPARTURE');
  const full = days.filter((d) => d.day_type === 'FULL_DAY');
  const busy = (day) => visitsOn(day).reduce((sum, e) => sum + (Date.parse(e.end) - Date.parse(e.start) || 0), 0);
  return [...(full.length ? full : days)].sort((a, b) => visitsOn(a).length - visitsOn(b).length || busy(a) - busy(b));
}
export const freestDay = (pkg) => daysByRoom(pkg)[0] ?? null;

const LABEL = {
  FLIGHT: (e) => `Flight ${e.name}`,
  CHECK_IN: (e) => `Check in: ${e.name}`,
  CHECK_OUT: (e) => `Check out: ${e.name}`,
};
const hours = (e) => [formatTime(e.start), formatTime(e.end)].filter(Boolean).join(' – ');

function aboutDay(day) {
  const visits = visitsOn(day);
  const starts = formatTime(visits[0]?.start);
  const rows = (day.events ?? []).map((e) => {
    const stay = e.display_details;
    const time = e.kind === 'CHECK_IN' ? stay?.check_in_from && `from ${stay.check_in_from}`
      : e.kind === 'CHECK_OUT' ? stay?.check_out_until && `by ${stay.check_out_until}` : hours(e);
    return [time || '', LABEL[e.kind]?.(e) ?? e.name];
  });
  const what = visits.length ? `${plural(visits.length, 'visit')}${starts ? `, from ${starts}` : ''}` : rows.length ? 'no visits yet' : 'nothing planned yet';
  return {
    speech: `Day ${day.day_number} is ${formatDay(day.date)} in ${day.city}, with ${what}.`,
    rows,
    focus: day.date,
    quickPicks: [
      ...(day.day_type === 'DEPARTURE' ? [] : [{ label: 'Add something', text: `Show attractions for day ${day.day_number}` }]),
      ...(visits.length ? [{ label: 'Swap a visit', text: `Swap an attraction on day ${day.day_number}` }] : []),
    ],
  };
}

function aboutMoney(pkg) {
  const p = pkg.pricing ?? {};
  const parts = [['Flights', p.flights], ['Hotels', p.hotels], ['Transfers', (p.airport_transfers ?? 0) + (p.intercity_transfers ?? 0)],
    ['Sightseeing', p.attractions]].filter(([, amount]) => Number.isFinite(amount) && amount > 0);
  const left = pkg.budget_remaining;
  const budget = !Number.isFinite(left) || !Number.isFinite(pkg.budget_inr) ? ''
    : left >= 0 ? ` That leaves ${formatINR(left)} of your ${formatINR(pkg.budget_inr)} budget.`
      : ` That is ${formatINR(-left)} over your ${formatINR(pkg.budget_inr)} budget.`;
  return {
    speech: `Your holiday comes to ${formatINR(pkg.total_inr)} for everyone.${budget}`,
    rows: parts.map(([name, amount]) => [name, formatINR(amount)]),
    quickPicks: [{ label: 'Find a cheaper hotel', text: 'Find a cheaper hotel' }, { label: 'Find a cheaper flight', text: 'Find a cheaper flight' }],
  };
}

function aboutFlights(pkg, said) {
  const flights = findEvents(pkg, 'FLIGHT');
  if (!flights.length) return { speech: 'There are no flights in this itinerary.' };
  const home = /\b(?:return|home|back|leave|leaving|depart|last)\b/.test(said) && !/\bleav\w* (?:india|home)\b/.test(said);
  const there = /\b(?:arriv\w*|land|landing|reach|get there|outbound|first)\b/.test(said) && !home;
  const picked = flights.filter(({ ev }) => (home ? ev.item_id === 'flight:return' : there ? ev.item_id === 'flight:arrival' : true));
  const shown = picked.length ? picked : flights;
  const line = ({ day, ev }) => `${ev.name} on ${formatDay(day.date)}${ev.start?.length > 10 ? ` leaves at ${formatTime(ev.start)}` : ''}${ev.end?.length > 10 ? ` and lands at ${formatTime(ev.end)}` : ''}`;
  return {
    speech: `${shown.map(line).join('. ')}. Times are local.`,
    rows: shown.map(({ ev }) => {
      const d = ev.display_details ?? {};
      return [d.airline ?? 'Flight', [d.stops === 0 ? 'Non-stop' : d.stops && plural(d.stops, 'stop'), d.duration_minutes && formatDuration(d.duration_minutes),
        d.cabin && humanize(d.cabin), formatINR(ev.price_inr)].filter(Boolean).join(' · ')];
    }),
    focus: shown[0].ev.item_id,
    quickPicks: [{ label: 'Find a cheaper flight', text: 'Find a cheaper flight' }, { label: 'What if it is late?', text: 'What if our flight is delayed by 3 hours?' }],
  };
}

function aboutHotels(pkg) {
  const stays = findEvents(pkg, 'CHECK_IN');
  if (!stays.length) return { speech: 'There is no hotel in this itinerary.' };
  const first = stays[0].ev;
  const d = first.display_details ?? {};
  return {
    speech: stays.length > 1 ? `You have ${stays.length} hotels.`
      : `You are staying at ${first.name}${d.area ? ` in ${d.area}` : ''}${d.nights ? ` for ${plural(d.nights, 'night')}` : ''}${d.check_in_from ? `. Check-in is from ${d.check_in_from}` : ''}${d.check_out_until ? ` and check-out is by ${d.check_out_until}` : ''}.${Number.isFinite(first.price_inr) ? ` The stay costs ${formatINR(first.price_inr)}.` : ''}`,
    rows: stays.map(({ day, ev }) => [stays.length > 1 ? `${ev.city ?? day.city}, ${ev.name}` : 'Stay',
      [ev.display_details?.stars && `${ev.display_details.stars}★`, ev.display_details?.room?.name, formatINR(ev.price_inr)].filter(Boolean).join(' · ')]),
    focus: first.item_id,
    quickPicks: [{ label: 'Find a cheaper hotel', text: 'Find a cheaper hotel' }, { label: 'Find a better hotel', text: 'Find a better hotel' }],
  };
}

function aboutVisits(visits) {
  if (visits.length > 1) {
    return { speech: `You have ${visits.length} that fit.`, rows: visits.map(({ day, ev }) => [`Day ${day.day_number} · ${hours(ev)}`, ev.name]), focus: visits[0].ev.item_id };
  }
  const [{ day, ev }] = visits;
  const d = ev.display_details ?? {};
  return {
    speech: `${ev.name} is on Day ${day.day_number}, ${formatDay(day.date)}${formatTime(ev.start) ? `, from ${formatTime(ev.start)}${formatTime(ev.end) ? ` to ${formatTime(ev.end)}` : ''}` : ''}. ${ev.price_inr === 0 ? 'Entry is free' : Number.isFinite(ev.price_inr) ? `It costs ${formatINR(ev.price_inr)} for ${plural(ev.quantity ?? d.tickets ?? 1, 'person', 'people')}` : 'Its price is not listed'}.`,
    focus: ev.item_id,
    visit: ev.name,
    quickPicks: [{ label: 'Swap it', text: `Swap ${ev.name} for something else` }, { label: 'Take it off', text: `Remove ${ev.name}` }],
  };
}

const HELP = {
  speech: 'I look after this holiday. Ask me what is on any day, what it costs, or when you fly. I can also add, move, swap or remove a visit, compare hotels and flights, test a late flight, and save the trip. I always show you a change before making it.',
  quickPicks: [{ label: 'What’s on day 2?', text: 'What is on day 2?' }, { label: 'Which day is free?', text: 'Which day is most free?' }, { label: 'What does it cost?', text: 'What does it cost?' }],
};
const WANTS_CHANGE = /\b(?:swap|shift|switch|replace|change|different|something else|another|instead|other one|trade|move|reschedule|add|include|remove|drop|delete|skip|cancel|take\b.*\b(?:off|out)|cut|upgrade|cheap\w*|better|nicer|faster|quicker|direct|non-?stop|find|search|compare|recommend|suggest|book)\b/;

/** Where the money goes, with the changes that would save the most. */
export function savingTips(pkg) {
  const money = aboutMoney(pkg);
  const dearest = allVisits(pkg).filter(({ ev }) => ev.price_inr > 0).sort((a, b) => b.ev.price_inr - a.ev.price_inr)[0];
  return { ...money, speech: `${money.speech} These are the places to save.`,
    quickPicks: [...money.quickPicks, ...(dearest ? [{ label: `Remove ${dearest.ev.name}`, text: `Remove ${dearest.ev.name}` }] : [])] };
}

/** An answer from the open holiday, or null when the words ask for a change instead. */
export function answerAboutTrip(text, pkg, places = []) {
  const said = fold(text).replace(/[’']/g, '');
  const has = (pattern) => new RegExp(String.raw`\b(?:${pattern})\b`).test(said);

  if (/^(?:hi|hey|hello|namaste|good (?:morning|afternoon|evening))\b[\s\w,!.]{0,12}$/.test(said)) return { ...HELP, speech: `Hello. ${HELP.speech}` };
  if (/^(?:thanks?|thank you|thx|great|perfect|lovely|awesome|nice|cool)\b[\s\w,!.]{0,20}$/.test(said) && !WANTS_CHANGE.test(said)) return { speech: 'You’re welcome. I’m here if you want to change anything.' };
  if (/^help\b/.test(said) || has('what can you do|how do(?:es)? (?:this|you) work|who are you|what do you do')) return HELP;

  // Another holiday is a new search, never an edit of this one.
  if (has('(?:new|another|different|separate) (?:trip|holiday|vacation|itinerary|package)') || (has('plan|book') && requestKind(text) === 'holiday' && has('to|in') && !has('this|it|everything'))) {
    return { speech: 'This page looks after the holiday you have open. I can start another one for you, and this one stays as it is.',
      link: { ...pageLink('holiday', text), label: 'Plan another holiday →' } };
  }
  // A place this holiday does not visit cannot be searched from here.
  const route = fold([pkg.country, ...(pkg.city_plan ?? []).map((s) => s.city)].join('|')).split('|');
  const away = places.find((place) => !route.includes(fold(place)) && has(fold(place)));
  if (away && !visitsNamed(text, pkg, { kinds: false }).length) {
    const here = [...new Set((pkg.city_plan ?? []).map((s) => s.city))];
    return { speech: `This holiday is in ${list(here)}, so I can’t look in ${away} from here. I can take that request to the right page.`,
      link: pageLink(requestKind(text) ?? 'holiday', text),
      quickPicks: [{ label: 'Change my cities', text: 'Change cities' }] };
  }
  // Dates, people and budget decide the flights and rooms, so they belong to the search.
  if ((has('change|edit|update|make|move|shift|extend|shorten|increase|raise|reduce|add|remove|set') && has('dates?|budget|travell?ers?|travel dates|departure city|number of nights|adults?|child(?:ren)?|person|people|nights?')
    && !has('night (?:safari|market|tour|show|cruise|walk)|attractions?|visits?|days? \\d+|hotel|flight') && !visitsNamed(text, pkg, { kinds: false }).length)) {
    return { speech: 'Dates, travellers and budget decide your flights and rooms, so change them in the search form and I will plan again. This holiday stays here until you do.',
      quickPicks: [{ label: 'Edit my search', action: 'EDIT_SEARCH' }] };
  }
  if (has('weather|rain(?:y|ing)?|temperature|forecast|visas?|passports?|currency|exchange rate|insurance|sim card|vaccin\\w*')) {
    return { speech: 'I don’t have that information, so please check an official source. I can tell you anything about this itinerary.' };
  }
  if (has('restaurants?|dinner reservation|where (?:can|should) we eat')) {
    return { speech: 'I can’t book restaurants. I can add a food tour or a market to a day with room.', quickPicks: [{ label: 'Add a food tour', text: 'Add a food tour' }] };
  }

  const [dayNumber] = daysNamed(text, pkg);
  const day = pkg.days?.find((d) => d.day_number === dayNumber);
  if (dayNumber && !day) return { speech: `This holiday has ${plural(pkg.days?.length ?? 0, 'day')}, so there is no Day ${dayNumber}.` };

  // "It is too expensive" and "it is too much" have no single fix. Show where the weight is and offer it.
  if (has('too (?:expensive|costly|much money|pricey)|save (?:some )?money|spend less|make it cheaper|reduce the (?:cost|price|total)|cheaper (?:trip|holiday|overall)|over budget')) return savingTips(pkg);
  if (has('(?:most expensive|priciest|costliest|cheapest) (?:attraction|visit|activity|tour|ticket|thing|one)s?')) {
    const priced = allVisits(pkg).filter(({ ev }) => Number.isFinite(ev.price_inr)).sort((a, b) => (has('cheapest') ? 1 : -1) * (a.ev.price_inr - b.ev.price_inr));
    if (priced.length) return aboutVisits(priced.slice(0, 1));
  }
  if (has('compare (?:the )?(?:suppliers?|prices|tickets)|other suppliers?|cheaper ticket')) {
    const [visit] = visitsNamed(text, pkg);
    const on = visit?.day ?? day ?? freestDay(pkg);
    if (on) return { speech: `Suppliers sell the same visit at different prices. The Sightseeing page compares them for Day ${on.day_number}.`, focus: visit?.ev.item_id ?? on.date, link: compareTours(on) };
  }
  if (has('too (?:busy|full|packed|hectic|tiring|much)|more relaxed|less busy|slow(?:er)? pace|busiest|most packed|slow (?:it )?down')) {
    const busiest = [...(pkg.days ?? [])].sort((a, b) => visitsOn(b).length - visitsOn(a).length)[0];
    const visits = visitsOn(day ?? busiest);
    if (!visits.length) return { speech: 'There are no visits to take off.' };
    return { ...aboutDay(day ?? busiest), speech: `Day ${(day ?? busiest).day_number} has ${plural(visits.length, 'visit')}${day ? '' : ', the most of any day'}. Which one should I take off?`,
      quickPicks: visits.map((ev) => ({ label: ev.name, text: `Remove ${ev.name}` })) };
  }
  if (has('(?:which|what|any) (?:\\w+ ){0,3}(?:free|empty|open|lightest|least busy)|free (?:day|time)|least busy|most free|room for')) {
    const free = day ?? freestDay(pkg);
    if (free) {
      const visits = visitsOn(free);
      return { ...aboutDay(free), speech: `${day ? '' : 'Your most open day is '}Day ${free.day_number}, ${formatDay(free.date)}${day ? ' has' : ', with'} ${visits.length ? plural(visits.length, 'visit') : 'nothing planned'}.`,
        quickPicks: [{ label: `Add to Day ${free.day_number}`, text: `Show attractions for day ${free.day_number}` }] };
    }
  }

  if (/^(?:is|are) (?:my|our|the) (?:\w+ )?flights?\b/.test(said)) return aboutFlights(pkg, said);
  const disliked = has('dont (?:like|want)|do not (?:like|want)|hate|boring|not interested|not keen') && visitsNamed(text, pkg);
  if (disliked?.length) {
    return { ...aboutVisits(disliked), ...(disliked.length === 1
      ? { speech: `${disliked[0].ev.name} is on Day ${disliked[0].day.day_number}. Shall I swap it or take it off?` }
      : { speech: 'Which one should I take off?', quickPicks: disliked.map(({ ev }) => ({ label: ev.name, text: `Remove ${ev.name}` })) }) };
  }
  // "Hotels near Marina Bay" looks for hotels. "Show me museums" looks for new ones, "which museums do we have" does not.
  if (WANTS_CHANGE.test(said) || (has('hotels') && !has('my|our|which|what|how'))) return null;
  const visits = visitsNamed(text, pkg, { kinds: !/^(?:show|see|list|give|(?:i|we) (?:\w+ )?(?:want|like|love))\b/.test(said) });
  const asks = /\?\s*$/.test(text) || /^(?:what|whats|when|whens|where|wheres|which|who|how|is|are|do|does|did|will|tell|show|list|give|see|read|and|remind)\b/.test(said);
  if (!asks && !day && !visits.length) return null;
  if (has('(?:my|our|the) flights?|(?:when|what time) (?:do|are|is|does|will) (?:we|i|the|our|my) (?:\\w+ )?(?:fly\\w*|land\\w*|leav\\w*|depart\\w*|arriv\\w*|reach|get (?:home|there|back))|flight (?:details|times?|number)|which airline')) return aboutFlights(pkg, said);
  if (!visits.length && has('how much|cost|costs|price|total|spent|spending|budget|money|bill')) {
    const part = [['hotels?|stay|room', aboutHotels], ['flights?|airfare', (p) => aboutFlights(p, said)]].find(([words]) => has(words));
    return part ? part[1](pkg) : aboutMoney(pkg);
  }
  if (has('how long|how many (?:nights|days)|when (?:do|does|is|are|will) (?:we|i|my|our|the) (?:\\w+ )?(?:trip|holiday|start|begin|end|travel\\w*|go|going)|what dates|(?:my|our|the|trip|travel) dates') && !visits.length) {
    return { speech: `You are away for ${plural(pkg.nights, 'night')}, from ${formatDate(pkg.start_date)} to ${formatDate(pkg.end_date)}.`,
      rows: (pkg.city_plan ?? []).map((s) => [s.city, plural(s.nights, 'night')]) };
  }
  if (has('transfers?|airport (?:pick ?up|van|taxi)|(?:from|to|at|for) the airport|how do we get')) {
    const legs = findEvents(pkg, 'TRANSFER');
    return legs.length ? { speech: `You have ${plural(legs.length, 'transfer')} arranged.`, rows: legs.map(({ day: d, ev }) => [`Day ${d.day_number} · ${hours(ev)}`, ev.name]), focus: legs[0].ev.item_id }
      : { speech: 'There are no transfers in this itinerary.' };
  }
  if (has('(?:which|what|my|our|the) hotels?|where (?:are|do|will) (?:we|i) (?:stay\\w*|sleep\\w*)|check-?(?:in|out)|check (?:in|out)|room type|what room')) return aboutHotels(pkg);
  if (visits.length && !(day && !has('when|time|how|where'))) return aboutVisits(visits);
  // "What can we do on day 3" looks for more. "What are we doing on day 3" reads the plan.
  if (has('(?:can|could|should) (?:we|i|you)|else|things to do|options|available|ideas')) return null;
  if (day && !has('attractions?|activit\\w*|tours?|hotels?|flights?') || (day && has('whats|what is|what are we|my|our|plan'))) return aboutDay(day);
  if (has('who|how many (?:people|travell?ers|of us)|for how many')) return { speech: `This holiday is for ${formatTravelers(pkg.travelers ?? {})}.` };
  if (has('(?:my|our|the|whole|full) (?:trip|holiday|plan|itinerary|schedule|attractions|activities|visits|tours|sightseeing)|whats (?:included|planned)|what is (?:included|planned)|what (?:are|will) we (?:doing|seeing|visiting|do|see)|overview|summary')) {
    const days = (pkg.days ?? []).filter((d) => visitsOn(d).length);
    return { speech: `You have ${plural(allVisits(pkg).length, 'visit')} over ${plural(pkg.days?.length ?? 0, 'day')} in ${list([...new Set((pkg.city_plan ?? []).map((s) => s.city))])}.`,
      rows: days.map((d) => [`Day ${d.day_number}`, visitsOn(d).map((e) => e.name).join(', ')]) };
  }
  if (/^(?:is|do|does|are|did|will)\b/.test(said) && has('included?|have|going|visit\\w*|see(?:ing)?|part of')) {
    return { speech: 'I can’t find that in this holiday.', quickPicks: [{ label: 'See the whole plan', text: 'Show my itinerary' }] };
  }
  return null;
}

/** Suppliers sell the same visit at different prices. The Sightseeing page compares them for the day. */
export const compareTours = (day) => ({ label: 'Compare suppliers on Sightseeing →', href: journeyHref('sightseeing', { destination: day.city, date: day.date }) });

const optionName = (option, index) => `Option ${index + 1}${option.cities?.length ? `, ${option.cities.join(' → ')}` : ''}`;
const measures = [
  [/\b(?:cheap\w*|lowest|least expensive|budget|save money)\b/, 'cheapest', (o) => o.total_inr, 1, (v) => formatINR(v)],
  [/\b(?:fast\w*|quick\w*|short\w*|least travel\w*|less travel\w*)\b/, 'fastest', (o) => o.metrics?.travel_minutes, 1, (v) => `${formatDuration(v)} of travel`],
  [/\b(?:best[- ]?rated|highest[- ]?rated|best|top|luxur\w*|nicest|stars?)\b/, 'best rated', (o) => (o.over_budget ? null : o.metrics?.weighted_hotel_stars), -1, (v) => `${Number(v.toFixed(1))}★ hotels`],
];

/** Questions about the list of holidays: they are answered, and only a clear choice opens one. */
export function answerAboutOptions(text, options) {
  const said = fold(text).replace(/[’']/g, '');
  const asks = /\?\s*$/.test(text) || /^(?:what|whats|which|how|is|are|tell|compare|show|why|does|do)\b/.test(said);
  if (!asks) return null;
  for (const [words, name, value, direction, show] of measures) {
    if (!words.test(said)) continue;
    const ranked = options.map((option, index) => ({ option, index, value: value(option) }))
      .filter((entry) => Number.isFinite(entry.value)).sort((a, b) => direction * (a.value - b.value));
    if (!ranked.length) return { speech: `These holidays do not list enough to say which is ${name}.` };
    const [first] = ranked;
    return { speech: `${optionName(first.option, first.index)}, is the ${name}: ${show(first.value)}.`.replace(/,,/g, ','), option: first.option,
      rows: ranked.map((entry) => [optionName(entry.option, entry.index), show(entry.value)]),
      quickPicks: [{ label: `Open Option ${first.index + 1}`, text: `Open option ${first.index + 1}` }] };
  }
  return { speech: `You have ${plural(options.length, 'holiday')} to choose from.`,
    rows: options.map((option, index) => [optionName(option, index), formatINR(option.total_inr)]),
    quickPicks: [{ label: 'Which is cheapest?', text: 'Which is the cheapest?' }, { label: 'Which is fastest?', text: 'Which is the fastest?' }] };
}
