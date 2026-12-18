/**
 * What a saved change touched, for the ripple on the itinerary page: which rows to light up, in which order
 * (nearest to the change first), and where the wave starts. Display only: prices and times are the backend's.
 */
const rowKey = (event) => `${event.kind}:${event.item_id}`;
const MAX_STEP = 12;

/** Every row in page order: [{ key, itemId, date, event }]. */
function rows(pkg) {
  return (pkg?.days ?? []).flatMap((day) =>
    (day.events ?? []).map((event) => ({ key: rowKey(event), itemId: event.item_id, date: day.date, event })));
}

const signature = ({ date, event }) => JSON.stringify([
  date, event.catalog_id, event.name, event.start, event.end, event.price_inr, event.quantity, event.display_details?.room?.name,
]);

/**
 * @param {object | null} before  the package on screen before the change, or null for a brand-new itinerary
 * @param {object} after          the saved package
 * @param {string | null} [focusItemId]  the item the traveler changed, when known
 * @returns {{ origin: { itemId?: string, date?: string } | null, steps: Record<string, number>,
 *             removedDates: string[], totalDelta: number | null } | null}  null when nothing visible changed
 */
export function itineraryChanges(before, after, focusItemId = null) {
  const now = rows(after);
  if (!now.length) return null;
  if (!before) {
    const steps = Object.fromEntries(now.map((row, index) => [row.key, Math.min(index, MAX_STEP)]));
    return { origin: null, steps, removedDates: [], totalDelta: null };
  }

  const old = new Map(rows(before).map((row) => [row.key, row]));
  const changed = now
    .map((row, index) => ({ ...row, index, was: old.get(row.key) }))
    .filter((row) => !row.was || signature(row.was) !== signature(row));
  const keep = new Set(now.map((row) => row.key));
  const removedDates = [...new Set([...old.values()].filter((row) => !keep.has(row.key)).map((row) => row.date))];
  if (!changed.length && !removedDates.length) return null;

  // The wave starts at what the traveler picked, else something new, else a swapped item, else the first moved row.
  const rank = (row) => (row.itemId === focusItemId ? 0 : !row.was ? 1 : row.was.event.catalog_id !== row.event.catalog_id ? 2 : 3);
  const start = [...changed].sort((a, b) => rank(a) - rank(b) || a.index - b.index)[0];
  const removalFirst = removedDates.length > 0 && (!start || rank(start) === 3);
  const startIndex = removalFirst ? now.findIndex((row) => row.date >= removedDates[0]) : start.index;
  const delta = after.total_inr - before.total_inr;
  return {
    origin: removalFirst ? { date: removedDates[0] } : { itemId: start.itemId },
    steps: Object.fromEntries(changed.map((row) => [row.key, Math.min(Math.abs(row.index - startIndex), MAX_STEP)])),
    removedDates: removalFirst ? removedDates : [],
    totalDelta: Number.isFinite(delta) ? delta : null,
  };
}

export const rippleStep = (ripple, event) => ripple?.steps[rowKey(event)];
