import { useEffect, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { formatSignedINR, plural } from '../format.js';
import { amount, metricRows, MISSING } from './prismFormat.js';
import './RippleMotion.css';

const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';
const WAVE_LIFETIME = 1600; // the CSS wave: 1200ms + the last ring's 320ms delay
const METRIC_DURATION = 640;

function subscribeToMotionPreference(callback) {
  const preference = window.matchMedia?.(REDUCED_MOTION);
  if (preference?.addEventListener) {
    preference.addEventListener('change', callback);
    return () => preference.removeEventListener('change', callback);
  }
  preference?.addListener?.(callback);
  return () => preference?.removeListener?.(callback);
}

function motionIsReduced() {
  return window.matchMedia?.(REDUCED_MOTION)?.matches === true;
}

// The animation components are keyed by run. Once reduced motion settles a
// run, changing the preference again only affects subsequent runs.
function useMotionAllowed() {
  const reduced = useSyncExternalStore(subscribeToMotionPreference, motionIsReduced, () => true);
  const [stopped, setStopped] = useState(reduced);
  if (reduced && !stopped) setStopped(true);
  return !reduced && !stopped;
}

function ExpandingRings({ x, y }) {
  const animate = useMotionAllowed();
  const [visible, setVisible] = useState(true);

  useEffect(() => {
    if (!animate) return;
    const timer = window.setTimeout(() => setVisible(false), WAVE_LIFETIME);
    return () => window.clearTimeout(timer);
  }, [animate]);

  if (!animate || !visible) return null;
  const diameter = Math.ceil(2 * Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y)));
  return createPortal(
    <div className="prism-ripple-wave" aria-hidden="true" style={{ pointerEvents: 'none' }}>
      <div className="prism-ripple-wave__origin" style={{ left: x, top: y, '--prism-wave-size': `${diameter}px` }}>
        <span /><span /><span />
      </div>
    </div>,
    document.body,
  );
}

export function RippleWave({ origin, runId }) {
  const { x, y } = origin ?? {};
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  return <ExpandingRings key={`${runId}:${x}:${y}`} x={x} y={y} />;
}

function MetricTween({ from, to, format, delay }) {
  const animate = useMotionAllowed();
  const [value, setValue] = useState(from);

  useEffect(() => {
    if (!animate) return;
    const integral = Number.isInteger(from) && Number.isInteger(to);
    const start = window.performance.now() + delay;
    let cancelled = false;

    function tick(now) {
      if (cancelled) return;
      const progress = Math.max(0, (now - start) / METRIC_DURATION);
      if (progress >= 1) {
        setValue(to);
        return;
      }

      const eased = 1 - (1 - progress) ** 3;
      const next = from * (1 - eased) + to * eased;
      setValue(integral ? Math.round(next) : next);
      frame = window.requestAnimationFrame(tick);
    }

    let frame = window.requestAnimationFrame(tick);
    return () => {
      cancelled = true;
      window.cancelAnimationFrame(frame);
    };
  }, [animate, from, to, delay]);

  return <span className="prism-animated-metric">{format(animate ? value : to)}</span>;
}

export function AnimatedMetric({ from, to, format, runId, animate = true, delay = 0 }) {
  if (!Number.isFinite(to)) return <span className="prism-animated-metric">{MISSING}</span>;
  if (!animate || !Number.isFinite(from) || from === to) {
    return <span className="prism-animated-metric">{format(to)}</span>;
  }

  const startDelay = Number.isFinite(delay) ? Math.min(Math.max(0, delay), 1000) : 0;
  return (
    <MetricTween
      key={`${runId}:${from}:${to}:${startDelay}`}
      from={from}
      to={to}
      format={format}
      delay={startDelay}
    />
  );
}

const impactRows = [
  ...metricRows.filter(([key]) => key === 'total'),
  ...metricRows.filter(([key]) => key !== 'total'),
  ['budget_remaining', 'Budget left', amount, formatSignedINR],
  ['mandatory_fees', 'Mandatory fees', amount, formatSignedINR],
];

const directionLabels = {
  total: ['Higher cost', 'Lower cost'],
  accommodation: ['Higher cost', 'Lower cost'],
  activities: ['Higher cost', 'Lower cost'],
  transport: ['Higher cost', 'Lower cost'],
  travel_minutes: ['Longer travel', 'Shorter travel'],
  fit_score: ['Higher fit', 'Lower fit'],
  budget_remaining: ['More budget left', 'Less budget left'],
  mandatory_fees: ['Higher fees', 'Lower fees'],
};

function MetricTile({ row, change, runId, animate, delay }) {
  const [key, label, format, signed] = row;
  const { previousValue, nextValue, delta, direction, severity } = change;
  const [higher, lower] = directionLabels[key];
  const directionLabel = direction === 'increase' ? higher : direction === 'decrease' ? lower
    : Number.isFinite(nextValue) ? 'Value now available' : 'Value unavailable';

  return (
    <li className="prism-impact__tile" data-severity={severity} data-animate={animate}
      style={animate ? { '--prism-impact-delay': `${150 + delay}ms` } : undefined}>
      <h4 className="prism-impact__label">{label}</h4>
      <p className="prism-impact__values">
        <span className="prism-impact__previous">
          <span className="prism-impact__spoken">Before </span>{format(previousValue)}
        </span>
        <span aria-hidden="true">→</span>
        <span className="prism-impact__updated">
          <span className="prism-impact__spoken">After </span>
          <AnimatedMetric from={previousValue} to={nextValue} format={format} runId={runId} animate={animate} delay={delay} />
        </span>
      </p>
      <p className="prism-impact__delta">
        <strong>
          <span aria-hidden="true">{direction === 'increase' ? '↑ ' : direction === 'decrease' ? '↓ ' : ''}</span>
          <span className="prism-impact__spoken">Change </span>
          <span>{Number.isFinite(delta) ? signed(delta) : MISSING}</span>
        </strong>
        <span>{directionLabel}</span>
      </p>
    </li>
  );
}

export function RippleImpact({ before, after, changes, origin, runId }) {
  const { metrics, affectedCount, summary } = changes;
  const rows = impactRows.filter(([key]) => metrics[key]);
  const violations = [...new Set(after?.violations ?? [])];
  const animate = affectedCount > 0 && after?.feasible === true;
  const feasibility = after?.feasible === false ? 'The proposed trip is infeasible.'
    : after?.feasible === true
      ? before?.feasible === false ? 'This change makes the trip feasible.' : 'This change keeps the trip feasible.'
      : 'Trip feasibility not provided';

  return (
    <section className="prism-impact" aria-label="Trip impact">
      {animate && <RippleWave origin={origin} runId={runId} />}
      <div className="prism-impact__summary" role="status">
        <strong>{plural(affectedCount, 'part')} affected</strong>
        <p>{summary}</p>
      </div>
      {rows.length > 0 && (
        <ul className="prism-impact__metrics">
          {rows.map((row, index) => (
            <MetricTile key={row[0]} row={row} change={metrics[row[0]]} runId={runId} animate={animate} delay={index * 45} />
          ))}
        </ul>
      )}
      <div className="prism-impact__feasibility" data-warning={after?.feasible === false || violations.length > 0}>
        <p>{feasibility}</p>
        {violations.length > 0 && (
          <ul className="results__reasons">
            {violations.map((violation) => <li key={violation}>{violation}</li>)}
          </ul>
        )}
      </div>
    </section>
  );
}
