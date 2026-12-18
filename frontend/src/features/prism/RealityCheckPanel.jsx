import { memo } from 'react';
import { useStore } from '../../state/store.js';
import { amount, duration } from './prismFormat.js';
import {
  acknowledgeRealityWarning,
  keepsLocks,
  prismStore,
  restoreRealityWarnings,
  selectPrismPlan,
} from './prismState.js';

const EMPTY_LIST = [];

const RealityCheckPanel = memo(function RealityCheckPanel({ plan, plans }) {
  const acknowledged = useStore(
    prismStore,
    (state) => state.acknowledgedWarnings[plan?.id] ?? EMPTY_LIST,
  );
  const rc = plan?.reality_check;
  if (!rc) return null;

  const warnings = rc.warnings ?? [];
  // Hard violations are NEVER concealable or overridable (AC-27.01, FR-27.04).
  const hardViolations = warnings.filter((w) => w.severity === 'hard_violation' || !w.overridable);
  const softWarnings = warnings.filter((w) => w.severity !== 'hard_violation' && w.overridable);
  const visibleSoft = softWarnings.filter((w) => !acknowledged.includes(w.id));
  const hiddenSoftCount = softWarnings.length - visibleSoft.length;
  const coverage = rc.data_coverage;

  return (
    <section className="prism-reality-check" aria-labelledby="prism-reality-title">
      <div className="prism-reality-head">
        <div>
          <h3 className="eyebrow" id="prism-reality-title">Experience Reality Check</h3>
          <p className="results__muted">
            {hardViolations.length > 0
              ? `${hardViolations.length} hard schedule or constraint conflict(s) require resolution.`
              : visibleSoft.length > 0
                ? `${visibleSoft.length} soft comfort ${visibleSoft.length === 1 ? 'advisory' : 'advisories'} found for this schedule.`
                : 'No schedule practicality or comfort concerns flagged for your current pace and preferences.'}
          </p>
        </div>
        <div className="prism-chip-row">
          <span className={`prism-chip ${hardViolations.length > 0 ? 'prism-chip--conflict' : visibleSoft.length > 0 ? 'prism-chip--different' : 'prism-chip--match'}`}>
            {hardViolations.length > 0 ? 'Hard conflict' : visibleSoft.length > 0 ? `${visibleSoft.length} comfort ${visibleSoft.length === 1 ? 'note' : 'notes'}` : 'Practicality clear'}
          </span>
          {coverage && (
            <span className="prism-chip prism-chip--unknown" title={coverage.weather_note}>
              Weather: {coverage.weather === 'unavailable'
                ? 'Unavailable (not fabricated)'
                : coverage.weather === 'available_simulated'
                  ? 'Simulated estimate'
                  : 'Authorized forecast'}
            </span>
          )}
        </div>
      </div>

      {hardViolations.length > 0 && (
        <div className="prism-conflict-box" role="alert">
          <p className="prism-offer-title">Hard conflicts (cannot be overridden)</p>
          <ul className="results__reasons">
            {hardViolations.map((w) => (
              <li key={w.id}>
                <strong>[{w.reason_code}]</strong> {w.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      {visibleSoft.length > 0 && (
        <ul className="prism-reality-list">
          {visibleSoft.map((w) => {
            const altMeta = w.suggested_alternative;
            const targetPlan = altMeta ? (plans ?? []).find((p) => p.id === altMeta.plan_id && p.feasible) : null;
            const canSwitch = Boolean(targetPlan && keepsLocks(targetPlan, plan));
            return (
              <li key={w.id} className="prism-reality-item">
                <div className="prism-reality-item__top">
                  <span className="prism-chip prism-chip--different">Soft warning</span>
                  <strong>{w.title}</strong>
                </div>
                <p className="attraction-details__note">{w.message}</p>
                {w.uncertainty_note && (
                  <p className="attraction-details__meta">
                    {w.uncertainty_note}
                    {w.provenance?.source && ` · Source: ${w.provenance.source}`}
                    {w.provenance?.valid_from && w.provenance?.valid_until && ` (${w.provenance.valid_from} – ${w.provenance.valid_until})`}
                    {w.provenance?.confidence != null && ` · ${Math.round(w.provenance.confidence * 100)}% confidence`}
                    {w.provenance?.is_synthetic ? ' · simulated context' : ''}
                  </p>
                )}
                {altMeta && (
                  <p className="attraction-details__meta">
                    Suggested feasible option: {altMeta.reason} ({amount(altMeta.total)} · {duration(altMeta.travel_minutes)} transit)
                  </p>
                )}
                <div className="prism-buttons" style={{ marginTop: '0.35rem' }}>
                  {canSwitch && (
                    <button
                      type="button"
                      className="btn btn--small btn--primary"
                      onClick={(event) => selectPrismPlan(targetPlan, `Switched to ${targetPlan.label} via Reality Check.`, event.currentTarget)}
                    >
                      Switch to {targetPlan.label}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn--small"
                    onClick={() => acknowledgeRealityWarning(plan.id, w.id)}
                  >
                    Acknowledge warning
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {hiddenSoftCount > 0 && (
        <div className="prism-buttons" style={{ marginTop: '0.4rem' }}>
          <span className="attraction-details__meta">
            {hiddenSoftCount} soft {hiddenSoftCount === 1 ? 'advisory' : 'advisories'} acknowledged for this schedule.
          </span>
          <button
            type="button"
            className="btn btn--small"
            onClick={() => restoreRealityWarnings(plan.id)}
          >
            Show acknowledged
          </button>
        </div>
      )}

      <details className="prism-details" style={{ marginTop: '0.5rem' }}>
        <summary>Inspect Reality Check thresholds &amp; data coverage</summary>
        <dl className="rows">
          <dt>Daily transit comfort cap</dt><dd>{rc.thresholds?.daily_travel_soft_min} min</dd>
          <dt>Single-outing transfer cap</dt><dd>{rc.thresholds?.single_outing_travel_soft_min} min</dd>
          <dt>Back-to-back buffer minimum</dt><dd>{rc.thresholds?.tight_chain_gap_min} min</dd>
          <dt>Daily walking guideline</dt><dd>{rc.thresholds?.daily_walking_soft_m?.toLocaleString('en-IN')} m</dd>
          <dt>Weather data coverage</dt><dd>{coverage?.weather_note}</dd>
          <dt>Activity requirement coverage</dt>
          <dd>
            {coverage?.activity_requirements
              ? `${coverage.activity_requirements.covered_experiences} / ${coverage.activity_requirements.total_experiences} scheduled activities`
              : 'Not available'}
          </dd>
        </dl>
      </details>
    </section>
  );
});

export default RealityCheckPanel;
