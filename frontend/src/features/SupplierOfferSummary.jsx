import { formatDuration, formatINR } from './format.js';

export function SupplierOfferSummary({ offer, showPrice = false }) {
  return (
    <div className="visit-supplier">
      <div><strong>{offer.supplier}</strong> · {offer.name}</div>
      {showPrice && <div>{formatDuration(offer.duration_minutes)} · {formatINR(offer.price_inr)} for your party</div>}
      <div>{offer.inclusions?.length ? offer.inclusions.join(' · ') : 'Inclusions unlisted'}</div>
      <div>{offer.cancellation || 'Cancellation terms unlisted'}</div>
    </div>
  );
}
