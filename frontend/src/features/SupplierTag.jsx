import { formatINR } from './format.js';
import './SupplierTag.css';

/** "Best pick · 3 suppliers compared · Save ₹290". The same tag on tours, hotels and holiday items. */
export default function SupplierTag({ best = false, suppliers, saving = 0, upTo = false }) {
  if (!best && !(suppliers > 1)) return null;
  return (
    <span className="supplier-tag">
      {best && <b>Best pick</b>}
      {suppliers > 1 && <span>{suppliers} suppliers compared</span>}
      {saving > 0 && <em>Save {upTo && 'up to '}{formatINR(saving)}</em>}
    </span>
  );
}
