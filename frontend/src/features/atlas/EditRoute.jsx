import { useLayoutEffect, useRef } from 'react';
import { redistribute, routeActions, routeErrors } from './routeDraft.js';
import { plural } from '../format.js';
import './EditRoute.css';

const cityId = (stop) => typeof stop === 'string' ? stop : stop?.city_id;
const nightsOf = (stop) => typeof stop === 'object' ? stop.nights : undefined;

function cityName(id, options) {
  return options?.cities?.find((city) => city.city_id === id)?.name ?? id;
}

/** Local route editor. All structural choices and feasibility explanations come from routeDraft. */
export default function EditRoute({ options, draft = [], focusedCity, onFocusCity, onDraftChange,
  onUndo, onReset, disabled = false }) {
  const stops = Array.isArray(draft) ? draft : [];
  const errors = routeErrors(stops, options) ?? [];
  const actions = routeActions(stops, focusedCity, options) ?? [];
  const totalNights = stops.reduce((sum, stop) => sum + (Number(nightsOf(stop)) || 0), 0);
  const expectedNights = options?.total_nights;
  const active = stops.find((stop) => cityId(stop) === focusedCity);
  const minNights = Number(options?.min_nights_per_city) || 1;
  const remaining = expectedNights - totalNights;
  const original = new Map(options.current_city_plan.map((stop) => [stop.city_id, stop.nights]));
  const removed = options.current_city_plan.filter((old) => !stops.some((s) => s.city_id === old.city_id));
  const list = useRef(null);
  const previousOffsets = useRef(new Map());
  useLayoutEffect(() => {
    const rows = [...list.current.children];
    const offsets = new Map(rows.map((row) => [row, row.offsetTop]));
    const motion = !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    const animations = [];
    for (const row of rows) {
      const delta = previousOffsets.current.get(row) - offsets.get(row);
      if (motion && delta && row.animate) {
        animations.push(row.animate([{ transform: `translateY(${delta}px)` }, { transform: 'none' }],
          { duration: 320, easing: 'cubic-bezier(.22, 1, .36, 1)' }));
      }
    }
    previousOffsets.current = offsets;
    return () => animations.forEach((animation) => animation.cancel());
  }, [draft]);

  const setNights = (index, value) => {
    const nights = Number(value);
    if (!Number.isInteger(nights) || nights < minNights || nights > expectedNights) return;
    onDraftChange(stops.map((stop, i) => i === index ? { ...stop, nights } : stop));
  };

  return (
    <section className="atlas-edit-route" aria-labelledby="atlas-edit-route-title">
      <header className="atlas-edit-route__header">
        <div>
          <p className="eyebrow">{onReset ? 'Unsaved draft' : 'Your route'}</p>
          <h2 id="atlas-edit-route-title">Edit Route</h2>
        </div>
        <div className="atlas-draft-tools">
          <button type="button" disabled={disabled || !onUndo} onClick={onUndo}>Undo</button>
          <button type="button" disabled={disabled || !onReset} onClick={onReset}>Reset</button>
        </div>
      </header>

      <ol ref={list} className="atlas-edit-route__stops" aria-label="Draft route stops">
        {stops.map((stop, index) => {
          const id = cityId(stop);
          const name = cityName(id, options);
          const nights = nightsOf(stop);
          const previous = original.get(id);
          const first = 1 + stops.slice(0, index).reduce((sum, s) => sum + s.nights, 0);
          return (
            <li key={id} className={`atlas-edit-route__stop${id === focusedCity ? ' is-focused' : ''}`}>
              <button
                type="button"
                className="atlas-edit-route__city"
                aria-pressed={id === focusedCity}
                disabled={disabled}
                onClick={() => onFocusCity?.(id)}
              >
                <span className="atlas-edit-route__index">{index + 1}</span>
                <span>{name}<small className="atlas-stop-detail">
                  {nights === 1 ? `Night ${first}` : `Nights ${first}–${first + nights - 1}`}
                  {previous == null ? ' · Added' : previous !== nights ? ` · was ${previous}` : ''}
                </small></span>
              </button>
              <div className="atlas-edit-route__nights" aria-label={`${name} nights`}>
                <button type="button" className="btn btn--small atlas-edit-route__step" aria-label={`Decrease nights in ${name}`} disabled={disabled || Number(nights) <= minNights} onClick={() => setNights(index, Number(nights) - 1)}>−</button>
                <label>
                  <span className="atlas-sr-only">Nights in {name}</span>
                  <input type="number" min={minNights} max={expectedNights} step="1" value={nights ?? ''} disabled={disabled}
                    onFocus={(event) => event.target.select()} onChange={(event) => setNights(index, event.target.value)} />
                </label>
                <button type="button" className="btn btn--small atlas-edit-route__step" aria-label={`Increase nights in ${name}`} disabled={disabled || nights >= expectedNights} onClick={() => setNights(index, Number(nights) + 1)}>+</button>
              </div>
            </li>
          );
        })}
      </ol>

      <div>
        {removed.length > 0 && <p className="atlas-stop-detail">Removed · {removed.map((s) => cityName(s.city_id, options)).join(', ')}</p>}
        <p className="atlas-edit-route__total" aria-live="polite">
          Total nights <strong>{totalNights}/{expectedNights ?? '-'}</strong>
        </p>
        <div className="atlas-night-track" aria-hidden="true">
          {stops.map((stop) => <span key={stop.city_id} className={stop.city_id === focusedCity ? 'is-active' : ''}
            style={{ flexGrow: stop.nights }} />)}
          {remaining > 0 && <span className="is-empty" style={{ flexGrow: remaining }} />}
        </div>
        {remaining !== 0 && <button type="button" className="atlas-balance" disabled={disabled}
          onClick={() => onDraftChange(redistribute(stops, options))}>
          {remaining > 0 ? 'Assign' : 'Remove'} {plural(Math.abs(remaining), 'night')} automatically
        </button>}
      </div>

      {errors.length > 0 && (
        <ul className="atlas-edit-route__errors" aria-label="Route issues">
          {errors.map((error, index) => <li key={`${error}-${index}`}>{error}</li>)}
        </ul>
      )}

      <div className="atlas-edit-route__focus" aria-live="polite">
        <strong>{focusedCity ? cityName(focusedCity, options) : 'Choose a city'}</strong>
        <span>{active ? `Current stop · ${plural(nightsOf(active), 'night')}`
          : focusedCity ? 'Not in holiday' : 'Select a pin or stop to add, swap or move cities.'}</span>
      </div>
      {actions.length > 0 && (
        <ul className="atlas-edit-route__actions" aria-label="Route actions">
          {actions.map((action) => (
            <li key={action.id}>
              <button
                type="button"
                className="btn btn--small"
                aria-label={action.label}
                disabled={disabled || !action.route}
                title={action.reason || undefined}
                onClick={() => {
                  if (!action.route) return;
                  onDraftChange(action.route);
                  const replacement = action.route.find((s) => !stops.some((old) => old.city_id === s.city_id));
                  if (replacement) onFocusCity?.(replacement.city_id);
                }}
              >
                {action.label}
                {action.route && <small>{action.route.map((s) => `${cityName(s.city_id, options)} · ${plural(s.nights, 'night')}`).join(' → ')}</small>}
              </button>
              {action.reason && <span className="atlas-edit-route__reason">{action.reason}</span>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
