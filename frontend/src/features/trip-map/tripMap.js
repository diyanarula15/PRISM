import { createProjection } from '../atlas/geography.js';

/** Every place of the holiday that gets a pin: one per stay and visit, in plan order. */
export function tripPins(days) {
  const pins = [];
  const cityStay = new Map();
  days.forEach((day) => day.events.forEach((event) => {
    if (event.kind !== 'CHECK_IN' && event.kind !== 'ATTRACTION') return;
    const { lat, lng } = event.display_details ?? {};
    const hotel = event.kind === 'CHECK_IN';
    // A supplier tour may not say where it is, so it is drawn beside that city's hotel.
    const at = Number.isFinite(lat) && Number.isFinite(lng) ? [lng, lat] : cityStay.get(day.city);
    if (!at) return;
    if (hotel) cityStay.set(day.city, at);
    pins.push({ id: event.item_id, hotel, name: event.name, date: day.date, day: day.day_number, city: day.city, at });
  }));
  return pins;
}

/** Only the islands near the trip, so Tokyo and Osaka are not drawn on a map that reaches Okinawa. */
export function nearbyLand(geometry, pins, margin = 1.2) {
  const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
  const box = (points) => points.reduce(([w, s, e, n], [x, y]) => [Math.min(w, x), Math.min(s, y), Math.max(e, x), Math.max(n, y)],
    [Infinity, Infinity, -Infinity, -Infinity]);
  const [w, s, e, n] = box(pins.map((pin) => pin.at));
  const near = polygons.filter(([ring]) => {
    const [west, south, east, north] = box(ring);
    return west <= e + margin && east >= w - margin && south <= n + margin && north >= s - margin;
  });
  return { type: 'MultiPolygon', coordinates: near.length ? near : polygons };
}

/** Push crowded pins apart. The map is a sketch, so a readable pin beats an exact one. */
export function spread(points, gap, width, height, edge = 14) {
  const placed = points.map(([x, y], i) => [x + Math.cos(i * 2.4), y + Math.sin(i * 2.4)]);
  for (let round = 0; round < 80; round += 1) {
    for (let i = 0; i < placed.length; i += 1) {
      for (let j = i + 1; j < placed.length; j += 1) {
        const dx = placed[j][0] - placed[i][0];
        const dy = placed[j][1] - placed[i][1];
        const distance = Math.hypot(dx, dy) || 0.01;
        if (distance >= gap) continue;
        const push = (gap - distance) / 2 / distance;
        placed[i][0] -= dx * push; placed[i][1] -= dy * push;
        placed[j][0] += dx * push; placed[j][1] += dy * push;
      }
    }
    placed.forEach((p) => {
      p[0] = Math.max(edge, Math.min(width - edge, p[0]));
      p[1] = Math.max(edge, Math.min(height - edge, p[1]));
    });
  }
  return placed;
}

/** A closed curve through the midpoints of the outline, so a coarse coast still reads as a coast. */
export function smoothPath(geometry, project) {
  const mid = ([ax, ay], [bx, by]) => [(ax + bx) / 2, (ay + by) / 2];
  const text = ([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`;
  return geometry.coordinates.map(([ring]) => {
    const points = ring.slice(0, -1).map(project);
    return points.reduce((path, point, i) => `${path} Q${text(point)} ${text(mid(point, points[(i + 1) % points.length]))}`,
      `M${text(mid(points.at(-1), points[0]))}`) + 'Z';
  }).join(' ');
}

/** The route in visit order, bowed a little so it reads as a trip and not as a polygon. */
export function routePath(points) {
  return points.reduce((path, [x, y], i) => {
    if (!i) return `M${x.toFixed(1)},${y.toFixed(1)}`;
    const [px, py] = points[i - 1];
    return `${path} Q${((px + x) / 2 + (y - py) * 0.18).toFixed(1)},${((py + y) / 2 - (x - px) * 0.18).toFixed(1)} ${x.toFixed(1)},${y.toFixed(1)}`;
  }, '');
}

/** Land, route and pin positions in one flat plane, which the stylesheet then tilts. */
export function layoutTrip(geometry, pins, width, height) {
  const land = nearbyLand(geometry, pins);
  const project = createProjection(land, width, height, 22);
  const placed = spread(pins.map((pin) => project(pin.at)), 34, width, height);
  return { land: smoothPath(land, project), route: routePath(placed), pins: pins.map((pin, i) => ({ ...pin, x: placed[i][0], y: placed[i][1] })) };
}
