import { amount, duration } from './prismFormat.js';

const PRICE_FIELDS = ['base_price', 'taxes', 'mandatory_fees', 'total_price'];
const OFFER_FIELDS = ['name', 'supplier', 'currency', ...PRICE_FIELDS, 'meal', 'cancellation', 'refundable', 'payment', 'available'];
const HOTEL_FIELDS = ['supplier_property_id', ...OFFER_FIELDS];
const EXPERIENCE_FIELDS = ['supplier_product_id', ...OFFER_FIELDS, 'transfers', 'guide', 'access', 'duration_minutes', 'equipment', 'included_attractions'];
const ROOM_FIELDS = ['id', 'name', 'category', 'occupancy', 'bed', 'size_sqm', 'amenities'];
const SCHEDULE_FIELDS = ['day', 'date', 'start_minute', 'end_minute', 'travel_minutes', 'transport_cost'];

const scorePoints = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const METRICS = {
  accommodation: { category: 'price', label: 'Accommodation', format: amount },
  activities: { category: 'price', label: 'Experience cost', format: amount },
  transport: { category: 'transport', label: 'Ground transport', format: amount },
  total: { category: 'price', label: 'Trip total', format: amount },
  travel_minutes: { category: 'transport', label: 'Travel time', format: duration },
  fit_score: { category: 'score', label: 'Preference fit', format: (value) => `${scorePoints.format(value)} pts`, positiveWhen: 'increase' },
  budget_remaining: { category: 'price', label: 'Budget left', format: amount, positiveWhen: 'increase' },
  mandatory_fees: { category: 'price', label: 'Mandatory fee total', format: amount },
};

const whole = (value) => Number.isSafeInteger(value) ? value : null;
const finite = (value) => Number.isFinite(value) ? value : null;
const sortedUnique = (values) => [...new Set(values)].sort();

function fieldValue(value, isPrice = false) {
  if (isPrice) return whole(value);
  return Array.isArray(value) ? sortedUnique(value) : value ?? null;
}

function recordChange(changes, {
  key, category, previousValue, nextValue, affectedEntityIds = [], severity = 'info', positiveWhen,
}) {
  // Structured comparison values are snapshots with stable fields or sorted sets of IDs.
  if (JSON.stringify(previousValue) === JSON.stringify(nextValue)) return;

  let direction = 'changed';
  let delta;
  if (Number.isFinite(previousValue) && Number.isFinite(nextValue)) {
    delta = nextValue - previousValue;
    if (category === 'score') {
      const roundingNoise = Number.EPSILON * Math.max(1, Math.abs(previousValue), Math.abs(nextValue));
      if (Math.abs(delta) + roundingNoise < 0.01) return;
      delta = Number(delta.toFixed(2));
    }
    direction = delta > 0 ? 'increase' : 'decrease';
    if (positiveWhen) severity = direction === positiveWhen ? 'positive' : 'warning';
  }

  const change = { key, category, previousValue, nextValue, direction, affectedEntityIds, severity };
  if (delta !== undefined) change.delta = delta;
  changes.push(change);
  return change;
}

function compareFields(changes, prefix, category, before, after, fields, affectedEntityIds) {
  for (const field of fields) {
    const isPrice = PRICE_FIELDS.includes(field) || field === 'transport_cost';
    const previousValue = fieldValue(before?.[field], isPrice);
    const nextValue = fieldValue(after?.[field], isPrice);
    const isOfferTerm = field === 'available' || field === 'refundable';
    const severity = isOfferTerm && typeof nextValue === 'boolean'
      ? nextValue ? 'positive' : 'warning'
      : 'info';
    recordChange(changes, {
      key: `${prefix}:${field}`, category, previousValue, nextValue, affectedEntityIds, severity,
      positiveWhen: isPrice || field === 'travel_minutes' ? 'decrease' : undefined,
    });
  }
}

function roomDetails(hotel) {
  const room = Object.fromEntries(ROOM_FIELDS.map((field) => [field, fieldValue(hotel?.room?.[field])]));
  room.group_id = hotel?.room_group_id ?? null;
  return Object.values(room).some((value) => value !== null) ? room : null;
}

function activitySnapshots(plan) {
  const activities = new Map((plan?.selection?.experience_offer_ids ?? []).map((id) => [id, {}]));
  for (const offer of plan?.experiences ?? []) activities.set(offer.id, { offer });
  for (const day of plan?.schedule ?? []) {
    const previousIds = [];
    for (const event of day.events ?? []) {
      const id = event.offer_id;
      const schedule = { ...event, day: day.day, date: day.date, previousIds: [...previousIds] };
      activities.set(id, { ...activities.get(id), schedule });
      previousIds.push(id);
    }
  }
  return activities;
}

// The backend is the authority for mandatory fees (INR, or null when unknown); never recompute them here.
function requiredFees(plan, activities, preferences) {
  return whole(plan?.metrics?.mandatory_fees);
}

function metricValue(plan, key, activities, preferences) {
  const values = plan?.metrics ?? {};
  if (Object.hasOwn(values, key)) return key === 'fit_score' ? finite(values[key]) : whole(values[key]);
  if (key === 'budget_remaining') {
    const budget = whole(preferences?.budget);
    const total = whole(values.total);
    return budget === null || total === null ? null : budget - total;
  }
  if (key === 'mandatory_fees') return requiredFees(plan, activities, preferences);
  return null;
}

function retainedPredecessors(schedule, otherActivities) {
  return schedule.previousIds.filter((id) => otherActivities.get(id)?.schedule?.day === schedule.day).sort();
}

function compareActivity(changes, id, beforeActivities, afterActivities) {
  const before = beforeActivities.get(id);
  const after = afterActivities.get(id);
  const prefix = `activity:${id}`;
  const affectedEntityIds = [id];
  if (!before || !after) {
    const name = (activity) => activity ? activity.offer?.name ?? activity.schedule?.name ?? id : null;
    recordChange(changes, {
      key: `${prefix}:inclusion`, category: 'activity', previousValue: name(before), nextValue: name(after),
      affectedEntityIds, severity: after?.offer?.available === false ? 'warning' : 'info',
    });
    return;
  }

  compareFields(changes, prefix, 'activity', before.offer, after.offer, EXPERIENCE_FIELDS, affectedEntityIds);
  compareFields(changes, prefix, 'schedule', before.schedule, after.schedule, SCHEDULE_FIELDS, affectedEntityIds);

  // Insertions, removals and day changes leave the order of retained same-day visits intact.
  if (before.schedule && after.schedule && before.schedule.day === after.schedule.day) {
    recordChange(changes, {
      key: `${prefix}:order`, category: 'schedule', affectedEntityIds,
      previousValue: retainedPredecessors(before.schedule, afterActivities),
      nextValue: retainedPredecessors(after.schedule, beforeActivities),
    });
  }
}

function metricSummary(key, change) {
  const { label, format } = METRICS[key];
  if (change.delta === undefined) return `${label} is ${change.nextValue === null ? 'unavailable' : 'now available'}`;
  return `${label} ${change.direction === 'increase' ? 'rises' : 'drops'} by ${format(Math.abs(change.delta))}`;
}

function changeSummary(metrics, hotelChanged, samePropertyHotelSwitch, activityIds, feasibilityChanged, after) {
  const parts = [];
  if (feasibilityChanged) {
    if (after?.feasible === false || after?.violations?.length) parts.push('The updated plan has conflicts');
    else if (after?.feasible === true) parts.push('The updated plan is feasible');
    else parts.push('Feasibility status has changed');
  }

  const headline = ['total', 'travel_minutes', 'fit_score'];
  for (const key of headline) {
    if (metrics[key]) parts.push(metricSummary(key, metrics[key]));
  }
  if (hotelChanged) parts.push(samePropertyHotelSwitch ? 'Hotel supplier changed' : 'Hotel offer changed');
  if (activityIds.length) parts.push(`${activityIds.length} ${activityIds.length === 1 ? 'experience' : 'experiences'} changed`);
  for (const key of Object.keys(metrics)) {
    if (!headline.includes(key) && !(key === 'budget_remaining' && metrics.total)) parts.push(metricSummary(key, metrics[key]));
  }
  return parts.length ? `${parts.slice(0, 4).join(' · ')}.` : 'No itinerary changes.';
}

export function buildRippleChangeSet(before, after, preferences = {}) {
  const changes = [];
  const metrics = {};
  const beforeActivities = activitySnapshots(before);
  const afterActivities = activitySnapshots(after);
  for (const [key, { category, positiveWhen = 'decrease' }] of Object.entries(METRICS)) {
    const change = recordChange(changes, {
      key, category, positiveWhen,
      previousValue: metricValue(before, key, beforeActivities, preferences),
      nextValue: metricValue(after, key, afterActivities, preferences),
    });
    if (change) metrics[key] = change;
  }

  const previousHotelId = before?.selection?.hotel_offer_id ?? before?.hotel?.id ?? null;
  const nextHotelId = after?.selection?.hotel_offer_id ?? after?.hotel?.id ?? null;
  const affectedHotelIds = sortedUnique([previousHotelId, nextHotelId].filter((id) => id !== null));
  const hotelStart = changes.length;
  recordChange(changes, {
    key: 'hotel:offer', category: 'hotel', previousValue: previousHotelId, nextValue: nextHotelId,
    affectedEntityIds: affectedHotelIds,
  });
  recordChange(changes, {
    key: 'hotel:room', category: 'hotel', previousValue: roomDetails(before?.hotel), nextValue: roomDetails(after?.hotel),
    affectedEntityIds: affectedHotelIds,
  });
  compareFields(changes, 'hotel', 'hotel', before?.hotel, after?.hotel, HOTEL_FIELDS, affectedHotelIds);
  const hotelChanged = changes.length > hotelStart;
  const samePropertyHotelSwitch = Boolean(
    hotelChanged
    && before?.hotel && after?.hotel
    && before.hotel.supplier !== after.hotel.supplier
    && (
      (before.hotel.canonical_id && before.hotel.canonical_id === after.hotel.canonical_id)
      || (before.hotel.canonical_name && before.hotel.canonical_name === after.hotel.canonical_name)
      || (before.hotel.name && before.hotel.name === after.hotel.name)
    ),
  );

  const activityIds = [];
  for (const id of sortedUnique([...beforeActivities.keys(), ...afterActivities.keys()])) {
    const activityStart = changes.length;
    compareActivity(changes, id, beforeActivities, afterActivities);
    if (changes.length > activityStart) activityIds.push(id);
  }

  const feasibilityStart = changes.length;
  recordChange(changes, {
    key: 'feasible', category: 'feasibility', previousValue: before?.feasible ?? null, nextValue: after?.feasible ?? null,
    severity: after?.feasible === false ? 'warning' : after?.feasible === true ? 'positive' : 'info',
  });
  const nextViolations = sortedUnique(after?.violations ?? []);
  recordChange(changes, {
    key: 'violations', category: 'feasibility', previousValue: sortedUnique(before?.violations ?? []), nextValue: nextViolations,
    severity: nextViolations.length ? 'warning' : 'positive',
  });
  const feasibilityChanged = changes.length > feasibilityStart;
  // Do not double-count Trip total and Budget left (they are one mirrored price delta; AC-19.05).
  const distinctMetricCount = Object.keys(metrics).length - (metrics.total && metrics.budget_remaining ? 1 : 0);
  return {
    changes, metrics, hotelChanged, activityIds,
    affectedCount: distinctMetricCount + Number(hotelChanged) + activityIds.length + Number(feasibilityChanged),
    summary: changeSummary(metrics, hotelChanged, samePropertyHotelSwitch, activityIds, feasibilityChanged, after),
  };
}
