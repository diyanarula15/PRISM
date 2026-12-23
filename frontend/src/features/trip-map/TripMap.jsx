// A small 3D line map of the trip beside its title. Pins glide when the plan changes.
// It repeats what the day plan says, so it is hidden from screen readers.

import { useMemo, useRef } from 'react';
import countries from '../atlas/data/countries.json';
import { showInItinerary } from '../../state/bookingStore.js';
import { plural } from '../format.js';
import singapore from './singapore.json';
import { layoutTrip, tripPins } from './tripMap.js';
import './TripMap.css';

const W = 460;
const H = 340;
const LAYERS = [1, 2, 3, 4, 5, 6];

export default function TripMap({ pkg }) {
  const ref = useRef(null);
  const map = useMemo(() => {
    const pins = tripPins(pkg.days);
    const land = pkg.country === 'Singapore' ? singapore : countries.features.find((f) => f.properties.name === pkg.country)?.geometry;
    return land && pins.length ? layoutTrip(land, pins, W, H) : null;
  }, [pkg.days, pkg.country]);
  if (!map) return null;

  const tilt = (event) => {
    const box = ref.current.getBoundingClientRect();
    ref.current.style.setProperty('--turn', `${-12 + ((event.clientX - box.left) / box.width - 0.5) * 26}deg`);
    ref.current.style.setProperty('--tilt', `${52 - ((event.clientY - box.top) / box.height - 0.5) * 14}deg`);
  };
  const rest = () => ['--turn', '--tilt'].forEach((name) => ref.current.style.removeProperty(name));
  const visits = map.pins.filter((pin) => !pin.hotel).length;
  const outline = <svg viewBox={`0 0 ${W} ${H}`}><path d={map.land} /></svg>;
  return (
    <div className="trip-map" ref={ref} aria-hidden="true" onPointerMove={tilt} onPointerLeave={rest}>
      <div className="trip-map__plane" style={{ width: W, height: H }}>
        <div className="trip-map__shadow">{outline}</div>
        {LAYERS.map((n) => <div key={n} className="trip-map__layer" style={{ '--z': n }}>{outline}</div>)}
        <div className="trip-map__top">
          <svg viewBox={`0 0 ${W} ${H}`}>
            <defs>
              <pattern id="trip-map-lines" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(38)"><path d="M0 0V7" /></pattern>
            </defs>
            <path className="trip-map__land" d={map.land} />
            <path className="trip-map__hatch" d={map.land} fill="url(#trip-map-lines)" />
            <path className="trip-map__route" d={map.route} key={map.route} pathLength="1" />
          </svg>
        </div>
        {map.pins.map((pin) => (
          <button key={pin.id} type="button" tabIndex={-1} className={`trip-map__pin${pin.hotel ? ' trip-map__pin--hotel' : ''}`}
            style={{ left: pin.x, top: pin.y }} onClick={() => showInItinerary(pin.id, 'Here is')}>
            <span className="trip-map__stand">
              <span className="trip-map__name">{pin.name}</span>
              <span className="trip-map__head">{pin.hotel ? <svg viewBox="0 0 16 16"><path d="M2 12V4m0 6h12v2M14 10V8a2 2 0 0 0-2-2H7v4" /></svg> : pin.day}</span>
            </span>
          </button>
        ))}
      </div>
      <p className="trip-map__caption">{plural(visits, 'stop')} · numbers are days</p>
    </div>
  );
}
