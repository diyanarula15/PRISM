import { useEffect, useId, useLayoutEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { useStore } from '../../state/store.js';
import DateField from '../DateField.jsx';
import { humanize, plural } from '../format.js';
import { amount, duration, fit, MISSING, signedAmount, signedDuration, signedFit } from './prismFormat.js';
import {
  applyWhatIfRelaxation,
  commitWhatIfScenario,
  discardWhatIfSimulator,
  prismStore,
  runWhatIfSimulation,
  selectWhatIfScenarioPlan,
  updateWhatIfDraft,
} from './prismState.js';
import '../AttractionDetails.css';

const paces = ['relaxed', 'balanced', 'active'];

function useModalFocus(dialog, close, opener, fallback) {
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const node = dialog.current;

    function onKeyDown(event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
      }
      if (event.key !== 'Tab' || !node) return;
      const controls = [...node.querySelectorAll(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), a[href], summary, [tabindex="0"]',
      )].filter((el) => !el.closest('[hidden]') && (!el.closest('details:not([open])') || el.matches('summary')));
      const first = controls[0];
      const last = controls.at(-1);
      const active = document.activeElement;
      if (!controls.includes(active) || (event.shiftKey ? active === first : active === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    }

    function onFocus(event) {
      if (node && !node.contains(event.target)) node.focus({ preventScroll: true });
    }

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('focusin', onFocus);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('focusin', onFocus);
      document.body.style.overflow = previousOverflow;
      (opener?.isConnected ? opener : fallback?.current)?.focus?.({ preventScroll: true });
    };
  }, [dialog, close, opener, fallback]);
}

function MetricRow({ label, beforeVal, afterVal, deltaVal, format, signed }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td>{format(beforeVal)}</td>
      <td>{format(afterVal)}</td>
      <td>{signed(deltaVal)}</td>
    </tr>
  );
}

export default function WhatIfModal({ opener, fallback }) {
  const whatIf = useStore(prismStore, (state) => state.whatIf);
  const availableDestinations = useStore(prismStore, (state) => state.availableDestinations);
  const supportedDateRange = useStore(prismStore, (state) => state.supportedDateRange);
  const dialog = useRef(null);
  const heading = useRef(null);
  const titleId = useId();

  useModalFocus(dialog, discardWhatIfSimulator, opener, fallback);
  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);

  if (!whatIf.open || !whatIf.draft) return null;

  const { draft, data, status, error, selectedScenarioPlanId, applying, applyError } = whatIf;
  const loading = status === 'loading';
  const scenarioPlans = data?.scenario?.plans ?? [];
  const selectedPlan = scenarioPlans.find((p) => p.id === selectedScenarioPlanId) ?? data?.scenario?.recommended ?? null;
  const baselinePlan = data?.baseline?.plan;
  const baselinePrefs = data?.baseline?.preferences;
  const scenarioPrefs = data?.scenario?.preferences;
  const comparison = data?.comparison;

  const targetMetrics = selectedPlan?.metrics ?? data?.baseline_carried_over?.metrics ?? null;
  const metricDeltas = targetMetrics && baselinePlan?.metrics
    ? {
      accommodation: targetMetrics.accommodation != null && baselinePlan.metrics.accommodation != null
        ? targetMetrics.accommodation - baselinePlan.metrics.accommodation : null,
      activities: targetMetrics.activities != null && baselinePlan.metrics.activities != null
        ? targetMetrics.activities - baselinePlan.metrics.activities : null,
      transport: targetMetrics.transport != null && baselinePlan.metrics.transport != null
        ? targetMetrics.transport - baselinePlan.metrics.transport : null,
      total: targetMetrics.total != null && baselinePlan.metrics.total != null
        ? targetMetrics.total - baselinePlan.metrics.total : null,
      travel_minutes: targetMetrics.travel_minutes != null && baselinePlan.metrics.travel_minutes != null
        ? targetMetrics.travel_minutes - baselinePlan.metrics.travel_minutes : null,
      fit_score: targetMetrics.fit_score != null && baselinePlan.metrics.fit_score != null
        ? Number((targetMetrics.fit_score - baselinePlan.metrics.fit_score).toFixed(2)) : null,
    }
    : null;

  const baseBudgetLeft = baselinePrefs && baselinePlan?.metrics?.total != null
    ? baselinePrefs.budget - baselinePlan.metrics.total : null;
  const scenBudgetLeft = scenarioPrefs && targetMetrics?.total != null
    ? scenarioPrefs.budget - targetMetrics.total : null;
  const budgetLeftDelta = baseBudgetLeft != null && scenBudgetLeft != null
    ? scenBudgetLeft - baseBudgetLeft : null;

  const quickPresets = [
    { label: '4 adults (occupancy check)', patch: { adults: 4 } },
    { label: 'All refundable (hard)', patch: { require_refundable: true, flexible_cancellation: true } },
    { label: '-20% budget', patch: { budget: Math.max(1000, Math.round(Number(draft.budget) * 0.8 / 500) * 500) } },
    { label: '+2 days', patch: { days: Math.min(7, Number(draft.days) + 2) } },
    { label: 'Relaxed & low walking', patch: { pace: 'relaxed', walking_tolerance: 0.2, convenience_priority: 0.85 } },
  ];

  const modal = (
    <div
      className="attraction-details-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) discardWhatIfSimulator();
      }}
    >
      <div
        ref={dialog}
        className="attraction-details prism-drawer prism-whatif-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <header className="attraction-details__header">
          <div>
            <p className="eyebrow">Hypothetical Sandbox · Baseline Preserved</p>
            <h2 ref={heading} className="attraction-details__title" id={titleId} tabIndex={-1}>
              What-If Simulator
            </h2>
          </div>
          <button type="button" className="btn btn--small" onClick={discardWhatIfSimulator}>
            Close
          </button>
        </header>

        <div className="attraction-details__body">
          <p className="attraction-details__note">
            Explore hypothetical dates, group size, budget, policy constraints, or Travel DNA without altering your chosen trip.
            Nothing changes until you explicitly click <strong>Apply scenario</strong>.
          </p>

          <div className="prism-whatif-presets" role="group" aria-label="Quick What-If scenarios">
            {quickPresets.map((preset) => (
              <button
                key={preset.label}
                type="button"
                className="btn btn--small"
                disabled={loading || applying}
                onClick={() => runWhatIfSimulation(preset.patch)}
              >
                {preset.label}
              </button>
            ))}
          </div>

          <form
            className="prism-whatif-form"
            onSubmit={(event) => {
              event.preventDefault();
              runWhatIfSimulation();
            }}
          >
            <div className="prism-whatif-grid">
              <div className="field">
                <label className="field__label" htmlFor="whatif-destination">Destination</label>
                <select
                  id="whatif-destination"
                  className="field__control"
                  value={draft.destination}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ destination: e.target.value })}
                >
                  {(availableDestinations ?? ['Bali']).map((d) => <option key={d} value={d}>{d}</option>)}
                </select>
              </div>

              <div className="field">
                <label className="field__label" htmlFor="whatif-start-date">First day</label>
                <DateField
                  id="whatif-start-date"
                  className="field__control"
                  value={draft.start_date}
                  min={supportedDateRange?.min_date}
                  max={supportedDateRange?.max_date}
                  disabled={loading || applying}
                  onChange={(val) => updateWhatIfDraft({ start_date: val })}
                />
              </div>

              <div className="field">
                <label className="field__label" htmlFor="whatif-days">Days</label>
                <input
                  id="whatif-days"
                  className="field__control"
                  type="number"
                  min="3"
                  max="7"
                  value={draft.days}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ days: Number(e.target.value) })}
                />
              </div>

              <div className="field">
                <label className="field__label" htmlFor="whatif-adults">Adults</label>
                <input
                  id="whatif-adults"
                  className="field__control"
                  type="number"
                  min="1"
                  max="4"
                  value={draft.adults}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ adults: Number(e.target.value) })}
                />
              </div>

              <div className="field">
                <label className="field__label" htmlFor="whatif-budget">Budget (₹)</label>
                <input
                  id="whatif-budget"
                  className="field__control"
                  type="number"
                  min="1000"
                  max="10000000"
                  step="500"
                  value={draft.budget}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ budget: Number(e.target.value) })}
                />
              </div>

              <div className="field">
                <label className="field__label" htmlFor="whatif-pace">Pace</label>
                <select
                  id="whatif-pace"
                  className="field__control"
                  value={draft.pace}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ pace: e.target.value })}
                >
                  {paces.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
                </select>
              </div>
            </div>

            <div className="prism-checks" style={{ marginTop: '0.5rem' }}>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(draft.require_refundable)}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ require_refundable: e.target.checked })}
                />
                All offers refundable (hard constraint)
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(draft.wheelchair_accessible_only)}
                  disabled={loading || applying}
                  onChange={(e) => updateWhatIfDraft({ wheelchair_accessible_only: e.target.checked })}
                />
                Wheelchair accessible only (hard)
              </label>
              {draft.locked_count > 0 && (
                <label>
                  <input
                    type="checkbox"
                    checked={Boolean(draft.keep_locks)}
                    disabled={loading || applying}
                    onChange={(e) => updateWhatIfDraft({ keep_locks: e.target.checked })}
                  />
                  Keep {plural(draft.locked_count, 'baseline lock')}
                </label>
              )}
            </div>

            <div className="prism-buttons" style={{ marginTop: '0.75rem' }}>
              <button type="submit" className="btn btn--primary" disabled={loading || applying}>
                {loading ? 'Simulating scenario…' : 'Run What-If simulation'}
              </button>
            </div>
          </form>

          {error && <p className="prism-error" role="alert" style={{ marginTop: '0.75rem' }}>{error}</p>}

          {data && (
            <section className="prism-whatif-results" aria-label="What-If comparison results">
              <div className="prism-chip-row" style={{ marginBottom: '0.5rem' }}>
                <span className="prism-chip prism-chip--different">Baseline: preserved</span>
                <span className={`prism-chip ${data.status === 'FOUND' ? 'prism-chip--match' : 'prism-chip--conflict'}`}>
                  Hypothetical: {data.status === 'FOUND' ? 'Feasible' : data.status === 'SEARCH_INCOMPLETE' ? 'Search incomplete' : 'Infeasible'}
                </span>
                {data.quote_context_invalidated && (
                  <span className="prism-chip prism-chip--different">Quotes re-evaluated for new context</span>
                )}
                {comparison?.occupancy && (
                  <span className="prism-chip">
                    {plural(comparison.occupancy.adults_before, 'adult')} ({comparison.occupancy.rooms_before ?? '?'} rm)
                    {' → '}
                    {plural(comparison.occupancy.adults_after, 'adult')} ({comparison.occupancy.rooms_after ?? '?'} rm)
                  </span>
                )}
              </div>

              {data.baseline_stale && (
                <div className="prism-conflict-box" role="alert">
                  <strong>Baseline revision is stale.</strong> {data.apply_blocked_reason}
                </div>
              )}

              {data.diagnostics?.length > 0 && (
                <ul className="results__reasons">
                  {data.diagnostics.map((line) => <li key={line}>{line}</li>)}
                </ul>
              )}

              {scenarioPlans.length > 0 && (
                <div className="prism-whatif-plans">
                  <h3 className="eyebrow">Hypothetical feasible plans</h3>
                  <div className="prism-buttons">
                    {scenarioPlans.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className="btn btn--small"
                        aria-pressed={selectedPlan?.id === opt.id}
                        onClick={() => selectWhatIfScenarioPlan(opt.id)}
                      >
                        {opt.label} · {amount(opt.metrics?.total)} · {fit(opt.metrics?.fit_score)}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {baselinePlan && targetMetrics && metricDeltas && (
                <div className="prism-table-scroll" role="region" aria-label="Baseline vs Hypothetical comparison" tabIndex={0}>
                  <table className="prism-table prism-table--metrics">
                    <caption>Baseline (preserved) vs Hypothetical scenario</caption>
                    <thead>
                      <tr>
                        <th scope="col">Metric</th>
                        <th scope="col">Baseline (preserved)</th>
                        <th scope="col">Hypothetical scenario</th>
                        <th scope="col">Change</th>
                      </tr>
                    </thead>
                    <tbody>
                      <MetricRow label="Accommodation" beforeVal={baselinePlan.metrics?.accommodation} afterVal={targetMetrics.accommodation} deltaVal={metricDeltas.accommodation} format={amount} signed={signedAmount} />
                      <MetricRow label="Activities" beforeVal={baselinePlan.metrics?.activities} afterVal={targetMetrics.activities} deltaVal={metricDeltas.activities} format={amount} signed={signedAmount} />
                      <MetricRow label="Local transport" beforeVal={baselinePlan.metrics?.transport} afterVal={targetMetrics.transport} deltaVal={metricDeltas.transport} format={amount} signed={signedAmount} />
                      <MetricRow label="Ground trip total" beforeVal={baselinePlan.metrics?.total} afterVal={targetMetrics.total} deltaVal={metricDeltas.total} format={amount} signed={signedAmount} />
                      <MetricRow label="Budget remaining" beforeVal={baseBudgetLeft} afterVal={scenBudgetLeft} deltaVal={budgetLeftDelta} format={amount} signed={signedAmount} />
                      <MetricRow label="Per-adult share" beforeVal={comparison?.per_adult_total?.before} afterVal={comparison?.per_adult_total?.after} deltaVal={comparison?.per_adult_total?.delta} format={amount} signed={signedAmount} />
                      <MetricRow label="Estimated transit" beforeVal={baselinePlan.metrics?.travel_minutes} afterVal={targetMetrics.travel_minutes} deltaVal={metricDeltas.travel_minutes} format={duration} signed={signedDuration} />
                      <MetricRow label="Preference fit" beforeVal={baselinePlan.metrics?.fit_score} afterVal={targetMetrics.fit_score} deltaVal={metricDeltas.fit_score} format={fit} signed={signedFit} />
                    </tbody>
                  </table>
                </div>
              )}

              {data.baseline_carried_over && !data.baseline_carried_over.feasible && (
                <div className="prism-conflict-box">
                  <p className="prism-offer-title">Why your current baseline selection breaks under these conditions:</p>
                  <ul className="results__reasons">
                    {data.baseline_carried_over.violations.map((v) => <li key={v}>{v}</li>)}
                  </ul>
                </div>
              )}

              {comparison?.affected_decisions && selectedPlan && (
                <div className="prism-whatif-decisions">
                  <h3 className="eyebrow">Affected decisions</h3>
                  <ul className="results__reasons">
                    <li>
                      Hotel: {selectedPlan.hotel?.canonical_name ?? selectedPlan.hotel?.name ?? MISSING} ({selectedPlan.hotel?.supplier ?? MISSING})
                      {comparison.affected_decisions.hotel_changed ? ' · Changed hotel' : comparison.affected_decisions.supplier_changed ? ' · Changed supplier' : ' · Same hotel'}
                    </li>
                    {comparison.affected_decisions.activities_added?.length > 0 && (
                      <li>Added activities: {comparison.affected_decisions.activities_added.map((a) => a.name).join(', ')}</li>
                    )}
                    {comparison.affected_decisions.activities_removed?.length > 0 && (
                      <li>Removed activities: {comparison.affected_decisions.activities_removed.map((a) => a.name).join(', ')}</li>
                    )}
                    {comparison.affected_decisions.locks_kept?.length > 0 && (
                      <li>Locks preserved: {comparison.affected_decisions.locks_kept.length}</li>
                    )}
                    {comparison.affected_decisions.locks_released?.length > 0 && (
                      <li>Locks released in scenario: {comparison.affected_decisions.locks_released.length}</li>
                    )}
                  </ul>
                </div>
              )}

              {data.relaxations?.length > 0 && (
                <section className="prism-confirm-bar" aria-label="Suggested constraint relaxations">
                  <h3 className="eyebrow">Potential relaxations (your baseline stays unchanged)</h3>
                  <ul className="prism-directory">
                    {data.relaxations.map((rel) => (
                      <li key={rel.id}>
                        <strong>{rel.label}</strong>
                        <p className="attraction-details__note">{rel.explanation}</p>
                        <button
                          type="button"
                          className="btn btn--small"
                          disabled={loading || applying}
                          onClick={() => applyWhatIfRelaxation(rel.suggested_override)}
                        >
                          Try in sandbox
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {applyError && (
                <p className="prism-error" role="alert" style={{ marginTop: '0.75rem' }}>{applyError}</p>
              )}
            </section>
          )}
        </div>

        <footer className="prism-drawer__footer">
          <button type="button" className="btn" disabled={applying} onClick={discardWhatIfSimulator}>
            Discard scenario
          </button>
          <button
            type="button"
            className="btn btn--primary"
            disabled={!data?.can_apply || !selectedPlan?.feasible || loading || applying}
            title={data?.apply_blocked_reason || undefined}
            onClick={() => commitWhatIfScenario()}
          >
            {applying ? 'Revalidating & applying…' : 'Apply scenario'}
          </button>
        </footer>
      </div>
    </div>
  );

  return createPortal(modal, document.body);
}
