// Top navigation: every button opens a real feature. Overlays are tracked in the store (`panel`),
// so other parts of the page (e.g. "View saved trips" after saving) can open the same ones.
// Flexible dates live next to the request form ("Explore flexible dates"), not here.

import { useStore } from '../state/store.js';
import { bookingStore, closePanel, openPanel } from '../state/bookingStore.js';
import ReservationLookup from './reservations/ReservationLookup.jsx';
import SavedTrips from './saved-trips/SavedTrips.jsx';

export default function NavActions() {
  const panel = useStore(bookingStore, (s) => s.panel);

  return (
    <div className="nav-actions">
      {panel === 'lookup' && <ReservationLookup onClose={closePanel} />}
      {panel === 'saved' && <SavedTrips onClose={closePanel} />}
      <div className="nav-actions__links">
        <button type="button" className="nav-actions__link" onClick={() => openPanel('saved')}>
          Saved trips
        </button>
        <button type="button" className="nav-actions__link" onClick={() => openPanel('lookup')}>
          Find booking
        </button>
      </div>
    </div>
  );
}
