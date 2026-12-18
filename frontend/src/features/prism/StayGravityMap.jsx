import { useMemo, useState } from 'react';

const BAND_LABEL = {
  easy: 'Easy (≤20m)',
  moderate: 'Moderate (21–40m)',
  distant: 'Distant (>40m)',
  unknown: 'Unknown route',
};

const BAND_CHIP_CLASS = {
  easy: 'prism-chip--match',
  moderate: 'prism-chip--warn',
  distant: 'prism-chip--different',
  unknown: 'prism-chip--warn',
};

const DAY_COLORS = ['#1d4ed8', '#0f766e', '#b45309', '#7c3aed', '#be123c', '#0369a1', '#4d7c0f'];

function dayColor(day) {
  const idx = Math.max(0, (Number(day) || 1) - 1) % DAY_COLORS.length;
  return DAY_COLORS[idx];
}

function formatClock(minutes) {
  if (!Number.isFinite(minutes)) return '—';
  const h = String(Math.floor(minutes / 60)).padStart(2, '0');
  const m = String(minutes % 60).padStart(2, '0');
  return `${h}:${m}`;
}

function projectPins(hotelPin, activities) {
  const pts = [];
  if (hotelPin && Number.isFinite(hotelPin.lat) && Number.isFinite(hotelPin.lng)) {
    pts.push({ id: '__hotel__', lat: hotelPin.lat, lng: hotelPin.lng });
  }
  for (const act of activities) {
    if (Number.isFinite(act.lat) && Number.isFinite(act.lng)) {
      pts.push({ id: act.offer_id, lat: act.lat, lng: act.lng });
    }
  }
  if (!pts.length) return { coords: new Map(), hasGeo: false };

  const refLat = hotelPin && Number.isFinite(hotelPin.lat) ? hotelPin.lat : pts[0].lat;
  const refLng = hotelPin && Number.isFinite(hotelPin.lng) ? hotelPin.lng : pts[0].lng;
  const cosLat = Math.max(0.2, Math.cos((refLat * Math.PI) / 180));

  // Center the map projection around the hotel so Stay Gravity rings are centered accurately
  let maxDx = 0.01;
  let maxDy = 0.01;
  const raw = pts.map((p) => {
    const dx = (p.lng - refLng) * cosLat;
    const dy = -(p.lat - refLat); // north is up
    maxDx = Math.max(maxDx, Math.abs(dx));
    maxDy = Math.max(maxDy, Math.abs(dy));
    return { ...p, dx, dy };
  });

  const cx = 230;
  const cy = 128;
  const scale = Math.min(175 / maxDx, 94 / maxDy);
  const coords = new Map();
  for (const p of raw) {
    coords.set(p.id, {
      x: Math.round((cx + p.dx * scale) * 10) / 10,
      y: Math.round((cy + p.dy * scale) * 10) / 10,
    });
  }
  return { coords, hasGeo: true, cx, cy };
}

export default function StayGravityMap({ gravity, planLabel }) {
  const [selectedDay, setSelectedDay] = useState('all');

  const activities = gravity?.activity_reachability ?? [];
  const dailyLegs = gravity?.daily_legs ?? [];
  const hotelPin = gravity?.hotel_pin ?? null;

  const days = useMemo(() => {
    const set = new Set();
    for (const act of activities) {
      if (Number.isInteger(act.day)) set.add(act.day);
    }
    for (const leg of dailyLegs) {
      if (Number.isInteger(leg.day)) set.add(leg.day);
    }
    return [...set].sort((a, b) => a - b);
  }, [activities, dailyLegs]);

  const visibleActivities = useMemo(
    () => (selectedDay === 'all' ? activities : activities.filter((a) => String(a.day) === String(selectedDay))),
    [activities, selectedDay],
  );

  const visibleLegs = useMemo(
    () => (selectedDay === 'all' ? dailyLegs : dailyLegs.filter((l) => String(l.day) === String(selectedDay))),
    [dailyLegs, selectedDay],
  );

  const projection = useMemo(() => projectPins(hotelPin, activities), [hotelPin, activities]);
  const hotelPoint = projection.coords.get('__hotel__') ?? { x: 230, y: 128 };

  if (!gravity) return null;

  const unknownCount = gravity.unknown_count ?? 0;

  return (
    <div className="prism-gravity-map" aria-label="Stay Gravity accessibility and itinerary route map">
      <div className="prism-chip-row" style={{ marginBottom: '0.5rem' }}>
        <span className="prism-chip prism-chip--match">Easy (≤20m): {gravity.easy_count ?? 0}</span>
        <span className="prism-chip prism-chip--warn">Moderate (21–40m): {gravity.moderate_count ?? 0}</span>
        <span className="prism-chip prism-chip--different">Distant (&gt;40m): {gravity.distant_count ?? 0}</span>
        {unknownCount > 0 && (
          <span className="prism-chip prism-chip--warn">Unknown route: {unknownCount}</span>
        )}
        {gravity.timezone && (
          <span className="prism-chip">Local TZ: {gravity.timezone}</span>
        )}
      </div>

      {gravity.unknown_route_warning && (
        <p className="prism-error" role="status" style={{ marginBottom: '0.5rem' }}>
          {gravity.unknown_route_warning}
        </p>
      )}

      {days.length > 0 && (
        <div className="prism-buttons" role="group" aria-label="Filter route map by day" style={{ marginBottom: '0.5rem' }}>
          <button
            type="button"
            className={`btn btn--small${selectedDay === 'all' ? ' btn--primary' : ''}`}
            onClick={() => setSelectedDay('all')}
          >
            All days ({activities.length})
          </button>
          {days.map((d) => (
            <button
              key={d}
              type="button"
              className={`btn btn--small${String(selectedDay) === String(d) ? ' btn--primary' : ''}`}
              onClick={() => setSelectedDay(String(d))}
            >
              Day {d}
            </button>
          ))}
        </div>
      )}

      {projection.hasGeo && (
        <div className="prism-gravity-svg-wrap">
          <svg
            viewBox="0 0 460 256"
            className="prism-gravity-svg"
            role="img"
            aria-label={`Stay Gravity accessibility and route map for ${hotelPin?.name || planLabel || 'selected hotel'}`}
          >
            <defs>
              <marker id="prism-leg-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto">
                <path d="M 0 1 L 7 4 L 0 7 z" fill="currentColor" opacity="0.65" />
              </marker>
            </defs>

            {/* Concentric Stay Gravity accessibility zone rings centered on hotel */}
            <circle cx={hotelPoint.x} cy={hotelPoint.y} r="102" fill="rgba(180,83,9,0.04)" stroke="rgba(180,83,9,0.22)" strokeDasharray="4 4" />
            <circle cx={hotelPoint.x} cy={hotelPoint.y} r="66" fill="rgba(217,119,6,0.06)" stroke="rgba(217,119,6,0.28)" strokeDasharray="3 3" />
            <circle cx={hotelPoint.x} cy={hotelPoint.y} r="34" fill="rgba(15,118,110,0.09)" stroke="rgba(15,118,110,0.35)" />

            <text x={hotelPoint.x + 36} y={hotelPoint.y - 24} fontSize="8.5" fill="currentColor" opacity="0.58">Easy zone</text>
            <text x={hotelPoint.x + 68} y={hotelPoint.y - 50} fontSize="8.5" fill="currentColor" opacity="0.52">Moderate</text>

            {/* Directed itinerary route legs aligned to active schedule (FR-20.03, AC-20.03) */}
            {visibleLegs.map((leg) => {
              const fromPt = leg.leg_kind === 'hotel_to_activity'
                ? hotelPoint
                : projection.coords.get(
                    activities.find((a) => a.name === leg.from_label)?.offer_id,
                  );
              const toPt = leg.leg_kind === 'activity_to_hotel'
                ? hotelPoint
                : projection.coords.get(
                    activities.find((a) => a.name === leg.to_label)?.offer_id,
                  );
              if (!fromPt || !toPt || leg.is_missing_route) return null;
              const stroke = dayColor(leg.day);
              return (
                <line
                  key={`leg-${leg.day}-${leg.leg_index}`}
                  x1={fromPt.x}
                  y1={fromPt.y}
                  x2={toPt.x}
                  y2={toPt.y}
                  stroke={stroke}
                  strokeWidth={leg.leg_kind === 'activity_to_hotel' ? '1.3' : '2'}
                  strokeDasharray={leg.included_in_offer ? '5 3' : leg.leg_kind === 'activity_to_hotel' ? '2 3' : undefined}
                  opacity={leg.leg_kind === 'activity_to_hotel' ? '0.45' : '0.85'}
                  markerEnd="url(#prism-leg-arrow)"
                />
              );
            })}

            {/* Activity pins */}
            {visibleActivities.map((act, idx) => {
              const pt = projection.coords.get(act.offer_id);
              if (!pt) return null;
              const fill = dayColor(act.day);
              const shortLabel = act.name.length > 22 ? `${act.name.slice(0, 21)}…` : act.name;
              return (
                <g key={act.offer_id}>
                  <circle cx={pt.x} cy={pt.y} r="10" fill={fill} stroke="#fff" strokeWidth="1.8" />
                  <text x={pt.x} y={pt.y + 3.5} textAnchor="middle" fontSize="8.5" fontWeight="700" fill="#fff">
                    D{act.day ?? idx + 1}
                  </text>
                  <text x={pt.x} y={pt.y + 20} textAnchor="middle" fontSize="8.5" fill="currentColor" opacity="0.88">
                    {shortLabel} ({act.one_way_minutes != null ? `${act.one_way_minutes}m` : 'unknown'})
                  </text>
                </g>
              );
            })}

            {/* Hotel anchor pin */}
            {hotelPin && (
              <g>
                <rect x={hotelPoint.x - 13} y={hotelPoint.y - 13} width="26" height="26" rx="7" fill="var(--ink, #171717)" stroke="#fff" strokeWidth="2" />
                <text x={hotelPoint.x} y={hotelPoint.y + 3.5} textAnchor="middle" fontSize="9.5" fontWeight="700" fill="#fff">
                  STAY
                </text>
                <text x={hotelPoint.x} y={hotelPoint.y - 18} textAnchor="middle" fontSize="9.5" fontWeight="600" fill="currentColor">
                  {hotelPin.name.length > 28 ? `${hotelPin.name.slice(0, 27)}…` : hotelPin.name}
                </text>
              </g>
            )}
          </svg>
        </div>
      )}

      {/* Per-activity reachability breakdown (FR-13.02, AC-13.03) */}
      {visibleActivities.length > 0 && (
        <ul className="prism-reachability-list">
          {visibleActivities.map((act) => (
            <li key={act.offer_id} className="prism-reachability-row">
              <div>
                <strong>{act.name}</strong>
                <div className="attraction-details__meta">
                  {act.day ? `Day ${act.day} (${formatClock(act.start_minute)}–${formatClock(act.end_minute)})` : 'Unscheduled'}
                  {' · '}
                  {act.is_missing_route
                    ? 'Route unknown (coordinates missing — not 0 min)'
                    : `${act.one_way_minutes} min one-way · ${act.distance_km} km (${act.route_source === 'stored_route_matrix' ? 'stored matrix' : 'estimated road'})`}
                  {act.transfers_included ? ' · Transfers included' : ''}
                </div>
              </div>
              <span className={`prism-chip ${BAND_CHIP_CLASS[act.accessibility_band] || ''}`}>
                {BAND_LABEL[act.accessibility_band] || act.accessibility_band}
              </span>
            </li>
          ))}
        </ul>
      )}

      {/* Directed leg list for schedule verification (FR-20.03, AC-20.02) */}
      {visibleLegs.length > 0 && (
        <details className="prism-details" style={{ marginTop: '0.5rem' }}>
          <summary>Directed route legs ({visibleLegs.length})</summary>
          <ul className="results__reasons">
            {visibleLegs.map((leg) => (
              <li key={`leg-row-${leg.day}-${leg.leg_index}`}>
                <strong>Day {leg.day} · Leg {leg.leg_index}:</strong> {leg.from_label} → {leg.to_label} —{' '}
                {leg.is_missing_route
                  ? 'Unknown travel time (missing route)'
                  : `${leg.duration_minutes} min`}
                {leg.included_in_offer
                  ? ' · Included in offer (₹0 extra)'
                  : Number.isFinite(leg.estimated_cost_inr)
                    ? ` · est. ₹${leg.estimated_cost_inr.toLocaleString('en-IN')}`
                    : ''}
              </li>
            ))}
          </ul>
        </details>
      )}

      <p className="attraction-details__meta" style={{ marginTop: '0.45rem' }}>
        {gravity.estimation_disclaimer || 'Commute durations are estimated from stored route matrices or coordinates, not live traffic.'}
      </p>
    </div>
  );
}
