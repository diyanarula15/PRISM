/** Sends a wave out from the part of the itinerary that just changed, once the page has scrolled to it. */
import { useEffect, useState } from 'react';
import { useStore } from '../state/store.js';
import { bookingStore, startItineraryRipple } from '../state/bookingStore.js';
import { RippleWave } from './prism/RippleMotion.jsx';

const STILL_FRAMES = 6;
const MAX_WAIT_MS = 1400;

function originElement(origin) {
  const find = (attr, value) => document.querySelector(`#holiday [${attr}="${CSS.escape(value)}"]`);
  return (origin?.itemId && find('data-item-id', origin.itemId))
    || (origin?.date && find('data-day-date', origin.date))
    || document.getElementById('results-title');
}

export default function ItineraryRipple() {
  const ripple = useStore(bookingStore, (s) => s.itineraryRipple);
  const [wave, setWave] = useState(null);
  const id = ripple?.id ?? null;

  useEffect(() => {
    if (id == null) return undefined;
    const el = originElement(ripple.origin);
    if (!el) return undefined;
    const box = el.getBoundingClientRect();
    if (ripple.origin && (box.top < 0 || box.bottom > window.innerHeight)) {
      const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
      el.scrollIntoView?.({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
    }
    // Wait until the row is on screen and the page has stopped scrolling, so the wave starts where the change is.
    const began = performance.now();
    const centre = () => {
      const { left, top, width, height } = el.getBoundingClientRect();
      return { x: left + width / 2, y: top + Math.min(height, 120) / 2 };
    };
    const onScreen = ({ y }) => !ripple.origin || (y >= 0 && y <= window.innerHeight);
    let lastY = null;
    let still = 0;
    let frame = requestAnimationFrame(function settle(now) {
      let at = centre();
      still = lastY !== null && Math.abs(at.y - lastY) < 1 ? still + 1 : 0;
      lastY = at.y;
      if ((still < STILL_FRAMES || !onScreen(at)) && now - began < MAX_WAIT_MS) {
        frame = requestAnimationFrame(settle);
        return;
      }
      if (!onScreen(at)) { // another scroll got in the way: go straight there
        el.scrollIntoView?.({ behavior: 'instant', block: 'center' });
        at = centre();
      }
      setWave({ id, origin: { x: at.x, y: Math.min(Math.max(at.y, 0), window.innerHeight) } });
      startItineraryRipple(id);
    });
    return () => cancelAnimationFrame(frame);
  }, [id]);

  return wave && wave.id === id ? <RippleWave origin={wave.origin} runId={id} /> : null;
}
