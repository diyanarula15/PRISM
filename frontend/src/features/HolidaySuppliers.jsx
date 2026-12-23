// What the holiday pays compared with every supplier selling the same ticket or room.

import { useEffect, useState } from 'react';
import { getHolidaySuppliers } from '../services/travelApi.js';
import { previewCommand } from '../state/bookingStore.js';
import { journeyHref } from '../state/journey.js';
import { formatINR, plural } from './format.js';
import './SupplierTag.css';

/** The comparison for this version of the holiday, or null until it is known. */
export function useHolidaySuppliers(pkg) {
  const [result, setResult] = useState(null);
  const { id, version } = pkg;
  useEffect(() => {
    const controller = new AbortController();
    getHolidaySuppliers(id, { signal: controller.signal })
      .then((data) => setResult(data))
      .catch(() => {}); // The holiday works without it, so a failed comparison just shows no savings.
    return () => controller.abort();
  }, [id, version]);
  return result?.version === version ? result : null;
}

/** The one-line result above the day plan. */
export default function HolidaySuppliers({ result, editable }) {
  if (!result?.items.length) return null;
  const saved = result.items.reduce((sum, item) => sum + item.saved_inr, 0);
  const switches = result.command?.additions.length ?? 0;
  return (
    <section className="holiday-suppliers" aria-label="Supplier prices">
      <p>
        <strong>{saved > 0 ? `You save ${formatINR(saved)}` : 'Prices compared'}</strong>
        {` ${saved > 0 ? 'on' : 'for'} ${plural(result.items.length, 'ticket or room', 'tickets and rooms')} sold by several suppliers${saved > 0 ? ', against the highest price' : ''}. `}
        <a className="link-button" href={journeyHref('operator')}>How suppliers are matched</a>
      </p>
      {editable && switches > 0 && (
        <button type="button" className="btn btn--small btn--primary"
          onClick={(event) => previewCommand(result.command, 'Switch to the best supplier', event.currentTarget)}>
          {`Save ${formatINR(result.saving_inr)} more`}
        </button>
      )}
    </section>
  );
}

/** The same result on one item of the day plan. */
export function EventSupplier({ item, event, editable }) {
  if (!item) return null;
  const { better, suppliers, saved_inr: saved } = item;
  const command = better && (item.command ?? {
    kind: 'ADD_ATTRACTIONS',
    additions: [{ attraction_id: event.catalog_id, date: event.start.slice(0, 10), offer_id: better.offer_id, preferred_start: event.start.slice(11, 16) }],
  });
  return (
    <div className="supplier-tag">
      {!better && <b>Best price</b>}
      <span>{suppliers} suppliers compared</span>
      {!better && saved > 0 && <em>You save {formatINR(saved)}</em>}
      {better && editable && (
        <button type="button" className="btn btn--small" aria-label={`Save ${formatINR(better.saving_inr)} on ${event.name} with ${better.supplier}`}
          onClick={(e) => previewCommand(command, `Best supplier: ${event.name}`, e.currentTarget)}>
          Save {formatINR(better.saving_inr)} with {better.supplier}
        </button>
      )}
    </div>
  );
}
