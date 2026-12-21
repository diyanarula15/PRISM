import { feature } from 'topojson-client';
import land from 'world-atlas/land-110m.json';
import { geometryPath } from '../atlas/geography.js';

// One offline coastline for the entire collection. Repeat across the date line.
const coastline = feature(land, land.objects.land).features[0].geometry;
// Keep the small Pacific islands on one side of the date line so a ring
// never draws a horizontal stripe across the entire map.
for (const polygon of coastline.coordinates) {
  for (const ring of polygon) {
    for (let i = 1; i < ring.length; i++) {
      const jump = ring[i][0] - ring[i - 1][0];
      if (Math.abs(jump) > 180) ring[i][0] -= Math.sign(jump) * 360;
    }
  }
}
const outline = geometryPath(coastline, ([longitude, latitude]) => [longitude, -latitude]);

export default function HeritageMap({ site }) {
  return (
    <svg viewBox="0 0 520 194" className="sg-art sg-map" aria-hidden="true" preserveAspectRatio="xMidYMid slice">
      <g transform={`translate(260 97) scale(6) translate(${-site.lng} ${site.lat})`}>
        <path d={outline} fillRule="evenodd" />
        {Math.abs(site.lng) > 130 && <path d={outline} transform={`translate(${site.lng > 0 ? 360 : -360} 0)`} fillRule="evenodd" />}
      </g>
      <path d="M0 97H520M260 0V194" stroke="var(--color-ink)" strokeOpacity=".32" strokeDasharray="4 5" />
      <circle cx="260" cy="97" r="28" fill="var(--color-accent)" opacity=".22" />
      <circle cx="260" cy="97" r="10" fill="var(--color-accent)" stroke="var(--color-canvas)" strokeWidth="4" />
      <rect x="15" y="14" width="125" height="28" rx="5" fill="var(--color-ink)" />
      <text x="26" y="33" fill="var(--color-canvas)" fontSize="15" fontWeight="600">Inscribed {site.year}</text>
    </svg>
  );
}
