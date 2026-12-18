import { memo, useCallback, useEffect, useState } from 'react';
import { getLabOverview, runLabEvaluationSuite, setMlRankingMode } from '../../services/prismApi.js';
import { amount, MISSING } from './prismFormat.js';

const pct = (value) => (Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : MISSING);
const score4 = (value) => (Number.isFinite(value) ? value.toFixed(4) : MISSING);
const ms = (value) => (Number.isFinite(value) ? `${value.toFixed(1)} ms` : MISSING);

function formatTs(ts) {
  if (!ts || typeof ts !== 'string') return MISSING;
  return ts.length >= 19 ? `${ts.slice(0, 19).replace('T', ' ')}Z` : ts;
}

function MetricMeter({ label, value, max = 1, detail }) {
  const safeVal = Number.isFinite(value) ? Math.max(0, Math.min(max, value)) : 0;
  const widthPct = max > 0 ? (safeVal / max) * 100 : 0;
  return (
    <div className="prism-lab-meter">
      <div className="prism-lab-meter__head">
        <span>{label}</span>
        <strong>{Number.isFinite(value) ? value.toFixed(4) : MISSING}</strong>
      </div>
      <div className="meter" aria-hidden="true">
        <div className="meter__fill" style={{ width: `${widthPct}%` }} />
      </div>
      {detail && <p className="attraction-details__meta">{detail}</p>}
    </div>
  );
}

const SupplierIntelligenceLab = memo(function SupplierIntelligenceLab({ onNotice }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [runningSuite, setRunningSuite] = useState('');
  const [error, setError] = useState('');

  const loadOverview = useCallback((signal) => {
    setLoading(true);
    setError('');
    getLabOverview({ signal })
      .then((res) => {
        setData(res);
        setLoading(false);
      })
      .catch((err) => {
        if (err?.name === 'AbortError') return;
        setError(err?.message || 'Could not load Supplier Intelligence Lab data.');
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadOverview(controller.signal);
    return () => controller.abort();
  }, [loadOverview]);

  async function handleRun(suite, label) {
    setRunningSuite(suite);
    setError('');
    try {
      const res = await runLabEvaluationSuite({ suite, reps: 2 });
      const failedKeys = Object.entries(res?.results ?? {})
        .filter(([, item]) => item?.status === 'failed')
        .map(([k]) => k);
      onNotice?.(
        failedKeys.length
          ? `Executed "${label}" — failed suite(s) recorded visibly: ${failedKeys.join(', ')}.`
          : `Executed and persisted "${label}" in prism_eval_runs.`,
      );
      loadOverview();
    } catch (err) {
      setError(err?.message || `Failed to run evaluation suite "${suite}".`);
    } finally {
      setRunningSuite('');
    }
  }

  if (loading && !data) {
    return <p className="results__muted" role="status">Loading Supplier Intelligence Lab metrics…</p>;
  }

  const datasets = data?.datasets;
  const env = data?.environment;
  const latest = data?.latest_runs ?? {};
  const advRun = latest.matching_adversarial;
  const synRun = latest.matching_synthetic;
  const rankRun = latest.ranking;
  const mlRun = latest.ml_ranking;
  const optRun = latest.optimizer;
  const reoptRun = latest.reoptimization;
  const mlState = data?.ml_ranking_state;
  const reoptCache = data?.reoptimization_cache_stats;
  const trustRows = data?.supplier_trust_radar ?? [];
  const priceComp = data?.comparable_price_competitiveness;
  const ops = data?.operational_and_pilot;
  const recentRuns = data?.recent_runs ?? [];

  async function handleMlModeChange(nextMode) {
    setError('');
    try {
      await setMlRankingMode(nextMode);
      onNotice?.(`ML ranking rollout flag set to "${nextMode}" (deterministic fallback remains active).`);
      loadOverview();
    } catch (err) {
      setError(err?.message || 'Could not update ML ranking mode.');
    }
  }

  return (
    <div className="prism-lab" aria-label="Supplier Intelligence Lab and Evaluation">
      {error && <p className="prism-error" role="alert">{error}</p>}

      {/* Provenance & Benchmark Runner Controls */}
      <section className="prism-lab-section">
        <div className="planner__head">
          <div>
            <p className="eyebrow">Feature #18 · Reproducible Evaluation &amp; Operational Quality</p>
            <h3>Supplier Intelligence Lab</h3>
            <p className="attraction-details__meta">
              Sample/synthetic benchmarks are strictly isolated from independent adversarial benchmarks and live pilot metrics.
              Offline deduplication and NDCG never imply live booking conversion uplift.
            </p>
          </div>
          <div className="prism-buttons">
            <button type="button" className="btn btn--small btn--primary" disabled={Boolean(runningSuite)} onClick={() => handleRun('full', 'Full Lab Suite')}>
              {runningSuite === 'full' ? 'Running full suite…' : 'Run full suite'}
            </button>
            <button type="button" className="btn btn--small" disabled={Boolean(runningSuite)} onClick={() => handleRun('matching_adversarial', 'Adversarial Matching (252p)')}>
              {runningSuite === 'matching_adversarial' ? 'Running…' : 'Adversarial matching'}
            </button>
            <button type="button" className="btn btn--small" disabled={Boolean(runningSuite)} onClick={() => handleRun('matching_synthetic', 'Synthetic Matching')}>
              {runningSuite === 'matching_synthetic' ? 'Running…' : 'Synthetic matching'}
            </button>
            <button type="button" className="btn btn--small" disabled={Boolean(runningSuite)} onClick={() => handleRun('ranking', 'Ranking NDCG@k vs Baseline')}>
              {runningSuite === 'ranking' ? 'Running…' : 'Ranking NDCG@k'}
            </button>
            <button type="button" className="btn btn--small" disabled={Boolean(runningSuite)} onClick={() => handleRun('ml_ranking', 'ML LTR Train & Held-Out Eval (#24)')}>
              {runningSuite === 'ml_ranking' ? 'Training…' : 'Train & eval ML (#24)'}
            </button>
            <button type="button" className="btn btn--small" disabled={Boolean(runningSuite)} onClick={() => handleRun('optimizer', 'Optimizer & Oracle Check')}>
              {runningSuite === 'optimizer' ? 'Running…' : 'Optimizer & oracle'}
            </button>
            <button type="button" className="btn btn--small" disabled={Boolean(runningSuite)} onClick={() => handleRun('reoptimization', 'Change-Aware Reoptimization (#28)')}>
              {runningSuite === 'reoptimization' ? 'Checking…' : 'Reoptimization (#28)'}
            </button>
          </div>
        </div>

        {/* Dataset Sizes & Split Hygiene Strip (FR-18.01) */}
        <div className="prism-operator-stats" style={{ marginTop: '0.75rem' }}>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Synthetic match pairs</span>
            <strong className="prism-stat-card__value">{datasets?.matching_examples_total?.toLocaleString('en-IN') ?? 0}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Adversarial suite</span>
            <strong className="prism-stat-card__value">{datasets ? `${datasets.adversarial_suite_pairs}p / ${datasets.adversarial_suite_clusters}c` : MISSING}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Ranking cases</span>
            <strong className="prism-stat-card__value">{datasets?.ranking_cases_total ?? 0}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Comparable price buckets</span>
            <strong className="prism-stat-card__value">{priceComp?.comparable_bucket_count ?? 0}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Failed runs visible</span>
            <strong className="prism-stat-card__value">{data?.failed_runs_count ?? 0}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Runtime env</span>
            <strong className="prism-stat-card__value">{env ? `Py ${env.python} · rev #${env.catalogue_revision}` : MISSING}</strong>
          </div>
        </div>

        {datasets?.matching_examples_by_split && Object.keys(datasets.matching_examples_by_split).length > 0 && (
          <p className="attraction-details__meta" style={{ marginTop: '0.5rem' }}>
            Labeled match splits (property/group-isolated):{' '}
            {Object.entries(datasets.matching_examples_by_split).map(([sp, n]) => `${sp}=${n}`).join(' · ')}
            {datasets.ranking_cases_by_split && Object.keys(datasets.ranking_cases_by_split).length > 0 && (
              <> | Ranking splits: {Object.entries(datasets.ranking_cases_by_split).map(([sp, n]) => `${sp}=${n}`).join(' · ')}</>
            )}
          </p>
        )}
      </section>

      {/* 1. Entity Resolution Quality — Hotel, Room (distinguished!) & Experience (FR-18.01) */}
      <section className="prism-lab-section" aria-label="Entity resolution evaluation">
        <h4>1. Entity resolution quality — Hotel, Room &amp; Experience (FR-18.01)</h4>
        {!advRun && !synRun ? (
          <p className="attraction-details__note">No matching evaluation runs persisted yet. Click &ldquo;Adversarial matching&rdquo; or &ldquo;Synthetic matching&rdquo; above.</p>
        ) : (
          <div className="prism-table-scroll" role="region" aria-label="Matching evaluation metrics" tabIndex={0}>
            <table className="prism-table">
              <thead>
                <tr>
                  <th>Benchmark &amp; Provenance</th>
                  <th>Entity Scope</th>
                  <th>Precision</th>
                  <th>Recall</th>
                  <th>F1 / Macro-F1</th>
                  <th>False Merges (FP)</th>
                  <th>False Splits (FN)</th>
                  <th>Pairs</th>
                </tr>
              </thead>
              <tbody>
                {advRun?.metrics?.by_type && (
                  <>
                    <tr>
                      <td><span className="prism-chip prism-chip--match">Independent Adversarial</span></td>
                      <td><strong>Hotels</strong></td>
                      <td>{score4(advRun.metrics.by_type.hotel?.precision)}</td>
                      <td>{score4(advRun.metrics.by_type.hotel?.recall)}</td>
                      <td><strong>{score4(advRun.metrics.by_type.hotel?.f1)}</strong></td>
                      <td>{advRun.metrics.by_type.hotel?.fp ?? 0}</td>
                      <td>{advRun.metrics.by_type.hotel?.fn ?? 0}</td>
                      <td>{advRun.metrics.by_type.hotel?.total ?? 0}</td>
                    </tr>
                    <tr>
                      <td><span className="prism-chip prism-chip--match">Independent Adversarial</span></td>
                      <td><strong>Rooms (distinguished)</strong></td>
                      <td>{score4(advRun.metrics.by_type.room?.precision)}</td>
                      <td>{score4(advRun.metrics.by_type.room?.recall)}</td>
                      <td><strong>{score4(advRun.metrics.by_type.room?.f1)}</strong></td>
                      <td>{advRun.metrics.by_type.room?.fp ?? 0}</td>
                      <td>{advRun.metrics.by_type.room?.fn ?? 0}</td>
                      <td>{advRun.metrics.by_type.room?.total ?? 0}</td>
                    </tr>
                    <tr>
                      <td><span className="prism-chip prism-chip--match">Independent Adversarial</span></td>
                      <td><strong>Experiences (5-class)</strong></td>
                      <td>—</td>
                      <td>Acc {pct(advRun.metrics.by_type.experience?.accuracy)}</td>
                      <td><strong>{score4(advRun.metrics.by_type.experience?.macro_f1)}</strong></td>
                      <td>{advRun.metrics.by_type.experience?.false_equivalent_merges ?? 0}</td>
                      <td>—</td>
                      <td>{advRun.metrics.by_type.experience?.total ?? 0}</td>
                    </tr>
                  </>
                )}
                {synRun?.metrics?.by_type && Object.entries(synRun.metrics.by_type).map(([etype, row]) => (
                  <tr key={`syn-${etype}`}>
                    <td><span className="prism-chip prism-chip--warn">Synthetic Generator</span></td>
                    <td>{etype === 'room' ? 'Rooms (distinguished)' : etype.charAt(0).toUpperCase() + etype.slice(1)}</td>
                    <td>{score4(row.precision)}</td>
                    <td>{score4(row.recall)}</td>
                    <td>{score4(row.f1)}</td>
                    <td>{row.fp ?? 0}</td>
                    <td>{row.fn ?? 0}</td>
                    <td>{row.total ?? 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 2. Relevance Ranking NDCG@k vs Price-First Baseline & Comparable Price Competitiveness (FR-18.02, AC-18.03) */}
      <section className="prism-lab-section" aria-label="Ranking evaluation vs price-first baseline">
        <h4>2. Relevance ranking NDCG@k vs price-first baseline &amp; comparable price competitiveness (FR-18.02)</h4>
        {rankRun?.status === 'passed' && rankRun.metrics?.prism_ranker ? (
          <>
            <p className="attraction-details__meta">
              Evaluated on <strong>{rankRun.metrics.cases_evaluated} identical labeled cases</strong> with identical availability constraints (AC-18.03 verified).
              Wins/Ties/Losses vs price-first baseline: <strong>{rankRun.metrics.delta_vs_baseline?.wins}/{rankRun.metrics.delta_vs_baseline?.ties}/{rankRun.metrics.delta_vs_baseline?.losses}</strong>.
            </p>
            <div className="prism-lab-meters">
              <MetricMeter
                label={`PRISM Ranker (${rankRun.metrics.prism_ranker.algorithm_version}) · NDCG@3`}
                value={rankRun.metrics.prism_ranker.ndcg_at_3}
                detail={`NDCG@5: ${score4(rankRun.metrics.prism_ranker.ndcg_at_5)} · MRR: ${score4(rankRun.metrics.prism_ranker.mrr)}`}
              />
              <MetricMeter
                label={`Price-First Baseline (${rankRun.metrics.price_first_baseline.algorithm_version}) · NDCG@3`}
                value={rankRun.metrics.price_first_baseline.ndcg_at_3}
                detail={`NDCG@5: ${score4(rankRun.metrics.price_first_baseline.ndcg_at_5)} · MRR: ${score4(rankRun.metrics.price_first_baseline.mrr)}`}
              />
            </div>
          </>
        ) : (
          <p className="attraction-details__note">Click &ldquo;Ranking NDCG@k&rdquo; to evaluate PRISM ranking against the price-first baseline on identical labeled cases.</p>
        )}

        {priceComp?.by_supplier?.length > 0 && (
          <details className="prism-details" style={{ marginTop: '0.6rem' }}>
            <summary>
              Comparable-context price competitiveness ({priceComp.comparable_bucket_count} buckets · avg spread {priceComp.avg_cross_supplier_spread_pct}%)
            </summary>
            <p className="attraction-details__meta">{priceComp.comparable_context_definition}</p>
            <div className="prism-table-scroll" role="region" aria-label="Comparable price competitiveness" tabIndex={0}>
              <table className="prism-table">
                <thead>
                  <tr>
                    <th>Supplier</th>
                    <th>Comparable Buckets</th>
                    <th>Lowest-Price Win Rate</th>
                    <th>Avg Gap Above Lowest</th>
                    <th>Avg Gap (%)</th>
                  </tr>
                </thead>
                <tbody>
                  {priceComp.by_supplier.map((s) => (
                    <tr key={s.supplier}>
                      <td><strong>{s.supplier}</strong></td>
                      <td>{s.comparable_contexts}</td>
                      <td>{pct(s.cheapest_win_rate)}</td>
                      <td>{amount(Math.round(s.avg_gap_above_lowest_inr))}</td>
                      <td>{s.avg_gap_above_lowest_pct}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </section>

      {/* 3. Optimizer Feasibility, Exact Oracle Agreement & Latencies (FR-18.03) */}
      <section className="prism-lab-section" aria-label="Optimizer feasibility and latency">
        <h4>3. Optimizer feasibility, exact-scope oracle agreement &amp; latency p50/p95 (FR-18.03)</h4>
        {optRun?.metrics?.latencies ? (
          <>
            <div className="prism-operator-stats">
              <div className="prism-stat-card">
                <span className="prism-stat-card__label">Feasibility rate</span>
                <strong className="prism-stat-card__value">{pct(optRun.metrics.feasibility_rate)}</strong>
              </div>
              <div className="prism-stat-card">
                <span className="prism-stat-card__label">Exact oracle agreement</span>
                <strong className="prism-stat-card__value">{pct(optRun.metrics.oracle_agreement?.agreement_rate)}</strong>
              </div>
              <div className="prism-stat-card">
                <span className="prism-stat-card__label">Discover p50 / p95</span>
                <strong className="prism-stat-card__value">
                  {ms(optRun.metrics.latencies.discover_and_optimize?.p50_ms)} / {ms(optRun.metrics.latencies.discover_and_optimize?.p95_ms)}
                </strong>
              </div>
              <div className="prism-stat-card">
                <span className="prism-stat-card__label">Schedule memo hit rate</span>
                <strong className="prism-stat-card__value">{pct(optRun.metrics.schedule_memo_stats?.hit_rate)}</strong>
              </div>
              <div className="prism-stat-card">
                <span className="prism-stat-card__label">Trust Radar p50</span>
                <strong className="prism-stat-card__value">{ms(optRun.metrics.latencies.trust_radar_single_query?.p50_ms)}</strong>
              </div>
            </div>
            <p className="attraction-details__meta" style={{ marginTop: '0.45rem' }}>
              {optRun.metrics.note} Hardware: {optRun.metrics.environment?.platform} ({optRun.metrics.environment?.machine}).
            </p>
          </>
        ) : (
          <p className="attraction-details__note">Click &ldquo;Optimizer &amp; oracle&rdquo; to measure live feasibility, exact brute-force oracle agreement, and p50/p95 latencies.</p>
        )}
      </section>

      {/* 3B. Feature #24 (Advanced ML Ranking) & Feature #28 (Change-Aware Reoptimization) */}
      <section className="prism-lab-section" aria-label="ML ranking rollout and change-aware reoptimization">
        <h4>3B. Advanced ML ranking (#24) &amp; change-aware reoptimization (#28)</h4>
        <div className="prism-operator-filters" style={{ marginBottom: '0.65rem' }}>
          <div className="field">
            <label className="field__label" htmlFor="lab-ml-mode">ML ranking rollout flag (FR-24.04)</label>
            <select
              id="lab-ml-mode"
              className="field__control"
              value={mlState?.ranking_mode ?? 'deterministic'}
              onChange={(e) => handleMlModeChange(e.target.value)}
            >
              <option value="deterministic">Deterministic weighted (prism-rank-v2)</option>
              <option value="ml_shadow">ML Shadow mode (observe only; deterministic served)</option>
              <option value="ml_rerank">ML Rerank (eligible offers only + deterministic fallback)</option>
            </select>
          </div>
          <div className="field">
            <span className="field__label">Active model artifact</span>
            <p className="attraction-details__meta" style={{ marginTop: '0.35rem' }}>
              {mlState?.model
                ? `${mlState.model.model_version} · fp ${mlState.model.artifact_fingerprint} (${mlState.model.train_pairs} train pairs)`
                : 'No model trained yet — automatic deterministic fallback active (AC-24.03)'}
            </p>
          </div>
        </div>

        {mlRun?.status === 'passed' && mlRun.metrics?.held_out_comparison && (
          <div style={{ marginBottom: '0.75rem' }}>
            <p className="attraction-details__meta">
              Held-out evaluation ({mlRun.metrics.train_cases} train / {mlRun.metrics.held_out_cases} held-out cases · zero leakage ·{' '}
              <strong>{mlRun.metrics.invalid_offers_rescued}</strong> invalid offers rescued): {mlRun.metrics.rollout_recommendation}
            </p>
            <div className="prism-lab-meters">
              <MetricMeter
                label={`ML Pairwise LTR (${mlRun.metrics.held_out_comparison.ml_ranker.algorithm_version}) · Held-out NDCG@5`}
                value={mlRun.metrics.held_out_comparison.ml_ranker.ndcg_at_5}
                detail={`NDCG@3: ${score4(mlRun.metrics.held_out_comparison.ml_ranker.ndcg_at_3)} · MRR: ${score4(mlRun.metrics.held_out_comparison.ml_ranker.mrr)}`}
              />
              <MetricMeter
                label={`Deterministic (${mlRun.metrics.held_out_comparison.deterministic_baseline.algorithm_version}) · Held-out NDCG@5`}
                value={mlRun.metrics.held_out_comparison.deterministic_baseline.ndcg_at_5}
                detail={`NDCG@3: ${score4(mlRun.metrics.held_out_comparison.deterministic_baseline.ndcg_at_3)} · Price-first: ${score4(mlRun.metrics.held_out_comparison.price_first_baseline.ndcg_at_5)}`}
              />
            </div>
          </div>
        )}

        {reoptRun?.metrics ? (
          <div className="prism-operator-stats">
            <div className="prism-stat-card">
              <span className="prism-stat-card__label">Incremental = Full equivalence</span>
              <strong className="prism-stat-card__value">{pct(reoptRun.metrics.equivalence_rate)}</strong>
            </div>
            <div className="prism-stat-card">
              <span className="prism-stat-card__label">Full vs Incremental p50</span>
              <strong className="prism-stat-card__value">{ms(reoptRun.metrics.full_solve_p50_ms)} → {ms(reoptRun.metrics.incremental_reuse_p50_ms)}</strong>
            </div>
            <div className="prism-stat-card">
              <span className="prism-stat-card__label">Exact replay p50</span>
              <strong className="prism-stat-card__value">{ms(reoptRun.metrics.exact_replay_p50_ms)} ({reoptRun.metrics.speedup_replay_x}×)</strong>
            </div>
            <div className="prism-stat-card">
              <span className="prism-stat-card__label">Dependency cache hits</span>
              <strong className="prism-stat-card__value">
                {(reoptCache?.discovery_hits ?? 0) + (reoptCache?.schedule_hits ?? 0) + (reoptCache?.route_hits ?? 0)}
              </strong>
            </div>
          </div>
        ) : (
          <p className="attraction-details__meta">
            Click &ldquo;Reoptimization (#28)&rdquo; to verify incremental-vs-full equivalence and measure dependency-cache speedups.
          </p>
        )}
      </section>

      {/* 4. Operational Quality, Trust Radar & Pilot Denominators (FR-18.04) */}
      <section className="prism-lab-section" aria-label="Operational quality and pilot denominators">
        <h4>4. Operational metrics, Supplier Trust Radar &amp; pilot denominators (FR-18.04)</h4>
        {ops && (
          <div className="prism-table-scroll" role="region" aria-label="Operational and pilot denominators" tabIndex={0}>
            <table className="prism-table">
              <thead>
                <tr>
                  <th>Metric</th>
                  <th>Value</th>
                  <th>Numerator / Denominator</th>
                  <th>Provenance / Boundary</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Sample hotel offer consolidation</td>
                  <td>{pct(ops.sample_consolidation?.consolidation_ratio)}</td>
                  <td>{ops.sample_consolidation?.offers_consolidated} / {ops.sample_consolidation?.denominator} active offers</td>
                  <td>Sample inventory deduplication only (not conversion)</td>
                </tr>
                <tr>
                  <td>Live itinerary recheck failure rate</td>
                  <td>{ops.revalidation_live_ledger?.recheck_failure_rate != null ? pct(ops.revalidation_live_ledger.recheck_failure_rate) : 'Not yet measured'}</td>
                  <td>{ops.revalidation_live_ledger?.recheck_failure_numerator} / {ops.revalidation_live_ledger?.denominator} rechecks</td>
                  <td>{ops.revalidation_live_ledger?.note}</td>
                </tr>
                <tr>
                  <td>Synthetic operational price drift</td>
                  <td>{pct(ops.operational_event_ledger_synthetic?.price_drift_rate)}</td>
                  <td>{ops.operational_event_ledger_synthetic?.price_drift_numerator} / {ops.operational_event_ledger_synthetic?.price_drift_denominator} quotes</td>
                  <td>Synthetic operational event ledger (`is_synthetic=1`)</td>
                </tr>
                <tr>
                  <td>Search-to-book conversion</td>
                  <td><span className="prism-chip prism-chip--warn">Requires authorized pilot</span></td>
                  <td>0 / 0 live bookings</td>
                  <td>{ops.pilot_only_metrics?.search_to_book_conversion?.note}</td>
                </tr>
                <tr>
                  <td>Time to traveler decision</td>
                  <td><span className="prism-chip prism-chip--warn">Requires authorized pilot</span></td>
                  <td>0 / 0 pilot sessions</td>
                  <td>{ops.pilot_only_metrics?.time_to_decision_seconds?.note}</td>
                </tr>
              </tbody>
            </table>
          </div>
        )}

        {trustRows.length > 0 && (
          <details className="prism-details" style={{ marginTop: '0.6rem' }}>
            <summary>Supplier Trust Radar — Bayesian mean &amp; Wilson 95% lower bound ({trustRows.length} suppliers)</summary>
            <div className="prism-table-scroll" role="region" aria-label="Supplier Trust Radar metrics" tabIndex={0}>
              <table className="prism-table">
                <thead>
                  <tr>
                    <th>Supplier</th>
                    <th>Trust Score</th>
                    <th>Wilson 95% LB</th>
                    <th>Observations</th>
                    <th>Quote Accuracy</th>
                    <th>Avail Accuracy</th>
                  </tr>
                </thead>
                <tbody>
                  {trustRows.map((tr) => (
                    <tr key={tr.supplier_id}>
                      <td><strong>{tr.supplier_name}</strong></td>
                      <td>{pct(tr.trust_score)}</td>
                      <td>{pct(tr.trust_lower_bound)}</td>
                      <td>{tr.observation_count?.toLocaleString('en-IN')}</td>
                      <td>{pct(tr.quote_accuracy)}</td>
                      <td>{pct(tr.availability_accuracy)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </section>

      {/* 5. Persisted Evaluation Run History (AC-18.02: Failed Runs Remain Visible!) */}
      <section className="prism-lab-section" aria-label="Persisted evaluation run history">
        <h4>5. Persisted evaluation run history ({recentRuns.length} recent · passed &amp; failed visible)</h4>
        {!recentRuns.length ? (
          <p className="attraction-details__note">No persisted evaluation runs yet.</p>
        ) : (
          <div className="prism-table-scroll" role="region" aria-label="Persisted evaluation runs" tabIndex={0}>
            <table className="prism-table">
              <thead>
                <tr>
                  <th>Run ID</th>
                  <th>Suite</th>
                  <th>Status</th>
                  <th>Algorithm</th>
                  <th>Dataset</th>
                  <th>Runtime</th>
                  <th>Summary / Error</th>
                  <th>Executed</th>
                </tr>
              </thead>
              <tbody>
                {recentRuns.map((run) => (
                  <tr key={run.eval_run_id}>
                    <td><code>{run.eval_run_id}</code></td>
                    <td>{run.suite_type}</td>
                    <td>
                      <span className={`prism-chip ${run.status === 'failed' ? 'prism-chip--different' : 'prism-chip--match'}`}>
                        {run.status}
                      </span>
                    </td>
                    <td><code>{run.algorithm_version}</code></td>
                    <td>{run.dataset_version}</td>
                    <td>{ms(run.runtime_ms)}</td>
                    <td>
                      {run.status === 'failed'
                        ? (run.error || 'Run failed')
                        : run.f1 != null
                          ? `F1 ${score4(run.f1)} (FP ${run.false_positives}, FN ${run.false_negatives})`
                          : run.metrics?.prism_ranker
                            ? `NDCG@3 ${score4(run.metrics.prism_ranker.ndcg_at_3)} vs base ${score4(run.metrics.price_first_baseline?.ndcg_at_3)}`
                            : run.metrics?.oracle_agreement
                              ? `Feasible ${pct(run.metrics.feasibility_rate)} · Oracle ${pct(run.metrics.oracle_agreement.agreement_rate)}`
                              : 'Completed'}
                    </td>
                    <td>{formatTs(run.executed_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {data?.documented_formulas && (
          <details className="prism-details" style={{ marginTop: '0.6rem' }}>
            <summary>Documented metric formulas (AC-18.01)</summary>
            <dl className="rows">
              {Object.entries(data.documented_formulas).map(([k, formula]) => (
                <div key={k} style={{ display: 'contents' }}>
                  <dt>{k}</dt>
                  <dd><code>{formula}</code></dd>
                </div>
              ))}
            </dl>
          </details>
        )}
      </section>
    </div>
  );
});

export default SupplierIntelligenceLab;
