/**
 * Clara Live Itinerary Decision & Preview-First Action Engine.
 *
 * Parses natural post-search instructions ("shift the attraction on Day 2 to something else",
 * "find me a cheaper hotel in Dubai with a pool", "what if our flight is delayed by 3 hours?",
 * "save this trip", "pick the best rated option") and previews authoritative backend options
 * with zero artificial delays.
 *
 * Safety invariants:
 * - Never fabricates prices, schedules, or amenities.
 * - Never mutates an itinerary without explicit traveler confirmation (`pendingProposal` -> `applyClaraProposal`).
 * - Always provides a one-click `undoClaraAction` after applying a change.
 * - Never confirms/books a reservation automatically.
 * - Restores a removed attraction automatically if no valid alternative fits during an attraction swap.
 */
import {
  applyDelayRescue,
  bookingStore,
  choosePackageOption,
  clearClaraHighlight,
  commitClaraPackageResponse,
  openChange,
  openDelayRescue,
  refreshSavedTrips,
  selectDelay,
  setClaraHighlight,
  showInItinerary,
} from '../../state/bookingStore.js';
import { answerAboutOptions, answerAboutTrip, compareTours, daysByRoom, daysNamed, freestDay, savingTips, visitsNamed, visitsOn } from './tripAnswers.js';
import { saveTrip } from '../../services/savedTripsApi.js';
import {
  applyPackageChange,
  getPackageOptions,
  previewPackageChange,
} from '../../services/travelApi.js';
import { defaultTripName } from '../saved-trips/SaveTripButton.jsx';
import { buildPrismHandoffUrl, formatDay, formatINR, formatSignedINR } from '../format.js';

const CATEGORY_HINTS = [
  ['culture', /\b(?:cultur(?:e|al)|temples?|shrines?|heritage|historic(?:al)?|palaces?|traditional|mosques?|church(?:es)?)\b/i],
  ['museum', /\b(?:museums?|galler(?:y|ies)|art|exhibit(?:ion)?s?)\b/i],
  ['nature', /\b(?:nature|parks?|gardens?|beach(?:es)?|mountains?|scenic|outdoors?|botanical|forests?|islands?|wildlife)\b/i],
  ['food', /\b(?:food|markets?|street food|culinary|dining|taste|ramen|cafes?)\b/i],
  ['shopping', /\b(?:shop(?:ping|s)?|malls?|souvenirs?|bazaars?|district)\b/i],
  ['adventure', /\b(?:adventures?|thrill|theme parks?|water|hik(?:e|es|ing)|cruises?|boats?|rides?)\b/i],
  ['landmark', /\b(?:landmarks?|towers?|views?|observation|skyline|iconic|famous)\b/i],
  ['entertainment', /\b(?:entertainment|a show|shows|nightlife|aquariums?|zoos?|interactive)\b/i],
];

const HOTEL_AMENITY_PATTERNS = [
  ['pool', /\b(?:swimming\s+pool|pool|poolside|infinity\s+pool)\b/i],
  ['spa', /\b(?:spa|sauna|massage|wellness)\b/i],
  ['gym', /\b(?:gym|fitness\s+cent(?:er|re)|workout)\b/i],
  ['breakfast', /\b(?:breakfast|free\s+breakfast|complimentary\s+breakfast)\b/i],
  ['wi-fi', /\b(?:wi-?fi|free\s+internet)\b/i],
  ['wheelchair access', /\b(?:wheelchair(?:\s+accessible)?|step[- ]?free|mobility\s+accessible|accessible\s+room)\b/i],
  ['parking', /\b(?:parking|valet|car\s+park)\b/i],
  ['beachfront', /\b(?:beachfront|private\s+beach|ocean\s+view|sea\s+view)\b/i],
  ['balcony', /\b(?:balcony|terrace)\b/i],
];

function extractPreference(text) {
  const t = text.toLowerCase();
  const categories = CATEGORY_HINTS.filter(([, re]) => re.test(t)).map(([cat]) => cat);
  const requestedAmenities = HOTEL_AMENITY_PATTERNS.filter(([, re]) => re.test(t)).map(([name]) => name);
  return {
    cheaper: /\b(?:cheap(?:er|est)?|budget|less expensive|affordable|save money|lower price|free)\b/i.test(t),
    cheapest: /\b(?:cheapest|lowest)\b/i.test(t),
    freeOnly: /\bfree\b/i.test(t),
    upgrade: /\b(?:better|best|upgrade|luxury|nicer|higher[- ]rated|top[- ]rated|5[- ]?star|five[- ]?star|premium|closer|central)\b/i.test(t),
    faster: /\b(?:fast(?:er|est)?|quick(?:er|est)?|shorter|short(?:er)?|non[- ]?stop|direct)\b/i.test(t),
    nonStop: /\b(?:non[- ]?stop|direct)\b/i.test(t),
    childFriendly: /\b(?:kid|child|family)[- ]?friendly\b/i.test(t),
    categories,
    requestedAmenities,
  };
}

function findCityMention(text, pkg) {
  const lower = text.toLowerCase();
  for (const stay of pkg?.city_plan ?? []) {
    if (stay.city && lower.includes(stay.city.toLowerCase())) return stay;
  }
  return null;
}

function extractDelayMinutes(text) {
  const mHr = text.match(/\b(\d|one|two|three|four)\s*(?:h|hr|hrs|hours?)\b/i);
  const words = { one: 1, two: 2, three: 3, four: 4 };
  if (mHr) {
    const raw = mHr[1].toLowerCase();
    const hrs = Number(words[raw] ?? raw);
    const mins = hrs * 60;
    if (mins <= 60) return 60;
    if (mins <= 120) return 120;
    if (mins <= 180) return 180;
    return 240;
  }
  const mMin = text.match(/\b(60|120|180|240)\s*(?:m|min|mins|minutes?)\b/i);
  if (mMin) return Number(mMin[1]);
  return 180;
}

const answerRe = (words) => new RegExp(`^(?:${words})(?:[\\s,.!]+(?:${words}|please|thanks|thank you))*[\\s,.!]*$`, 'i');
const YES_RE = answerRe('yes|yeah|yep|sure|ok(?:ay)?|go ahead|do it|do that|apply(?: (?:it|that|this|the change|change))?|confirm|sounds good|perfect|haan');
const NO_RE = answerRe("no|nope|nah|never ?mind|don't|do not|cancel|keep(?: (?:it|this|current|the current one))?|leave it|not now|nahi");
const ANOTHER_RE = /\b(?:another|different|something else|other|next one|not (?:this|that)(?: one)?)\b/i;

/** "something cheaper", "with a pool" or "on day 3" continues the last topic. Null when the text adds nothing to it. */
function continueTopic(text, previous, { pref, dayNumber, pkg }) {
  if (!previous?.pref) return null;
  const cityStay = findCityMention(text, pkg);
  const another = ANOTHER_RE.test(text);
  const asks = another || pref.cheaper || pref.upgrade || pref.faster || pref.nonStop || pref.childFriendly
    || pref.categories.length || pref.requestedAmenities.length || dayNumber || cityStay;
  if (!asks) return null;
  const was = previous.pref;
  return {
    ...previous,
    // a new day or city means a different item, not a different suggestion for the same one
    ...(dayNumber ? { dayNumber, named: null } : {}),
    ...(cityStay ? { cityStay } : {}),
    exclude: another ? previous.exclude : [],
    pref: {
      ...was,
      cheaper: pref.cheaper || (was.cheaper && !pref.upgrade),
      cheapest: pref.cheapest,
      freeOnly: pref.freeOnly || (was.freeOnly && !pref.upgrade),
      upgrade: pref.upgrade || (was.upgrade && !pref.cheaper),
      faster: pref.faster || was.faster,
      nonStop: pref.nonStop || was.nonStop,
      childFriendly: pref.childFriendly || was.childFriendly,
      categories: pref.categories.length ? pref.categories : was.categories,
      requestedAmenities: [...new Set([...was.requestedAmenities, ...pref.requestedAmenities])],
    },
  };
}

const narrow = (visits, dayNumber) => {
  const onDay = dayNumber ? visits.filter(({ day }) => day.day_number === dayNumber) : [];
  return onDay.length ? onDay : visits;
};

/** Act on the one visit the words point at. When several fit, or none does, ask instead of guessing. */
function withVisit(text, pkg, dayNumber, named, verb, act) {
  // "The eiffel tower" shares only a kind of place with Tokyo Tower. That is not a match.
  const stray = named.length === 1 && !visitsNamed(text, pkg, { kinds: false }).length
    && nameWords(text).filter((word) => !named[0].ev.name.toLowerCase().includes(word.replace(/s$/, '')));
  if (named.length === 1 && !stray?.length) return act(named[0]);
  const phrase = (ev) => (verb === 'Swap' ? `Swap ${ev.name} for something else` : `${verb} ${ev.name}`);
  const ask = (speech, visits) => ({ kind: 'ANSWER', answer: { asks: true, speech, focus: dayNumber ? visits[0].day.date : null,
    quickPicks: visits.map(({ ev }) => ({ label: ev.name, text: phrase(ev) })) } });
  if (named.length) return ask(stray?.length ? `I can’t find “${nameWords(text).join(' ')}” in this holiday. Did you mean this?` : 'Which one do you mean?', named);

  const all = (pkg.days ?? []).flatMap((day) => visitsOn(day).map((ev) => ({ day, ev })));
  if (!all.length) return { kind: 'ANSWER', answer: { speech: 'There are no visits in this holiday yet.', quickPicks: [{ label: 'Add one', text: 'Add an attraction' }] } };
  const unknown = nameWords(text);
  if (dayNumber) {
    const onDay = all.filter(({ day }) => day.day_number === dayNumber);
    if (!onDay.length) return { kind: 'ANSWER', answer: { speech: `There are no visits on Day ${dayNumber}.`, quickPicks: [{ label: 'Add one', text: `Add an attraction on day ${dayNumber}` }] } };
    if (onDay.length === 1 && !unknown.length) return act(onDay[0]);
    return ask(unknown.length ? `I can’t find “${unknown.join(' ')}” on Day ${dayNumber}. Did you mean one of these?` : `Day ${dayNumber} has ${onDay.length} visits. Which one?`, onDay);
  }
  if (all.length === 1 && !unknown.length) return act(all[0]);
  const lead = unknown.length ? `I can’t find “${unknown.join(' ')}” in this holiday. ` : '';
  if (all.length <= 6) return ask(`${lead}Which one do you mean?`, all);
  const days = [...new Set(all.map(({ day }) => day))];
  return { kind: 'ANSWER', answer: { asks: true, speech: `${lead}Which day is it on?`, quickPicks: days.map((day) => ({ label: `Day ${day.day_number}`, text: `${verb} an attraction on day ${day.day_number}` })) } };
}

/** "Move the night safari to day 4", "swap day 2 and day 3", "do the zoo a day later". Null when nothing changes day. */
function parseMove(text, pkg) {
  if (!/\b(?:move|shift|reschedule|push|bring|put|swap|switch|change|do|have|start)\b/i.test(text) || /^(?:what|which|when|where|how|show)\b/i.test(text) || /\b(?:something else|another|different|instead of|for an?)\b/i.test(text)) return null;
  const days = daysNamed(text, pkg);
  const step = /\b(?:(?:a|one|the) day (?:later|after)|(?:to )?the next day)\b/i.test(text) ? 1 : /\b(?:(?:a|one|the) day (?:earlier|before)|(?:to )?the previous day)\b/i.test(text) ? -1 : 0;
  const strong = /\b(?:move|shift|reschedule|push|bring)\b/i.test(text);
  const visits = visitsNamed(text, pkg, { kinds: strong || /\binstead\b/i.test(text) });
  const from = days.length > 1 ? days[0] : null;
  const picked = narrow(visits, from);
  let to = days.at(-1);
  if (step && picked.length === 1) to = picked[0].day.day_number + step;
  else if (!to || (!from && !/\b(?:to|on|onto|for|until|till)\s+(?:the\s+)?\S+/i.test(text))) {
    const time = /\b(?:\d{1,2}(?::\d\d)?\s?(?:am|pm)|\d{1,2}:\d\d|earlier|later|morning|afternoon|evening|noon)\b/i.test(text);
    if (!time && picked.length === 1 && /\b(?:move|reschedule|push|bring)\b/i.test(text)) {
      const [{ day, ev }] = picked;
      const others = pkg.days.filter((d) => d !== day && d.city === (ev.city ?? day.city) && d.day_type !== 'DEPARTURE');
      return { kind: 'ANSWER', answer: { asks: true, speech: `Which day should ${ev.name} move to?`, focus: ev.item_id, visit: ev.name,
        quickPicks: others.map((d) => ({ label: `Day ${d.day_number}`, text: `Move ${ev.name} to day ${d.day_number}` })) } };
    }
    return strong && time && picked.length ? { kind: 'ANSWER', answer: { speech: 'I set the times so that every visit fits with the travel between them, so I can’t pin one to a set hour. I can move it to another day.', focus: picked[0].ev.item_id } } : null;
  }
  const moving = picked.length ? picked.filter(({ day }) => day.day_number !== to) : from ? visitsOn(pkg.days?.find((d) => d.day_number === from)).map((ev) => ({ day: pkg.days.find((d) => d.day_number === from), ev })) : [];
  const target = pkg.days?.find((d) => d.day_number === to);
  if (!moving.length) {
    if (!strong || !picked.length) return null;
    return { kind: 'ANSWER', answer: { speech: `${picked[0].ev.name} is already on Day ${to}.`, focus: picked[0].ev.item_id } };
  }
  if (!target) return { kind: 'ANSWER', answer: { speech: `This holiday has ${pkg.days?.length ?? 0} days, so there is no Day ${to}.` } };
  if (moving.length > 1) {
    return { kind: 'ANSWER', answer: { asks: true, speech: `I move one visit at a time. Which one should go to Day ${to}?`, focus: moving[0].day.date,
      quickPicks: moving.map(({ ev }) => ({ label: ev.name, text: `Move ${ev.name} to day ${to}` })) } };
  }
  const [{ day, ev }] = moving;
  if (target.city !== (ev.city ?? day.city)) {
    return { kind: 'ANSWER', answer: { speech: `${ev.name} is in ${ev.city ?? day.city}, and you are in ${target.city} on Day ${to}, so it can’t move there.`, focus: ev.item_id } };
  }
  return { kind: 'MOVE_ATTRACTION', named: { day, ev }, toDay: target };
}

function parseOptionChoice(text, options, previous) {
  const lower = text.toLowerCase();
  const order = ['first|1st', 'second|2nd', 'third|3rd', 'fourth|4th', 'fifth|5th', 'sixth|6th'];
  const digits = lower.match(/\b(?:option|number|no\.?|card|holiday|trip)\s*(\d{1,2})\b/);
  const ordinal = order.findIndex((words) => new RegExp(`\\b(?:${words})\\b`).test(lower));
  const index = digits ? Number(digits[1]) - 1 : ordinal >= 0 ? ordinal : /\blast (?:one|option)\b/.test(lower) ? options.length - 1 : null;
  if (index != null && !options[index]) return { kind: 'ANSWER', answer: { speech: `There are ${options.length} holidays here, so there is no option ${index + 1}.` } };
  if (index != null && !/^(?:what|how|tell|why|is|does)\b/.test(lower)) return { kind: 'CHOOSE_OPTION', option: options[index] };
  if (previous?.option && (YES_RE.test(text) || /\b(?:open|pick|choose|take|go with|show)\b.*\b(?:it|that|this|one)\b/.test(lower))) return { kind: 'CHOOSE_OPTION', option: previous.option };

  const answer = answerAboutOptions(text, options);
  if (answer) return { kind: 'ANSWER', answer };
  let chosen = null;
  if (/\b(?:cheap(?:est|er)?|lowest|budget)\b/.test(lower)) {
    chosen = [...options].sort((a, b) => (a.total_inr ?? Infinity) - (b.total_inr ?? Infinity))[0];
  } else if (/\b(?:fast(?:est)?|quick(?:est)?|shortest)\b/.test(lower)) {
    // Personalized cards are ordered by pace, so use their measured travel times and stars.
    chosen = options.filter((o) => Number.isFinite(o.metrics?.travel_minutes))
      .sort((a, b) => a.metrics.travel_minutes - b.metrics.travel_minutes)[0]
      ?? options.find((o) => /fast/i.test(`${o.label ?? ''} ${o.title ?? ''} ${o.badge ?? ''} ${(o.badges ?? []).join(' ')}`));
  } else if (/\b(?:best[- ]?rated|best|highest[- ]?rated|top|luxury|nicest)\b/.test(lower)) {
    chosen = options.filter((o) => !o.over_budget && Number.isFinite(o.metrics?.weighted_hotel_stars))
      .sort((a, b) => b.metrics.weighted_hotel_stars - a.metrics.weighted_hotel_stars)[0]
      ?? options.find((o) => /rated|best/i.test(`${o.label ?? ''} ${o.title ?? ''} ${o.badge ?? ''} ${(o.badges ?? []).join(' ')}`));
  }
  return chosen ? { kind: 'CHOOSE_OPTION', option: chosen } : { kind: 'UNKNOWN' };
}

/**
 * Pure parser: map a natural spoken/typed post-search instruction into a structured command.
 * `hasProposal`: a change is waiting for a yes or no. `previous`: the last hotel, flight or attraction command.
 */
export function parseItineraryCommand(rawText, { pkg = null, options = null, delayOpen = false, hasProposal = false, previous = null, places = [] } = {}) {
  const text = String(rawText || '').trim();
  if (!text) return { kind: 'UNKNOWN' };
  const lower = text.toLowerCase();
  if (hasProposal && YES_RE.test(text)) return { kind: 'CONFIRM' };
  if (hasProposal && NO_RE.test(text)) return { kind: 'DISMISS' };

  // 1. The list of holidays. A question gets an answer; only a clear choice opens one.
  if (Array.isArray(options) && options.length > 0 && !pkg) return parseOptionChoice(text, options, previous);
  if (!pkg) return { kind: 'UNKNOWN' };

  // 1b. Explicit undo request
  if (/^\s*(?:undo|revert|go back|change it back|put it back|undo that|undo last change)\b/i.test(lower)) {
    return { kind: 'UNDO_LAST' };
  }

  // 2. Apply an open delay repair ("apply the repair", "fix the delay", "save the delay repair")
  if (delayOpen && /\b(?:apply|save|confirm|fix|go ahead|yes|do it)\b/i.test(lower)) {
    return { kind: 'APPLY_DELAY_RESCUE' };
  }

  // 3. Simulate flight arrival delay ("what if our flight is delayed by 3 hours?", "test delay")
  if (/\b(?:delay(?:ed)?|late\s+arrival|late\s+flight|flight\b.{0,30}\blate|miss(?:ed)?\s+(?:my|our|the)\s+flight|rescue)\b/i.test(lower)) {
    return { kind: 'DELAY_RESCUE', minutes: extractDelayMinutes(text) };
  }

  // 4. Save / bookmark trip ("save this trip", "bookmark this as Japan Family"). "Save money" is about the price.
  if (/\b(?:save|bookmark|keep)\b/i.test(lower) && /\b(?:trip|holiday|itinerary|package|this|it)\b/i.test(lower) && !/\bsave (?:some |more |me |us )*(?:money|on)\b/i.test(lower)) {
    const asMatch = text.match(/\b(?:as|called|named)\s+["“]?([^"”.;!?]{2,55})["”]?/i);
    return { kind: 'SAVE_TRIP', customName: asMatch ? asMatch[1].trim() : null };
  }

  // 5. Explore / change cities atlas ("change cities", "edit route", "open atlas")
  if (/\b(?:atlas|route\s+map|change\s+(?:the\s+)?cit(?:y|ies)|edit\s+(?:the\s+)?route|different\s+cit(?:y|ies))\b/i.test(lower)) {
    return { kind: 'OPEN_ATLAS' };
  }

  // "Take it off" and "move it to day 4" mean the visit just talked about.
  if (previous?.visit && /\b(?:it|that one|this one)\b/i.test(text) && !visitsNamed(text, pkg, { kinds: false }).length
    && /\b(?:move|shift|remove|drop|skip|take|swap|replace|change|when|what time|how much|where)\b/i.test(text) && !/\b(?:cost|budget)\b/i.test(text)) {
    return parseItineraryCommand(text.replace(/\b(?:it|that one|this one)\b/i, previous.visit), { pkg, delayOpen, places });
  }
  // "And on day 4?" carries the last attraction request to another day.
  if (/ATTRACTION/.test(previous?.kind) && previous.pref && /^(?:(?:and|or|try|what about|how about) )*(?:on |for )?(?:the )?(?:day \w+|\w+ day)\W*$/i.test(text)) {
    const [dayNumber] = daysNamed(text, pkg);
    if (dayNumber) return continueTopic(text, previous, { pref: extractPreference(text), dayNumber, pkg });
  }

  const mentionsStay = /\b(?:hotels?|stay|room|resort|flights?|airline|transfers?|taxi|cab|train)\b/i.test(lower);
  const move = mentionsStay ? null : parseMove(text, pkg);
  if (move) return move;

  // 6. Questions are answered from the open holiday. Nothing changes.
  const answer = answerAboutTrip(text, pkg, places);
  if (answer) return { kind: 'ANSWER', answer };

  // Clara prepares changes. The traveler alone confirms the booking.
  if (/\b(?:book|confirm|check ?out|pay(?: for)?)\b.{0,20}\b(?:it|this|everything|all|holiday|trip|package|now)\b/i.test(lower)
    || /\b(?:how )?(?:do|can|should) (?:i|we) (?:book|pay|confirm)\b/i.test(lower)) {
    return { kind: 'CONFIRM_HELP' };
  }

  const [dayNumber = null] = daysNamed(text, pkg);
  const wantsSwap = /\b(?:swap|shift|switch|replace|change|different|something\s+else|another|instead|other\s+one|trade)\b/i.test(lower);
  const wantsBrowse = /\b(?:find|show|look\s+for|search|compare|see|browse|list|explore|more)\b/i.test(lower);
  const browseOnly = wantsBrowse && !wantsSwap;
  const wantsAdd = /\b(?:add|include|schedule|book|squeeze\s+in|fit\s+in|put|recommend|suggest)\b/i.test(lower);
  const wantsRemove = /\b(?:remove|drop|delete|skip|cancel|take\s+(?:off|out)|cut|get rid of)\b/i.test(lower) || /\btake\b.+\b(?:off|out)\b/i.test(lower);

  // 7. Attractions. "Swap the zoo for a museum" names the old visit before "for" and the new kind after it.
  const [, before, after] = text.match(/^(.*?)\b(?:to|for|with|into)\b(.*)$/i) ?? [null, text, ''];
  const named = narrow(visitsNamed(before, pkg), dayNumber).length ? narrow(visitsNamed(before, pkg), dayNumber)
    : narrow(visitsNamed(text, pkg, { kinds: false }), dayNumber);
  const pref = extractPreference(named.reduce((rest, { ev }) => rest.replace(new RegExp(ev.name.replace(/[^\w\s]/g, '.'), 'i'), ' '), text));
  const newKind = extractPreference(after).categories;
  if (newKind.length) pref.categories = newKind;
  const mentionsAttraction = Boolean(named.length
    || /\b(?:attractions?|sightseeing|visits?|activit(?:y|ies)|museums?|temples?|shrines?|landmarks?|parks?|experiences?|tours?|excursions?|stops?)\b/i.test(lower));

  if (wantsRemove && mentionsStay) {
    return { kind: 'ANSWER', answer: { speech: 'Your flights, hotel and transfers hold the holiday together, so I can’t take them out. I can find you a different one.',
      quickPicks: [{ label: 'Find another hotel', text: 'Find a different hotel' }, { label: 'Find another flight', text: 'Find a different flight' }] } };
  }
  if (wantsRemove && /\b(?:trip|holiday|booking|everything)\b/i.test(lower)) {
    return { kind: 'ANSWER', answer: { speech: pkg.status === 'PLANNED' ? 'Nothing is booked yet, so there is nothing to cancel. You can close this page and lose nothing.' : 'This holiday is booked, so I can’t cancel it here.' } };
  }
  if (wantsRemove) {
    return withVisit(before.trim() ? before : text, pkg, dayNumber, named, 'Remove', (visit) => ({ kind: 'REMOVE_ATTRACTION', dayNumber, named: visit }));
  }
  if (mentionsAttraction && wantsSwap) {
    if (dayNumber && !named.length && !visitsOn(pkg.days?.find((d) => d.day_number === dayNumber)).length) return { kind: 'ADD_ATTRACTION', dayNumber, pref, words: [] };
    return withVisit(before, pkg, dayNumber, named, 'Swap', (visit) => ({ kind: 'SWAP_ATTRACTION', dayNumber, named: visit, pref }));
  }
  const words = wantsAdd ? nameWords(text) : [];
  if (wantsAdd && (mentionsAttraction || pref.categories.length || (!mentionsStay && (words.length || /\b(?:something|anything|one)\b/i.test(lower))))) {
    const already = visitsNamed(text, pkg, { kinds: false }).find(({ ev }) => words.every((word) => ev.name.toLowerCase().includes(word)));
    if (already) {
      const on = already.day.day_number;
      return { kind: 'ANSWER', answer: { speech: `${already.ev.name} is already on Day ${on}, ${formatDay(already.day.date)}.`, focus: already.ev.item_id,
        quickPicks: dayNumber && dayNumber !== on ? [{ label: `Move it to Day ${dayNumber}`, text: `Move ${already.ev.name} to day ${dayNumber}` }] : [] } };
    }
    return { kind: 'ADD_ATTRACTION', dayNumber, pref, words };
  }
  // "Show attractions for day 3" and "what else can we do?" open that day's list to choose from.
  if (!mentionsStay && ((mentionsAttraction && browseOnly) || (browseOnly && (pref.categories.length || dayNumber))
    || /\b(?:what|anything|something|things|ideas|where)\b.*\b(?:do|see|visit|go|else)\b/i.test(lower))) {
    return { kind: 'BROWSE_ATTRACTIONS', dayNumber, pref };
  }

  // 8. Hotel swap / search ("find me a cheaper hotel in Dubai with a pool", "upgrade the hotel")
  const mentionsHotel = /\b(?:hotels?|stays?|rooms?|accommodation|resorts?|property)\b/i.test(lower) || (pkg.city_plan ?? []).some((stay) => stay.hotel_name && lower.includes(stay.hotel_name.toLowerCase()));
  if (mentionsHotel && (/\bhotels\b/i.test(lower) || wantsSwap || wantsBrowse || pref.cheaper || pref.upgrade || pref.requestedAmenities.length > 0)) {
    return { kind: 'SWAP_HOTEL', cityStay: findCityMention(text, pkg), dayNumber, pref, browseOnly };
  }

  // 9. Flight swap ("cheaper flight", "faster flight", "non-stop flight", "change return flight")
  const mentionsFlight = /\b(?:flights?|airlines?|plane|fly(?:ing)?)\b/i.test(lower);
  if (mentionsFlight && (wantsSwap || wantsBrowse || pref.cheaper || pref.faster || pref.nonStop || pref.upgrade)) {
    const leg = /\b(?:return|home|outbound\s+home|back|departure\s+home)\b/i.test(lower) ? 'return_flight' : 'arrival_flight';
    return { kind: 'SWAP_FLIGHT', leg, pref, browseOnly };
  }

  // 10. Transfer swap
  if (/\b(?:transfers?|taxi|shuttle|train|cab|ride)\b/i.test(lower) && (wantsSwap || wantsBrowse || pref.cheaper || pref.faster)) {
    return { kind: 'SWAP_TRANSFER', pref };
  }

  // 11. A short follow-up to the last suggestion
  return continueTopic(text, previous, { pref, dayNumber, pkg })
    ?? (pref.cheaper ? { kind: 'ANSWER', answer: savingTips(pkg) } : { kind: 'UNKNOWN' });
}

// Words that ask for an action or a kind of thing, not for one named place.
const NAME_STOP = new Set(('add include schedule book squeeze please this that with from into onto some something another more have want would '
  + 'like could trip holiday itinerary tour tours attraction attractions activity activities sightseeing visit experience excursion '
  + 'remove drop delete skip cancel take swap shift switch replace change instead else recommend suggest find show look '
  + 'monday tuesday wednesday thursday friday saturday sunday january february march april june july august september october november december '
  + 'last departure arrival final visits stop stops them everything thing things need your ours what which '
  + 'cheap cheaper cheapest free best better short shorter quick morning afternoon evening first second third fourth fifth sixth seventh').split(' '));
const nameWords = (text) => (String(text).toLowerCase().match(/[a-z]{4,}/g) ?? []).filter((word) => !NAME_STOP.has(word));

/** A tour sold only by suppliers can be added through its cheapest ticket that fits the day. */
function withTicket(option) {
  const ticket = !option.valid && option.details?.supplier_offers?.find((offer) => !offer.unavailable_reason);
  return ticket ? { ...option, valid: true, item_price_inr: ticket.price_inr, supplier: ticket.supplier,
    command: { ...option.command, offer_id: ticket.offer_id } } : option;
}

function scoreAttractionOption(opt, pref, words = []) {
  const label = `${opt.name} ${opt.details?.category ?? ''}`.toLowerCase();
  let score = 100 * words.filter((word) => label.includes(word)).length;
  const cat = String(opt.details?.category || '').toLowerCase();
  const name = String(opt.name || '').toLowerCase();
  const price = Number(opt.item_price_inr ?? 0);
  const mins = Number(opt.details?.visit_minutes ?? 120);

  if (pref.categories.some((c) => cat.includes(c) || name.includes(c))) score += 50;
  if (pref.freeOnly && price === 0) score += 45;
  if (pref.cheaper) score += Math.max(0, 30 - price / 400);
  if (pref.faster) score += Math.max(0, 20 - mins / 15);
  if (pref.childFriendly && opt.details?.child_friendly) score += 25;
  if (opt.over_budget_inr > 0) score -= 40;
  score += Math.max(0, 10 - price / 2000);
  return score;
}

/** Options that really cost less than what is planned now, cheapest first. */
const cheaperThanNow = (options) => options.filter((o) => !(o.package_price_difference_inr >= 0))
  .sort((a, b) => (a.proposed_total_inr ?? Infinity) - (b.proposed_total_inr ?? Infinity));

/** "₹4,000 less", "₹4,000 more" or "the same price", for a sentence. */
const priceInWords = (diff) => (diff === 0 ? 'the same price' : `${formatINR(Math.abs(diff))} ${diff < 0 ? 'less' : 'more'}`);

function pickHotelOption(options, pref, currentStars = null) {
  const valid = options.filter((o) => o.valid && !o.current && o.command);
  if (!valid.length) return null;
  if (pref.cheaper) {
    const cheaper = cheaperThanNow(valid);
    // "Cheaper" keeps the comfort within a star. Only "cheapest" goes straight to the lowest price.
    const similar = pref.cheapest || !currentStars ? [] : cheaper.filter((o) => o.details?.stars >= currentStars - 1);
    return similar[0] ?? cheaper[0] ?? null;
  }
  if (pref.upgrade) {
    const withinBudget = valid.filter((o) => !o.over_budget_inr);
    const pool = withinBudget.length ? withinBudget : valid;
    return [...pool].sort((a, b) => {
      const scoreB = (Number(b.details?.stars ?? 0) * 10) + Number(b.details?.rating ?? 0);
      const scoreA = (Number(a.details?.stars ?? 0) * 10) + Number(a.details?.rating ?? 0);
      return scoreB - scoreA;
    })[0];
  }
  const withinBudget = valid.filter((o) => !o.over_budget_inr);
  return (withinBudget[0] ?? valid[0]);
}

function pickFlightOption(options, pref) {
  const valid = options.filter((o) => o.valid && !o.current && o.command);
  if (!valid.length) return null;
  if (pref.nonStop) {
    const direct = valid.filter((o) => o.details?.stops === 0);
    if (direct.length) {
      return [...direct].sort((a, b) => (a.proposed_total_inr ?? Infinity) - (b.proposed_total_inr ?? Infinity))[0];
    }
  }
  if (pref.faster) {
    return [...valid].sort((a, b) => (a.details?.duration_minutes ?? Infinity) - (b.details?.duration_minutes ?? Infinity))[0];
  }
  if (pref.cheaper) return cheaperThanNow(valid)[0] ?? null;
  const withinBudget = valid.filter((o) => !o.over_budget_inr);
  return withinBudget[0] ?? valid[0];
}

function resolveTargetAttraction(cmd, pkg) {
  if (cmd.named) return cmd.named;
  const days = pkg.days ?? [];
  if (cmd.dayNumber) {
    const day = days.find((d) => d.day_number === cmd.dayNumber);
    const ev = visitsOn(day)[0];
    return ev ? { day, ev } : null; // an empty day gets an addition, never a swap somewhere else
  }
  for (const day of days) {
    const ev = (day.events ?? []).find((e) => e.kind === 'ATTRACTION');
    if (ev) return { day, ev };
  }
  return null;
}

function resolveTargetDayForAdd(cmd, pkg) {
  const days = (pkg.days ?? []).filter((d) => d.day_type !== 'DEPARTURE');
  if (!days.length) return null;
  if (cmd.dayNumber) {
    const hit = days.find((d) => d.day_number === cmd.dayNumber);
    if (hit) return hit;
  }
  return freestDay(pkg);
}

/** Put a visit on a day: with its own ticket, and at its old time if that is still free. */
const addBack = (ev, date) => {
  const offer = ev.display_details?.supplier_offer?.offer_id;
  return { kind: 'ADD_ATTRACTION', attraction_id: ev.catalog_id, date, ...(offer && { offer_id: offer }),
    ...(ev.start?.length > 10 && { preferred_start: ev.start.slice(11, 16) }) };
};

async function applyVerifiedCommand(packageId, command) {
  const preview = await previewPackageChange(packageId, command);
  if (!preview?.valid || !preview.preview_token) {
    const reason = preview?.violations?.[0]?.message || preview?.errors?.[0]?.message || 'That change cannot fit the schedule.';
    return { ok: false, reason, preview };
  }
  const applied = await applyPackageChange(packageId, {
    ...command,
    preview_token: preview.preview_token,
  });
  return { ok: true, response: applied, preview };
}

function makeStepTracker(onStep) {
  const steps = [];
  const pushStep = (label, status = 'active') => {
    for (const s of steps) {
      if (s.status === 'active') s.status = 'done';
    }
    steps.push({ label, status });
    onStep?.([...steps]);
  };
  const finishSteps = (finalLabel) => {
    for (const s of steps) {
      if (s.status === 'active') s.status = 'done';
    }
    if (finalLabel) steps.push({ label: finalLabel, status: 'done' });
    onStep?.([...steps]);
  };
  return { pushStep, finishSteps };
}

/**
 * Execute a parsed itinerary command.
 * Safe non-destructive actions (choose option, open atlas, save trip, open delay simulation, browse transfers)
 * run immediately with 0 artificial delay.
 * All itinerary mutations (hotel, flight, attraction swap/add/remove) preview first and return a `pendingProposal`
 * requiring explicit traveler approval before applying.
 */
export async function executeItineraryCommand(cmd, { pkg, onStep, onOpenAtlas }) {
  const { pushStep, finishSteps } = makeStepTracker(onStep);

  try {
    if (cmd.kind === 'CHOOSE_OPTION' && cmd.option) {
      const badgeLabel = cmd.option.badges?.[0];
      const routeLabel = Array.isArray(cmd.option.cities) && cmd.option.cities.length ? cmd.option.cities.join(' → ') : '';
      const title = cmd.option.label || cmd.option.title || (badgeLabel && routeLabel ? `${badgeLabel} (${routeLabel})` : badgeLabel || routeLabel || 'your selected holiday');
      pushStep(`Selecting ${title}`);
      await choosePackageOption(cmd.option.option_id, { acceptOverBudget: Boolean(cmd.option.over_budget) });
      finishSteps(`Opened ${title}`);
      return {
        ok: true,
        speech: `Lovely, I've opened ${title} for you. Tell me if you'd like to shift an attraction, hotel, or flight.`,
      };
    }

    if (!pkg && cmd.kind === 'ANSWER') return { ok: true, ...cmd.answer };
    if (!pkg) {
      return {
        ok: false,
        speech: "Once your itinerary is open, ask me to shift an attraction, compare hotels, test a flight delay, or save the trip.",
      };
    }

    const packageId = pkg.id ?? pkg.package_id;

    if (cmd.kind === 'OPEN_ATLAS') {
      pushStep('Opening route & city atlas');
      onOpenAtlas?.();
      finishSteps('Route atlas ready');
      return { ok: true, speech: "Opening your route atlas now so you can explore and adjust your cities." };
    }

    if (cmd.kind === 'SAVE_TRIP') {
      const tripName = cmd.customName || defaultTripName(pkg);
      pushStep(`Saving "${tripName}"`);
      await saveTrip(packageId, tripName);
      refreshSavedTrips();
      finishSteps(`Saved as "${tripName}"`);
      return { ok: true, speech: `Done, I've saved this itinerary as ${tripName}.` };
    }

    if (cmd.kind === 'DELAY_RESCUE') {
      const hrs = cmd.minutes / 60;
      pushStep(`Opening Delay Rescue (+${hrs}h)`);
      openDelayRescue();
      selectDelay(cmd.minutes);
      finishSteps(`Showing +${hrs}h arrival delay impact`);
      return {
        ok: true,
        speech: `Here is what a ${hrs}-hour delay would change, with a plan that still works.`,
        quickPicks: [
          { label: 'Apply delay repair', text: 'Apply the delay repair' },
        ],
      };
    }

    if (cmd.kind === 'APPLY_DELAY_RESCUE') {
      pushStep('Applying verified delay repair');
      await applyDelayRescue();
      finishSteps('Delay repair saved');
      return { ok: true, speech: "Done, I've applied the verified delay repair and updated your itinerary." };
    }

    if (cmd.kind === 'ANSWER') {
      const { focus, ...answer } = cmd.answer;
      if (focus) showInItinerary(focus, 'Here is');
      else clearClaraHighlight();
      return { ok: true, ...answer };
    }

    if (pkg.status !== 'PLANNED') {
      return {
        ok: false,
        speech: "This holiday is already confirmed and locked, so I can't alter its itinerary.",
      };
    }

    if (cmd.kind === 'CONFIRM_HELP') {
      return {
        ok: true,
        speech: `I leave booking to you. Press Confirm Holiday beside your total of ${formatINR(pkg.total_inr)} and everything in the itinerary is booked together.`,
      };
    }

    if (cmd.kind === 'BROWSE_ATTRACTIONS') {
      let day = resolveTargetDayForAdd(cmd, pkg);
      if (!day) return { ok: false, speech: "I couldn't find an open day in this itinerary." };
      const wanted = CATEGORY_HINTS.filter(([category]) => cmd.pref?.categories.includes(category)).map(([, words]) => words.source);
      const first = wanted.length ? new RegExp(wanted.join('|'), 'i') : null;
      let match = null;
      if (first) {
        pushStep('Looking for the best day');
        const planned = new Set((pkg.days ?? []).flatMap(visitsOn).map((ev) => ev.catalog_id));
        // The day asked for, or up to four of the most open days until one has what was asked for.
        for (const candidate of cmd.dayNumber ? [day] : daysByRoom(pkg).slice(0, 4)) {
          const { alternatives = [] } = await getPackageOptions(packageId, { kind: 'attraction', date: candidate.date });
          match = alternatives.map(withTicket).find((o) => o.valid && !o.current && !planned.has(o.catalog_id) && first.test(`${o.name} ${o.details?.category ?? ''}`));
          if (match) { day = candidate; break; }
        }
      }
      openChange({ kind: 'attraction', date: day.date, label: `Add attraction on ${formatDay(day.date)}`, ...(match && { first }) });
      return {
        ok: true,
        speech: match ? `Day ${day.day_number} in ${day.city} has room for these. The best matches come first.`
          : `${first ? 'Nothing like that fits. ' : ''}Here is everything for Day ${day.day_number} in ${day.city}${cmd.dayNumber ? '' : ', your most open day'}. Tours that don’t fit say why.`,
        link: compareTours(day),
      };
    }

    if (cmd.kind === 'MOVE_ATTRACTION') {
      const { named: { day, ev }, toDay } = cmd;
      setClaraHighlight({ itemId: ev.item_id, date: day.date, kind: 'inspecting', label: `Moving to Day ${toDay.day_number}?` });
      return {
        ok: true,
        speech: `I can move ${ev.name} from Day ${day.day_number} to Day ${toDay.day_number}. If it doesn’t fit there, I’ll keep it where it is.`,
        pendingProposal: {
          kind: 'MOVE_ATTRACTION',
          title: 'Move to another day',
          beforeLabel: `${ev.name}, Day ${day.day_number}`,
          afterLabel: `Day ${toDay.day_number}, ${formatDay(toDay.date)}`,
          executeSpec: { kind: 'SWAP_ATTRACTION', packageId, day, oldEv: ev, toDay, chosen: { catalog_id: ev.catalog_id, name: ev.name, command: addBack(ev, toDay.date) } },
        },
      };
    }

    if (cmd.kind === 'SWAP_ATTRACTION') {
      const target = resolveTargetAttraction(cmd, pkg);
      if (!target) {
        return executeItineraryCommand({ kind: 'ADD_ATTRACTION', dayNumber: cmd.dayNumber, pref: cmd.pref }, { pkg, onStep, onOpenAtlas });
      }
      const { day, ev: oldEv } = target;
      pushStep(`Checking ${day.city} alternatives for Day ${day.day_number}`);
      setClaraHighlight({ itemId: oldEv.item_id, date: day.date, kind: 'inspecting', label: 'Comparing alternatives' });

      const optsResp = await getPackageOptions(packageId, { kind: 'attraction', date: day.date });
      const allAlts = (optsResp?.alternatives ?? optsResp?.options ?? [])
        .filter((o) => !o.current && !o.details?.supplier_only && o.catalog_id !== oldEv.catalog_id && !cmd.exclude?.includes(o.catalog_id));
      const validAlts = allAlts.filter((o) => o.valid);
      const pool = validAlts.length ? validAlts : allAlts;
      const candidates = [...pool].sort((a, b) => scoreAttractionOption(b, cmd.pref) - scoreAttractionOption(a, cmd.pref));

      const browseTarget = { kind: 'attraction', date: day.date, label: `Attractions on ${formatDay(day.date)}` };
      if (!candidates.length) {
        clearClaraHighlight();
        openChange(browseTarget);
        return {
          ok: false,
          speech: `There isn't another attraction available for Day ${day.day_number} in ${day.city}. I've opened the options drawer so you can inspect them.`,
        };
      }

      const chosen = candidates[0];
      const estDiff = (Number.isFinite(chosen.item_price_inr) && Number.isFinite(oldEv.price_inr))
        ? chosen.item_price_inr - oldEv.price_inr
        : null;
      const estTotal = estDiff != null && Number.isFinite(pkg.total_inr) ? pkg.total_inr + estDiff : null;
      finishSteps(`Prepared suggestion: ${chosen.name}`);

      return {
        ok: true,
        speech: `${chosen.name} could replace ${oldEv.name} on Day ${day.day_number}${estDiff != null ? `, for ${priceInWords(estDiff)}` : ''}. Shall I swap them?`,
        pendingProposal: {
          kind: 'SWAP_ATTRACTION',
          suggestedId: chosen.catalog_id,
          title: `Swap a visit on Day ${day.day_number}`,
          beforeLabel: oldEv.name,
          afterLabel: chosen.name,
          priceDiff: estDiff,
          newTotal: estTotal,
          browseTarget,
          executeSpec: { kind: 'SWAP_ATTRACTION', packageId, day, oldEv, chosen },
        },
      };
    }

    if (cmd.kind === 'ADD_ATTRACTION') {
      const day = resolveTargetDayForAdd(cmd, pkg);
      if (!day) {
        return { ok: false, speech: "I couldn't find an open day in this itinerary to add an attraction." };
      }
      pushStep(`Checking ${day.city} attractions for Day ${day.day_number}`);
      setClaraHighlight({ date: day.date, kind: 'inspecting', label: `Comparing attractions on Day ${day.day_number}` });

      const optsResp = await getPackageOptions(packageId, { kind: 'attraction', date: day.date });
      const candidates = (optsResp?.alternatives ?? optsResp?.options ?? [])
        .map(withTicket)
        .filter((o) => o.valid && !o.current && !cmd.exclude?.includes(o.catalog_id))
        .sort((a, b) => scoreAttractionOption(b, cmd.pref, cmd.words) - scoreAttractionOption(a, cmd.pref, cmd.words));
      const browseTarget = { kind: 'attraction', date: day.date, label: `Add attraction on ${formatDay(day.date)}` };
      if (!candidates.length) {
        clearClaraHighlight();
        return { ok: false, speech: `Day ${day.day_number} is already full, so there's no extra attraction slot left on that day.` };
      }

      const chosen = candidates[0];
      const addCmd = chosen.command
        ? { ...chosen.command, base_version: pkg.version }
        : { kind: 'ADD_ATTRACTION', attraction_id: chosen.catalog_id, date: day.date, base_version: pkg.version };
      const preview = await previewPackageChange(packageId, addCmd);
      if (!preview?.valid || !preview.preview_token) {
        clearClaraHighlight();
        const reason = preview?.violations?.[0]?.message || 'That attraction cannot fit the schedule.';
        return { ok: false, speech: `I couldn't preview adding ${chosen.name}: ${reason}` };
      }
      finishSteps(`Prepared suggestion: Add ${chosen.name}`);

      return {
        ok: true,
        speech: `${cmd.words?.length && !cmd.words.some((word) => `${chosen.name} ${chosen.details?.category ?? ''}`.toLowerCase().includes(word)) ? 'I found nothing by that name on this day. The closest fit: ' : ''}I can add ${chosen.name}${chosen.supplier ? ` with ${chosen.supplier}` : ''} on Day ${day.day_number}, for ${priceInWords(preview.price_difference_inr)}. Shall I?`,
        pendingProposal: {
          kind: 'ADD_ATTRACTION',
          suggestedId: chosen.catalog_id,
          title: `Add a visit to Day ${day.day_number}`,
          beforeLabel: `Day ${day.day_number} (${day.city})`,
          afterLabel: `+ ${chosen.name}`,
          priceDiff: preview.price_difference_inr,
          newTotal: preview.new_total_inr,
          browseTarget,
          executeSpec: {
            kind: 'COMMAND',
            packageId,
            command: addCmd,
            baseVersion: pkg.version,
            previewToken: preview.preview_token,
            chosenName: chosen.name,
            chosenCatalogId: chosen.catalog_id,
            day,
            actionVerb: 'added',
          },
        },
      };
    }

    if (cmd.kind === 'REMOVE_ATTRACTION') {
      const target = resolveTargetAttraction(cmd, pkg);
      if (!target) {
        return { ok: false, speech: "There are no scheduled attractions left to remove." };
      }
      const { day, ev } = target;
      pushStep(`Previewing removal of ${ev.name}`);
      setClaraHighlight({ itemId: ev.item_id, date: day.date, kind: 'inspecting', label: 'Previewing removal' });

      const removeCmd = { kind: 'REMOVE_ATTRACTION', item_id: ev.item_id, base_version: pkg.version };
      const preview = await previewPackageChange(packageId, removeCmd);
      if (!preview?.valid || !preview.preview_token) {
        clearClaraHighlight();
        const reason = preview?.violations?.[0]?.message || 'That attraction cannot be removed.';
        return { ok: false, speech: `I couldn't preview removing ${ev.name}: ${reason}` };
      }
      finishSteps(`Prepared preview: Remove ${ev.name}`);

      return {
        ok: true,
        speech: `I can take ${ev.name} off Day ${day.day_number}${preview.price_difference_inr < 0 ? ` and save you ${formatINR(-preview.price_difference_inr)}` : ''}. Shall I?`,
        pendingProposal: {
          kind: 'REMOVE_ATTRACTION',
          title: `Remove a visit from Day ${day.day_number}`,
          beforeLabel: ev.name,
          afterLabel: 'Free time',
          priceDiff: preview.price_difference_inr,
          newTotal: preview.new_total_inr,
          browseTarget: { kind: 'attraction', date: day.date, label: `Attractions on ${formatDay(day.date)}` },
          executeSpec: {
            kind: 'COMMAND',
            packageId,
            command: removeCmd,
            baseVersion: pkg.version,
            previewToken: preview.preview_token,
            chosenName: ev.name,
            day,
            oldEv: ev,
            actionVerb: 'removed',
          },
        },
      };
    }

    if (cmd.kind === 'SWAP_HOTEL') {
      let checkIn = null;
      for (const day of pkg.days ?? []) {
        const hit = (day.events ?? []).find((e) => e.kind === 'CHECK_IN' && (!cmd.cityStay || e.item_id === cmd.cityStay.stay_id));
        if (hit && (!cmd.dayNumber || day.day_number === cmd.dayNumber)) {
          checkIn = { day, ev: hit };
          break;
        }
      }
      if (!checkIn) {
        for (const day of pkg.days ?? []) {
          const hit = (day.events ?? []).find((e) => e.kind === 'CHECK_IN');
          if (hit) { checkIn = { day, ev: hit }; break; }
        }
      }
      if (!checkIn) return { ok: false, speech: "I couldn't locate a hotel stay to compare in this itinerary." };

      const { day, ev } = checkIn;
      const browseTarget = { kind: 'hotel', stay_id: ev.item_id, label: `Change hotel: ${ev.name}` };
      pushStep(`Comparing hotels for ${ev.name}`);
      setClaraHighlight({ itemId: ev.item_id, date: day.date, kind: 'inspecting', label: 'Comparing hotels' });

      const optsResp = await getPackageOptions(packageId, { kind: 'hotel', stay_id: ev.item_id });
      const allOptions = optsResp?.alternatives ?? optsResp?.options ?? [];
      const currentOpt = allOptions.find((o) => o.current);

      // Honestly check whether this catalog tracks requested hotel amenities (zero silent dropping!).
      const requestedAmenities = cmd.pref.requestedAmenities ?? [];
      const catalogHasAmenities = allOptions.some((o) => Array.isArray(o.details?.amenities) && o.details.amenities.length > 0);
      let amenityNote = '';
      let hotelOnlyUrl = null;
      if (requestedAmenities.length > 0 && !catalogHasAmenities) {
        const listStr = requestedAmenities.join(', ');
        amenityNote = `This full-package hotel catalog does not track amenities (${listStr}), so I can't filter by ${listStr} here. Use Hotels & stays (no flights) to filter by verified amenities.`;
        hotelOnlyUrl = buildPrismHandoffUrl({
          destination: cmd.cityStay?.city || pkg.country,
          start_date: pkg.start_date,
          nights: pkg.nights,
          adults: pkg.travelers?.adults,
          amenities: requestedAmenities,
        });
      }

      const chosen = pickHotelOption(allOptions.filter((o) => !cmd.exclude?.includes(o.catalog_id)), cmd.pref, currentOpt?.details?.stars);
      if (!chosen) {
        clearClaraHighlight();
        openChange(browseTarget);
        return {
          ok: false,
          speech: amenityNote
            ? `${amenityNote} I've also opened all available hotels for you.`
            : `${cmd.pref.cheaper ? 'No cheaper hotel fits those nights.' : 'No other hotel fits those nights.'} I've opened the full list so you can see why.`,
        };
      }

      const swapCmd = { ...chosen.command, base_version: pkg.version };
      const preview = await previewPackageChange(packageId, swapCmd);
      if (!preview?.valid || !preview.preview_token) {
        clearClaraHighlight();
        const reason = preview?.violations?.[0]?.message || 'That hotel could not be previewed.';
        return { ok: false, speech: `I couldn't preview ${chosen.name}: ${reason}` };
      }

      const beforeStars = currentOpt?.details?.stars ?? null;
      const afterStars = chosen.details?.stars ?? null;
      const beforeLabel = beforeStars ? `${ev.name} (${beforeStars}★)` : ev.name;
      const afterLabel = afterStars ? `${chosen.name} (${afterStars}★)` : chosen.name;
      const starDropWarning = (beforeStars && afterStars && afterStars < beforeStars)
        ? `This downgrades from ${beforeStars}★ to ${afterStars}★`
        : '';

      const undoCommand = currentOpt
        ? (currentOpt.command ?? {
            kind: 'CHANGE_HOTEL',
            stay_id: ev.item_id,
            hotel_id: currentOpt.catalog_id,
            room_id: currentOpt.room_id,
          })
        : null;

      finishSteps(`Previewed ${chosen.name} (not applied yet)`);

      const summaryParts = [`I found ${chosen.name} for ${priceInWords(preview.price_difference_inr)}.`];
      if (starDropWarning) summaryParts.push(`It has ${afterStars} stars and your hotel now has ${beforeStars}.`);
      if (amenityNote) summaryParts.push(`I can’t check for ${requestedAmenities.join(', ')} here.`);
      summaryParts.push('Shall I switch?');

      return {
        ok: true,
        speech: summaryParts.join(' '),
        pendingProposal: {
          kind: 'SWAP_HOTEL',
          suggestedId: chosen.catalog_id,
          title: 'Change your hotel',
          beforeLabel,
          afterLabel,
          starDropWarning,
          amenityNote,
          hotelOnlyUrl,
          priceDiff: preview.price_difference_inr,
          newTotal: preview.new_total_inr,
          browseTarget,
          executeSpec: {
            kind: 'COMMAND',
            packageId,
            command: swapCmd,
            baseVersion: pkg.version,
            previewToken: preview.preview_token,
            chosenName: chosen.name,
            oldName: ev.name,
            highlightItemId: ev.item_id,
            highlightDate: day.date,
            actionVerb: 'switched hotel to',
            undoCommand,
          },
        },
      };
    }

    if (cmd.kind === 'SWAP_FLIGHT') {
      const targetId = cmd.leg === 'return_flight' ? 'flight:return' : 'flight:arrival';
      let flightHit = null;
      for (const day of pkg.days ?? []) {
        const ev = (day.events ?? []).find((e) => e.kind === 'FLIGHT' && e.item_id === targetId);
        if (ev) { flightHit = { day, ev }; break; }
      }
      if (!flightHit) return { ok: false, speech: "I couldn't find that flight in your itinerary." };

      const { day, ev } = flightHit;
      const browseTarget = { kind: cmd.leg, label: `Change flight: ${ev.name}` };
      pushStep(`Comparing ${cmd.leg === 'return_flight' ? 'return' : 'arrival'} flights`);
      setClaraHighlight({ itemId: ev.item_id, date: day.date, kind: 'inspecting', label: 'Comparing flights' });

      const optsResp = await getPackageOptions(packageId, { kind: cmd.leg });
      const allOptions = optsResp?.alternatives ?? optsResp?.options ?? [];
      const currentOpt = allOptions.find((o) => o.current);
      const chosen = pickFlightOption(allOptions.filter((o) => !cmd.exclude?.includes(o.catalog_id)), cmd.pref);
      if (!chosen) {
        clearClaraHighlight();
        openChange(browseTarget);
        return { ok: false, speech: `${cmd.pref.cheaper ? 'No cheaper flight fits your dates.' : 'No other flight fits your dates.'} I've opened the full list so you can see why.` };
      }

      const swapCmd = { ...chosen.command, base_version: pkg.version };
      const preview = await previewPackageChange(packageId, swapCmd);
      if (!preview?.valid || !preview.preview_token) {
        clearClaraHighlight();
        const reason = preview?.violations?.[0]?.message || 'That flight could not be previewed.';
        return { ok: false, speech: `I couldn't preview ${chosen.name}: ${reason}` };
      }

      const undoCommand = currentOpt
        ? (currentOpt.command ?? {
            kind: cmd.leg === 'return_flight' ? 'CHANGE_RETURN_FLIGHT' : 'CHANGE_ARRIVAL_FLIGHT',
            flight_id: currentOpt.catalog_id,
          })
        : null;

      finishSteps(`Previewed ${chosen.name} (not applied yet)`);

      return {
        ok: true,
        speech: `I found ${chosen.name} for ${priceInWords(preview.price_difference_inr)}. Shall I switch?`,
        pendingProposal: {
          kind: 'SWAP_FLIGHT',
          suggestedId: chosen.catalog_id,
          title: `Change your ${cmd.leg === 'return_flight' ? 'flight home' : 'flight out'}`,
          beforeLabel: ev.name,
          afterLabel: chosen.name,
          priceDiff: preview.price_difference_inr,
          newTotal: preview.new_total_inr,
          browseTarget,
          executeSpec: {
            kind: 'COMMAND',
            packageId,
            command: swapCmd,
            baseVersion: pkg.version,
            previewToken: preview.preview_token,
            chosenName: chosen.name,
            oldName: ev.name,
            highlightItemId: ev.item_id,
            highlightDate: day.date,
            actionVerb: 'switched flight to',
            undoCommand,
          },
        },
      };
    }

    if (cmd.kind === 'SWAP_TRANSFER') {
      for (const day of pkg.days ?? []) {
        const tr = (day.events ?? []).find((e) => e.kind === 'TRANSFER');
        if (tr) {
          const kind = tr.item_id === 'leg:arrival' || tr.item_id === 'leg:departure' ? 'airport_transfer' : 'intercity_transfer';
          openChange({ kind, item_id: tr.item_id, label: `Change transfer: ${tr.name}` });
          finishSteps('Opened transfer options');
          return { ok: true, speech: "I've opened the transfer options so you can choose your preferred vehicle." };
        }
      }
    }

    return {
      ok: false,
      speech: "Try asking me to shift an attraction on Day 2, compare a cheaper hotel, test a 3-hour flight delay, or save this trip.",
    };
  } catch (err) {
    clearClaraHighlight();
    return {
      ok: false,
      speech: err?.message ? `Something got in the way: ${err.message}` : "I couldn't inspect that adjustment just now. Please try again.",
    };
  }
}

/**
 * Apply an explicitly approved `pendingProposal` using authoritative backend preview+apply tokens.
 * Returns `{ ok, speech, undoAction, quickPicks }`.
 */
export async function applyClaraProposal(proposal, pkgProp, { onStep } = {}) {
  const pkg = bookingStore.getState().result?.response?.package ?? pkgProp;
  if (!proposal?.executeSpec || !pkg) {
    return { ok: false, speech: 'No pending change to apply.' };
  }
  const { pushStep, finishSteps } = makeStepTracker(onStep);
  const spec = proposal.executeSpec;
  const packageId = spec.packageId ?? pkg.id ?? pkg.package_id;

  try {
    if (spec.kind === 'SWAP_ATTRACTION') {
      const { day, oldEv, chosen, toDay = day } = spec;
      const moving = toDay !== day;
      pushStep(moving ? `Moving ${oldEv.name} to Day ${toDay.day_number}` : `Replacing ${oldEv.name} on Day ${day.day_number}`);
      const removed = await applyVerifiedCommand(packageId, {
        kind: 'REMOVE_ATTRACTION',
        item_id: oldEv.item_id,
        base_version: pkg.version,
      });
      if (!removed.ok) {
        clearClaraHighlight();
        return { ok: false, speech: `I couldn't shift ${oldEv.name}: ${removed.reason}` };
      }
      const midPkg = removed.response.package;
      const addCmd = chosen.command
        ? { ...chosen.command, base_version: midPkg.version }
        : { kind: 'ADD_ATTRACTION', attraction_id: chosen.catalog_id, date: day.date, base_version: midPkg.version };
      const added = await applyVerifiedCommand(packageId, addCmd);
      if (!added.ok) {
        const reason = added.reason.replace(/\.$/, '');
        const restored = await applyVerifiedCommand(packageId, { ...addBack(oldEv, day.date), base_version: midPkg.version });
        commitClaraPackageResponse((restored.ok ? restored : removed).response, restored.ok ? `Kept ${oldEv.name}.` : `${oldEv.name} was removed.`);
        clearClaraHighlight();
        const outcome = restored.ok ? `${oldEv.name} stays on Day ${day.day_number}.` : `I also couldn't put ${oldEv.name} back: ${restored.reason}`;
        return { ok: false, speech: `I couldn't ${moving ? `move it to Day ${toDay.day_number}` : `schedule ${chosen.name}`}: ${reason}. ${outcome}` };
      }

      const finalPkg = added.response.package;
      const newDay = finalPkg.days.find((d) => d.date === toDay.date);
      const newEv = newDay?.events?.find((e) => e.kind === 'ATTRACTION' && e.catalog_id === chosen.catalog_id);
      const diff = finalPkg.total_inr - pkg.total_inr;
      const diffNote = diff === 0 ? 'same total' : formatSignedINR(diff);
      commitClaraPackageResponse(
        added.response,
        moving ? `Clara moved ${oldEv.name} to Day ${toDay.day_number} (${diffNote}). Version ${finalPkg.version}.`
          : `Clara swapped ${oldEv.name} → ${chosen.name} on Day ${day.day_number} (${diffNote}). Version ${finalPkg.version}.`,
        newEv?.item_id,
      );
      setClaraHighlight({
        itemId: newEv?.item_id ?? null,
        date: toDay.date,
        kind: 'updated',
        label: moving ? `Moved to Day ${toDay.day_number}` : `Swapped to ${chosen.name}`,
        autoClearMs: 8000,
      });
      finishSteps(moving ? `Moved to Day ${toDay.day_number}` : `Swapped to ${chosen.name} (${diffNote})`);
      return {
        ok: true,
        speech: `Done, ${moving ? `${oldEv.name} is now on Day ${toDay.day_number}${newEv?.start?.length > 10 ? ` at ${newEv.start.slice(11, 16)}` : ''}` : `I've shifted Day ${day.day_number} from ${oldEv.name} to ${chosen.name}`}. Your updated total is ${formatINR(finalPkg.total_inr)}.`,
        undoAction: newEv
          ? {
              kind: 'RESTORE_SWAPPED_ATTRACTION',
              packageId,
              label: moving ? `Undo (back to Day ${day.day_number})` : `Undo swap (restore ${oldEv.name})`,
              removeItemId: newEv.item_id,
              restoreCommand: addBack(oldEv, day.date),
              restoreName: oldEv.name,
              day,
            }
          : null,
        quickPicks: moving ? [] : [
          { label: `Try another on Day ${day.day_number}`, text: `Swap ${chosen.name} to something else` },
          { label: 'Save this trip', text: 'Save this trip' },
        ],
      };
    }

    // Single-command verified apply (hotel, flight, add attraction, remove attraction)
    pushStep(`Applying ${spec.chosenName}`);
    let appliedResponse;
    if (pkg.version === spec.baseVersion && spec.previewToken) {
      appliedResponse = await applyPackageChange(packageId, {
        ...spec.command,
        base_version: pkg.version,
        preview_token: spec.previewToken,
      });
    } else {
      const res = await applyVerifiedCommand(packageId, { ...spec.command, base_version: pkg.version });
      if (!res.ok) {
        clearClaraHighlight();
        return { ok: false, speech: `I couldn't apply ${spec.chosenName}: ${res.reason}` };
      }
      appliedResponse = res.response;
    }

    const finalPkg = appliedResponse.package;
    const diff = finalPkg.total_inr - pkg.total_inr;
    commitClaraPackageResponse(
      appliedResponse,
      `Clara ${spec.actionVerb} ${spec.chosenName} (${formatSignedINR(diff)}). Version ${finalPkg.version}.`,
      spec.highlightItemId,
    );

    let undoAction = null;
    if (proposal.kind === 'ADD_ATTRACTION') {
      const addedEv = finalPkg.days?.find((d) => d.date === spec.day?.date)?.events?.find((e) => e.catalog_id === spec.chosenCatalogId);
      setClaraHighlight({ itemId: addedEv?.item_id ?? null, date: spec.day?.date, kind: 'updated', label: `Added ${spec.chosenName}`, autoClearMs: 8000 });
      if (addedEv) {
        undoAction = {
          kind: 'COMMAND',
          packageId,
          label: `Undo (remove ${spec.chosenName})`,
          command: { kind: 'REMOVE_ATTRACTION', item_id: addedEv.item_id },
          restoredName: `Day ${spec.day?.day_number}`,
          highlightDate: spec.day?.date,
        };
      }
    } else if (proposal.kind === 'REMOVE_ATTRACTION') {
      setClaraHighlight({ date: spec.day?.date, kind: 'updated', label: `Removed ${spec.chosenName}`, autoClearMs: 6000 });
      if (spec.oldEv?.catalog_id) {
        undoAction = {
          kind: 'COMMAND',
          packageId,
          label: `Undo (restore ${spec.oldEv.name})`,
          command: addBack(spec.oldEv, spec.day?.date),
          restoredName: spec.oldEv.name,
          highlightDate: spec.day?.date,
        };
      }
    } else {
      setClaraHighlight({
        itemId: spec.highlightItemId ?? null,
        date: spec.highlightDate ?? null,
        kind: 'updated',
        label: `Updated to ${spec.chosenName}`,
        autoClearMs: 8000,
      });
      if (spec.undoCommand) {
        undoAction = {
          kind: 'COMMAND',
          packageId,
          label: `Undo (restore ${spec.oldName})`,
          command: spec.undoCommand,
          restoredName: spec.oldName,
          highlightItemId: spec.highlightItemId,
          highlightDate: spec.highlightDate,
        };
      }
    }

    finishSteps(`Applied ${spec.chosenName} (${formatSignedINR(diff)})`);
    return {
      ok: true,
      speech: `Done, I've ${spec.actionVerb} ${spec.chosenName}. Your updated total is ${formatINR(finalPkg.total_inr)}.`,
      undoAction,
      quickPicks: [{ label: 'Save this trip', text: 'Save this trip' }],
    };
  } catch (err) {
    clearClaraHighlight();
    return {
      ok: false,
      speech: err?.message ? `Could not apply that change: ${err.message}` : "I couldn't apply that change just now.",
    };
  }
}

/**
 * Reverse the most recent Clara mutation using fresh backend preview+apply tokens.
 */
export async function undoClaraAction(undoAction, pkgProp, { onStep } = {}) {
  const pkg = bookingStore.getState().result?.response?.package ?? pkgProp;
  if (!undoAction || !pkg) {
    return { ok: false, speech: 'Nothing to undo.' };
  }
  const { pushStep, finishSteps } = makeStepTracker(onStep);
  const packageId = undoAction.packageId ?? pkg.id ?? pkg.package_id;

  try {
    if (undoAction.kind === 'RESTORE_SWAPPED_ATTRACTION') {
      pushStep(`Restoring ${undoAction.restoreName}`);
      const removed = await applyVerifiedCommand(packageId, {
        kind: 'REMOVE_ATTRACTION',
        item_id: undoAction.removeItemId,
        base_version: pkg.version,
      });
      if (!removed.ok) {
        return { ok: false, speech: `Could not undo: ${removed.reason}` };
      }
      const midPkg = removed.response.package;
      const restored = await applyVerifiedCommand(packageId, { ...undoAction.restoreCommand, base_version: midPkg.version });
      if (!restored.ok) {
        commitClaraPackageResponse(removed.response, `Removed replacement, but could not re-add ${undoAction.restoreName}.`);
        return { ok: false, speech: `Could not restore ${undoAction.restoreName}: ${restored.reason}` };
      }
      const finalPkg = restored.response.package;
      commitClaraPackageResponse(restored.response, `Undid swap · restored ${undoAction.restoreName}. Version ${finalPkg.version}.`);
      setClaraHighlight({ date: undoAction.day.date, kind: 'updated', label: `Restored ${undoAction.restoreName}`, autoClearMs: 6000 });
      finishSteps(`Restored ${undoAction.restoreName}`);
      return { ok: true, speech: `Undone. ${undoAction.restoreName} is back, and your total is ${formatINR(finalPkg.total_inr)}.` };
    }

    pushStep(`Restoring ${undoAction.restoredName}`);
    const res = await applyVerifiedCommand(packageId, { ...undoAction.command, base_version: pkg.version });
    if (!res.ok) {
      return { ok: false, speech: `Could not undo: ${res.reason}` };
    }
    const finalPkg = res.response.package;
    commitClaraPackageResponse(res.response, `Undid change · restored ${undoAction.restoredName}. Version ${finalPkg.version}.`, undoAction.highlightItemId);
    setClaraHighlight({
      itemId: undoAction.highlightItemId ?? null,
      date: undoAction.highlightDate ?? null,
      kind: 'updated',
      label: `Restored ${undoAction.restoredName}`,
      autoClearMs: 6000,
    });
    finishSteps(`Restored ${undoAction.restoredName}`);
    return {
      ok: true,
      speech: `Undone. ${undoAction.restoredName} is back, and your total is ${formatINR(finalPkg.total_inr)}.`,
    };
  } catch (err) {
    return {
      ok: false,
      speech: err?.message ? `Could not undo: ${err.message}` : "I couldn't undo that change just now.",
    };
  }
}

export function getActiveBookingDelayOpen() {
  const st = bookingStore.getState().delay?.status;
  return st === 'ready' || st === 'loading';
}
