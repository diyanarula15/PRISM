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
} from '../../state/bookingStore.js';
import { saveTrip } from '../../services/savedTripsApi.js';
import {
  applyPackageChange,
  getPackageOptions,
  previewPackageChange,
} from '../../services/travelApi.js';
import { defaultTripName } from '../saved-trips/SaveTripButton.jsx';
import { buildPrismHandoffUrl, formatDay, formatINR, formatSignedINR } from '../format.js';

const ORDINAL_DAY = {
  first: 1, one: 1, '1st': 1,
  second: 2, two: 2, '2nd': 2,
  third: 3, three: 3, '3rd': 3,
  fourth: 4, four: 4, '4th': 4,
  fifth: 5, five: 5, '5th': 5,
  sixth: 6, six: 6, '6th': 6,
  seventh: 7, seven: 7, '7th': 7,
  eighth: 8, eight: 8, '8th': 8,
  ninth: 9, nine: 9, '9th': 9,
  tenth: 10, ten: 10, '10th': 10,
};

const CATEGORY_HINTS = [
  ['culture', /\b(?:cultur(?:e|al)|temple|shrine|heritage|historic(?:al)?|palace|traditional)\b/i],
  ['museum', /\b(?:museum|gallery|art|exhibit)\b/i],
  ['nature', /\b(?:nature|park|garden|beach|mountain|scenic|outdoor|botanical|forest|island)\b/i],
  ['food', /\b(?:food|market|street food|culinary|dining|taste|ramen|cafe)\b/i],
  ['shopping', /\b(?:shop(?:ping)?|mall|souvenir|bazaar|district)\b/i],
  ['adventure', /\b(?:adventure|thrill|theme park|water|hike|cruise|boat|ride)\b/i],
  ['landmark', /\b(?:landmark|tower|view|observation|skyline|iconic|famous)\b/i],
  ['entertainment', /\b(?:entertainment|show|nightlife|aquarium|zoo|interactive)\b/i],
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

function extractDayNumber(text) {
  const mNum = text.match(/\bday\s*(\d{1,2})\b/i);
  if (mNum) return Number(mNum[1]);
  const mWord = text.match(/\b(?:day\s+(one|two|three|four|five|six|seven|eight|nine|ten)|(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|1st|2nd|3rd|4th|5th|6th|7th|8th|9th|10th)\s+day)\b/i);
  if (mWord) {
    const key = (mWord[1] || mWord[2] || '').toLowerCase();
    return ORDINAL_DAY[key] ?? null;
  }
  return null;
}

function extractPreference(text) {
  const t = text.toLowerCase();
  const categories = CATEGORY_HINTS.filter(([, re]) => re.test(t)).map(([cat]) => cat);
  const requestedAmenities = HOTEL_AMENITY_PATTERNS.filter(([, re]) => re.test(t)).map(([name]) => name);
  return {
    cheaper: /\b(?:cheap(?:er|est)?|budget|less expensive|affordable|save money|lower price|free)\b/i.test(t),
    freeOnly: /\bfree\b/i.test(t),
    upgrade: /\b(?:better|best|upgrade|luxury|nicer|higher[- ]rated|top[- ]rated|5[- ]?star|five[- ]?star|premium|closer|central)\b/i.test(t),
    faster: /\b(?:fast(?:er|est)?|quick(?:er|est)?|shorter|short(?:er)?|non[- ]?stop|direct)\b/i.test(t),
    nonStop: /\b(?:non[- ]?stop|direct)\b/i.test(t),
    childFriendly: /\b(?:kid|child|family)[- ]?friendly\b/i.test(t),
    categories,
    requestedAmenities,
  };
}

function findNamedEvent(text, pkg, kindFilter) {
  const lower = text.toLowerCase();
  let best = null;
  for (const day of pkg?.days ?? []) {
    for (const ev of day.events ?? []) {
      if (kindFilter && ev.kind !== kindFilter) continue;
      const name = String(ev.name || '').toLowerCase();
      if (!name || name.length < 3) continue;
      if (lower.includes(name)) {
        if (!best || name.length > best.ev.name.length) best = { day, ev };
      } else {
        const tokens = name.split(/[^a-z0-9]+/).filter((w) => w.length >= 4 && !['hotel', 'tokyo', 'kyoto', 'osaka', 'temple', 'museum', 'tower', 'park', 'grand', 'palace'].includes(w));
        if (tokens.some((tok) => lower.includes(tok))) {
          if (!best) best = { day, ev };
        }
      }
    }
  }
  return best;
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

/**
 * Pure parser: map a natural spoken/typed post-search instruction into a structured command.
 * `hasProposal`: a change is waiting for a yes or no. `previous`: the last hotel, flight or attraction command.
 */
export function parseItineraryCommand(rawText, { pkg = null, options = null, delayOpen = false, hasProposal = false, previous = null } = {}) {
  const text = String(rawText || '').trim();
  if (!text) return { kind: 'UNKNOWN' };
  const lower = text.toLowerCase();
  if (hasProposal && YES_RE.test(text)) return { kind: 'CONFIRM' };
  if (hasProposal && NO_RE.test(text)) return { kind: 'DISMISS' };
  const pref = extractPreference(text);
  const dayNumber = extractDayNumber(text);

  // 1. Options screen selection ("pick the cheapest one", "choose the best rated", "I like the first one")
  if (Array.isArray(options) && options.length > 0 && !pkg) {
    if (/\b(?:pick|choose|select|go with|take|open|explore|i like|want)\b/i.test(lower) || /\b(?:cheapest|fastest|best rated|first|second|third)\b/i.test(lower)) {
      let chosen = null;
      if (/\b(?:cheap(?:est)?|lowest|budget)\b/i.test(lower)) {
        chosen = [...options].sort((a, b) => (a.total_inr ?? Infinity) - (b.total_inr ?? Infinity))[0];
      } else if (/\b(?:fast(?:est)?|quick(?:est)?|shortest)\b/i.test(lower)) {
        // Personalized cards are ordered by pace, so use their measured travel times and stars.
        chosen = options.filter((o) => Number.isFinite(o.metrics?.travel_minutes))
          .sort((a, b) => a.metrics.travel_minutes - b.metrics.travel_minutes)[0]
          ?? options.find((o) => /fast/i.test(`${o.label ?? ''} ${o.title ?? ''} ${o.badge ?? ''} ${(o.badges ?? []).join(' ')}`));
      } else if (/\b(?:best[- ]?rated|highest[- ]?rated|top|luxury|nicest)\b/i.test(lower)) {
        chosen = options.filter((o) => !o.over_budget && Number.isFinite(o.metrics?.weighted_hotel_stars))
          .sort((a, b) => b.metrics.weighted_hotel_stars - a.metrics.weighted_hotel_stars)[0]
          ?? options.find((o) => /rated|best/i.test(`${o.label ?? ''} ${o.title ?? ''} ${o.badge ?? ''} ${(o.badges ?? []).join(' ')}`));
      } else if (/\b(?:second|2nd|two|2)\b/i.test(lower)) {
        chosen = options[1] ?? options[0];
      } else if (/\b(?:third|3rd|three|3)\b/i.test(lower)) {
        chosen = options[2] ?? options[options.length - 1];
      } else {
        chosen = options[0];
      }
      if (chosen) return { kind: 'CHOOSE_OPTION', option: chosen };
    }
    return { kind: 'UNKNOWN' };
  }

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
  if (/\b(?:delay(?:ed)?|late\s+arrival|late\s+flight|flight\s+is\s+late|rescue)\b/i.test(lower)) {
    return { kind: 'DELAY_RESCUE', minutes: extractDelayMinutes(text) };
  }

  // 4. Save / bookmark trip ("save this trip", "bookmark this as Japan Family")
  if (/\b(?:save|bookmark|keep)\b/i.test(lower) && /\b(?:trip|holiday|itinerary|package|this|it)\b/i.test(lower)) {
    const asMatch = text.match(/\b(?:as|called|named)\s+["“]?([^"”.;!?]{2,55})["”]?/i);
    return { kind: 'SAVE_TRIP', customName: asMatch ? asMatch[1].trim() : null };
  }

  // 5. Explore / change cities atlas ("change cities", "edit route", "open atlas")
  if (/\b(?:atlas|route\s+map|change\s+(?:the\s+)?cit(?:y|ies)|edit\s+(?:the\s+)?route|different\s+cit(?:y|ies))\b/i.test(lower)) {
    return { kind: 'OPEN_ATLAS' };
  }

  const wantsSwap = /\b(?:swap|shift|switch|replace|change|different|something\s+else|another|instead|other\s+one|trade)\b/i.test(lower);
  const wantsBrowse = /\b(?:find|show|look\s+for|search|compare|see|browse|list)\b/i.test(lower);
  const browseOnly = wantsBrowse && !wantsSwap;
  const wantsAdd = /\b(?:add|include|schedule|book|squeeze\s+in|fit\s+in|put)\b/i.test(lower);
  const wantsRemove = /\b(?:remove|drop|delete|skip|cancel|take\s+off|cut)\b/i.test(lower);

  // 6. Attraction swap / shift / replace
  const namedAttr = findNamedEvent(text, pkg, 'ATTRACTION');
  const mentionsAttraction = Boolean(
    namedAttr
    || /\b(?:attraction|sightseeing|visit|activity|activities|museum|temple|shrine|landmark|park|experience|tour|excursion|stop)\b/i.test(lower),
  );

  if (mentionsAttraction && (wantsSwap || browseOnly)) {
    return { kind: 'SWAP_ATTRACTION', dayNumber, named: namedAttr, pref, browseOnly };
  }
  if (mentionsAttraction && wantsRemove) {
    return { kind: 'REMOVE_ATTRACTION', dayNumber, named: namedAttr };
  }
  if (mentionsAttraction && wantsAdd) {
    return { kind: 'ADD_ATTRACTION', dayNumber, pref };
  }

  // 7. Hotel swap / search ("find me a cheaper hotel in Dubai with a pool", "upgrade the hotel")
  const mentionsHotel = /\b(?:hotel|stay|room|accommodation|resort|property)\b/i.test(lower) || Boolean(findNamedEvent(text, pkg, 'CHECK_IN'));
  if (mentionsHotel && (wantsSwap || wantsBrowse || pref.cheaper || pref.upgrade || pref.requestedAmenities.length > 0)) {
    return { kind: 'SWAP_HOTEL', cityStay: findCityMention(text, pkg), dayNumber, pref, browseOnly };
  }

  // 8. Flight swap ("cheaper flight", "faster flight", "non-stop flight", "change return flight")
  const mentionsFlight = /\b(?:flight|airline|plane|fly(?:ing)?)\b/i.test(lower);
  if (mentionsFlight && (wantsSwap || wantsBrowse || pref.cheaper || pref.faster || pref.nonStop || pref.upgrade)) {
    const leg = /\b(?:return|home|outbound\s+home|back|departure\s+home)\b/i.test(lower) ? 'return_flight' : 'arrival_flight';
    return { kind: 'SWAP_FLIGHT', leg, pref, browseOnly };
  }

  // 9. Transfer swap
  if (/\b(?:transfer|taxi|shuttle|train|cab|ride)\b/i.test(lower) && (wantsSwap || wantsBrowse || pref.cheaper || pref.faster)) {
    return { kind: 'SWAP_TRANSFER', pref };
  }

  // 10. A short follow-up to the last suggestion
  return continueTopic(text, previous, { pref, dayNumber, pkg }) ?? { kind: 'UNKNOWN' };
}

function scoreAttractionOption(opt, pref) {
  let score = 0;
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

function pickHotelOption(options, pref) {
  const valid = options.filter((o) => o.valid && !o.current && o.command);
  if (!valid.length) return null;
  if (pref.cheaper) {
    return [...valid].sort((a, b) => (a.proposed_total_inr ?? Infinity) - (b.proposed_total_inr ?? Infinity))[0];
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
  if (pref.cheaper) {
    return [...valid].sort((a, b) => (a.proposed_total_inr ?? Infinity) - (b.proposed_total_inr ?? Infinity))[0];
  }
  const withinBudget = valid.filter((o) => !o.over_budget_inr);
  return withinBudget[0] ?? valid[0];
}

function resolveTargetAttraction(cmd, pkg) {
  if (cmd.named) return cmd.named;
  const days = pkg.days ?? [];
  if (cmd.dayNumber) {
    const day = days.find((d) => d.day_number === cmd.dayNumber);
    const ev = day?.events?.find((e) => e.kind === 'ATTRACTION');
    if (day && ev) return { day, ev };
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
  const fullDays = days.filter((d) => d.day_type === 'FULL_DAY');
  const pool = fullDays.length ? fullDays : days;
  return [...pool].sort((a, b) => {
    const ca = (a.events ?? []).filter((e) => e.kind === 'ATTRACTION').length;
    const cb = (b.events ?? []).filter((e) => e.kind === 'ATTRACTION').length;
    return ca - cb;
  })[0];
}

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
        speech: `I've opened the ${hrs}-hour flight delay simulation on screen so you can inspect the schedule impact.`,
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

    if (pkg.status !== 'PLANNED') {
      return {
        ok: false,
        speech: "This holiday is already confirmed and locked, so I can't alter its itinerary.",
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
        .filter((o) => !o.current && o.catalog_id !== oldEv.catalog_id && !cmd.exclude?.includes(o.catalog_id));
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
        speech: `I found ${chosen.name} to replace ${oldEv.name} on Day ${day.day_number}${estDiff != null ? ` (${estDiff === 0 ? 'same price' : formatSignedINR(estDiff)})` : ''}. Review below before I change anything.`,
        pendingProposal: {
          kind: 'SWAP_ATTRACTION',
          suggestedId: chosen.catalog_id,
          title: `Swap Day ${day.day_number} attraction`,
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
        .filter((o) => o.valid && !o.current && !cmd.exclude?.includes(o.catalog_id))
        .sort((a, b) => scoreAttractionOption(b, cmd.pref) - scoreAttractionOption(a, cmd.pref));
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
        speech: `I can add ${chosen.name} on Day ${day.day_number} (${formatSignedINR(preview.price_difference_inr)} · new total ${formatINR(preview.new_total_inr)}). Confirm below to apply.`,
        pendingProposal: {
          kind: 'ADD_ATTRACTION',
          suggestedId: chosen.catalog_id,
          title: `Add attraction on Day ${day.day_number}`,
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
        speech: `Removing ${ev.name} from Day ${day.day_number} changes your total by ${formatSignedINR(preview.price_difference_inr)} (new total ${formatINR(preview.new_total_inr)}). Confirm below to apply.`,
        pendingProposal: {
          kind: 'REMOVE_ATTRACTION',
          title: `Remove Day ${day.day_number} attraction`,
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

      const chosen = pickHotelOption(allOptions.filter((o) => !cmd.exclude?.includes(o.catalog_id)), cmd.pref);
      if (!chosen) {
        clearClaraHighlight();
        openChange(browseTarget);
        return {
          ok: false,
          speech: amenityNote
            ? `${amenityNote} I've also opened all available hotels for you.`
            : "No other valid hotel is available for that stay. I've opened the hotel drawer so you can inspect all properties.",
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
        ? `Heads up: downgrades from ${beforeStars}★ to ${afterStars}★`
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

      const summaryParts = [
        `Found ${afterLabel} (${formatSignedINR(preview.price_difference_inr)} · new total ${formatINR(preview.new_total_inr)}).`,
      ];
      if (starDropWarning) summaryParts.push(`${starDropWarning}.`);
      if (amenityNote) summaryParts.push(amenityNote);
      summaryParts.push('Nothing has been changed yet — choose Apply change or Browse all options below.');

      return {
        ok: true,
        speech: summaryParts.join(' '),
        pendingProposal: {
          kind: 'SWAP_HOTEL',
          suggestedId: chosen.catalog_id,
          title: cmd.browseOnly ? 'Cheapest / matching hotel found' : 'Proposed hotel change',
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
        return { ok: false, speech: "There isn't another valid flight for that leg. I've opened the flight options so you can review them." };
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
        speech: `Found ${chosen.name} (${formatSignedINR(preview.price_difference_inr)} · new total ${formatINR(preview.new_total_inr)}). Confirm below to switch.`,
        pendingProposal: {
          kind: 'SWAP_FLIGHT',
          suggestedId: chosen.catalog_id,
          title: `Proposed ${cmd.leg === 'return_flight' ? 'return' : 'arrival'} flight change`,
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
      const { day, oldEv, chosen } = spec;
      pushStep(`Replacing ${oldEv.name} on Day ${day.day_number}`);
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
        const restored = await applyVerifiedCommand(packageId, {
          kind: 'ADD_ATTRACTION',
          attraction_id: oldEv.catalog_id,
          date: day.date,
          base_version: midPkg.version,
        });
        if (restored.ok) commitClaraPackageResponse(restored.response, `Kept ${oldEv.name}.`);
        clearClaraHighlight();
        return { ok: false, speech: `I couldn't schedule ${chosen.name}: ${added.reason}. Kept ${oldEv.name}.` };
      }

      const finalPkg = added.response.package;
      const newDay = finalPkg.days.find((d) => d.date === day.date);
      const newEv = newDay?.events?.find((e) => e.kind === 'ATTRACTION' && e.catalog_id === chosen.catalog_id);
      const diff = finalPkg.total_inr - pkg.total_inr;
      const diffNote = diff === 0 ? 'same total' : formatSignedINR(diff);
      commitClaraPackageResponse(
        added.response,
        `Clara swapped ${oldEv.name} → ${chosen.name} on Day ${day.day_number} (${diffNote}). Version ${finalPkg.version}.`,
        newEv?.item_id,
      );
      setClaraHighlight({
        itemId: newEv?.item_id ?? null,
        date: day.date,
        kind: 'updated',
        label: `Swapped to ${chosen.name}`,
        autoClearMs: 8000,
      });
      finishSteps(`Swapped to ${chosen.name} (${diffNote})`);
      return {
        ok: true,
        speech: `Done, I've shifted Day ${day.day_number} from ${oldEv.name} to ${chosen.name}. Your updated total is ${formatINR(finalPkg.total_inr)}.`,
        undoAction: newEv
          ? {
              kind: 'RESTORE_SWAPPED_ATTRACTION',
              packageId,
              label: `Undo swap (restore ${oldEv.name})`,
              removeItemId: newEv.item_id,
              restoreCatalogId: oldEv.catalog_id,
              restoreName: oldEv.name,
              day,
            }
          : null,
        quickPicks: [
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
          command: { kind: 'ADD_ATTRACTION', attraction_id: spec.oldEv.catalog_id, date: spec.day?.date },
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
      const restored = await applyVerifiedCommand(packageId, {
        kind: 'ADD_ATTRACTION',
        attraction_id: undoAction.restoreCatalogId,
        date: undoAction.day.date,
        base_version: midPkg.version,
      });
      if (!restored.ok) {
        commitClaraPackageResponse(removed.response, `Removed replacement, but could not re-add ${undoAction.restoreName}.`);
        return { ok: false, speech: `Could not restore ${undoAction.restoreName}: ${restored.reason}` };
      }
      const finalPkg = restored.response.package;
      commitClaraPackageResponse(restored.response, `Undid swap · restored ${undoAction.restoreName}. Version ${finalPkg.version}.`);
      setClaraHighlight({ date: undoAction.day.date, kind: 'updated', label: `Restored ${undoAction.restoreName}`, autoClearMs: 6000 });
      finishSteps(`Restored ${undoAction.restoreName}`);
      return { ok: true, speech: `Undone — I've restored ${undoAction.restoreName}. Your total is back to ${formatINR(finalPkg.total_inr)}.` };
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
      speech: `Undone — restored ${undoAction.restoredName}. Your total is back to ${formatINR(finalPkg.total_inr)}.`,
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
