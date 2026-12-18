import { useCallback, useEffect, useState } from 'react';
import { getPrismSupplierTrust, getPrismSupplierTrustEvents } from '../../services/prismApi.js';

const DEST_OPTIONS = ['', 'Bali', 'Kyoto', 'Dubai', 'Jaipur', 'Bangkok', 'Zurich'];

function pct(val) {
  return val == null ? '—' : `${Math.round(val * 1000) / 10}%`;
}

export default function TrustRadarPanel() {
  const [destination, setDestination] = useState('');
  const [suppliers, setSuppliers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // Operational event drill-down state (FR-15.03 / AC-15.03)
  const [selectedSupplierId, setSelectedSupplierId] = useState(null);
  const [eventDetail, setEventDetail] = useState(null);
  const [eventLoading, setEventLoading] = useState(false);
  const [eventError, setEventError] = useState('');

  const loadTrust = useCallback((dest, signal) => {
    setLoading(true);
    setError('');
    getPrismSupplierTrust({ destination: dest || undefined, signal })
      .then((res) => {
        setSuppliers(res?.suppliers ?? []);
      })
      .catch((err) => {
        if (err?.name !== 'AbortError') setError(err?.message || 'Could not load Supplier Trust Radar.');
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadTrust(destination, controller.signal);
    return () => controller.abort();
  }, [destination, loadTrust]);

  async function inspectSupplier(supplierId) {
    setSelectedSupplierId(supplierId);
    setEventLoading(true);
    setEventError('');
    try {
      const data = await getPrismSupplierTrustEvents(supplierId, {
        destination: destination || undefined,
        limit: 30,
      });
      setEventDetail(data);
    } catch (err) {
      setEventError(err?.message || 'Could not load supplier operational events.');
      setEventDetail(null);
    } finally {
      setEventLoading(false);
    }
  }

  return (
    <div className="prism-trust-radar-panel" aria-label="Supplier Trust Radar dashboard">
      <section className="prism-lab-section">
        <div className="planner__head" style={{ marginBottom: '0.6rem' }}>
          <div>
            <p className="eyebrow">Feature #15 · Evidence-Based Operational Reliability</p>
            <h3>Supplier Trust Radar</h3>
            <p className="results__muted">
              Bayesian shrinkage (prior 0.72, k=50) with Wilson 95% lower-bound confidence. Trust Radar informs
              supplier ranking and operator investigation — it never silently bans suppliers or fabricates scores for
              zero-observation vendors.
            </p>
          </div>
          <div className="field" style={{ minWidth: '170px' }}>
            <label className="field__label" htmlFor="trust-radar-dest">Destination scope</label>
            <select
              id="trust-radar-dest"
              className="field__control"
              value={destination}
              onChange={(e) => {
                setDestination(e.target.value);
                setSelectedSupplierId(null);
                setEventDetail(null);
              }}
            >
              {DEST_OPTIONS.map((d) => (
                <option key={d || 'all'} value={d}>{d || 'All destinations'}</option>
              ))}
            </select>
          </div>
        </div>

        {error && <p className="prism-error" role="alert">{error}</p>}

        {loading ? (
          <p className="results__muted" role="status">Computing Bayesian supplier reliability…</p>
        ) : suppliers.length === 0 ? (
          <p className="results__muted">No active suppliers recorded for this scope.</p>
        ) : (
          <div className="prism-operator-table-wrap">
            <table className="prism-operator-table">
              <thead>
                <tr>
                  <th>Supplier &amp; Source</th>
                  <th>Trust &amp; Wilson 95% LB</th>
                  <th>Window &amp; Sample</th>
                  <th>Commercial Accuracy</th>
                  <th>Operational Attribution</th>
                  <th>Anomalies &amp; Inspection</th>
                </tr>
              </thead>
              <tbody>
                {suppliers.map((s) => {
                  const attr = s.error_attribution || {};
                  const trustPct = Math.round((s.trust_score ?? 0) * 100);
                  const lbPct = Math.round((s.trust_lower_bound ?? 0) * 100);
                  const isSelected = selectedSupplierId === s.supplier_id;
                  return (
                    <tr key={s.supplier_id}>
                      <td>
                        <strong>{s.supplier_name}</strong>
                        <div className="attraction-details__meta">
                          <code>{s.supplier_code}</code>
                        </div>
                        <div className="prism-chip-row" style={{ marginTop: '4px' }}>
                          <span className={`prism-chip ${s.is_synthetic ? 'prism-chip--warn' : 'prism-chip--match'}`}>
                            {s.data_source_label || (s.is_synthetic ? 'Simulated reliability history' : 'Measured live history')}
                          </span>
                        </div>
                      </td>
                      <td>
                        <strong>{pct(s.trust_score)}</strong>
                        <div className="attraction-details__meta">
                          Wilson LB: {pct(s.trust_lower_bound)} · conf {pct(s.confidence)}
                        </div>
                        <div className="prism-meter" aria-hidden="true" style={{ marginTop: '4px' }}>
                          <div className="prism-meter__fill" style={{ width: `${Math.min(100, trustPct)}%` }} />
                        </div>
                        <div className="attraction-details__meta">95% LB floor: {lbPct}%</div>
                      </td>
                      <td>
                        <strong>n = {s.observation_count}</strong>
                        <div className="attraction-details__meta">
                          {s.window_start?.slice(0, 10) || '—'} → {s.window_end?.slice(0, 10) || '—'}
                        </div>
                        {s.sample_warning && (
                          <div className="attraction-details__meta">{s.sample_warning}</div>
                        )}
                      </td>
                      <td>
                        <div>Quote acc: <strong>{pct(s.quote_accuracy)}</strong></div>
                        <div>Avail acc: <strong>{pct(s.availability_accuracy)}</strong></div>
                        <div className="attraction-details__meta">
                          Price drifts: {attr.price_drifts ?? 0} · Reval checks: {attr.revalidation_checks ?? 0}
                        </div>
                      </td>
                      <td>
                        <div>Timeouts: <strong>{attr.timeouts ?? 0}</strong> ({pct(s.timeout_rate)})</div>
                        <div>Errors: <strong>{(attr.search_failures ?? 0) + (attr.malformed_responses ?? 0)}</strong> ({pct(s.error_rate)})</div>
                        <div className="attraction-details__meta">
                          Policy disc: {attr.policy_discrepancies ?? 0} ({pct(s.policy_discrepancy_rate)})
                        </div>
                      </td>
                      <td>
                        {s.anomaly_flags?.length > 0 ? (
                          <div className="prism-chip-row" style={{ marginBottom: '0.35rem' }}>
                            {s.anomaly_flags.map((flag) => (
                              <span
                                key={flag.code}
                                className={`prism-chip ${flag.severity === 'warning' ? 'prism-chip--different' : 'prism-chip--warn'}`}
                                title={flag.label}
                              >
                                {flag.label}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="prism-chip prism-chip--match" style={{ marginBottom: '0.35rem' }}>
                            Within normal thresholds
                          </span>
                        )}
                        <div>
                          <button
                            type="button"
                            className={`btn btn--small${isSelected ? ' btn--primary' : ''}`}
                            onClick={() => inspectSupplier(s.supplier_id)}
                          >
                            {isSelected ? 'Inspecting events' : 'Inspect events'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selectedSupplierId && (
        <section className="prism-lab-section" aria-label="Supplier operational event investigation">
          <div className="planner__head" style={{ marginBottom: '0.5rem' }}>
            <div>
              <p className="eyebrow">Anomaly &amp; Event Attribution Drill-Down (Zero PII)</p>
              <h4>{eventDetail?.supplier_name || selectedSupplierId}</h4>
            </div>
            <button
              type="button"
              className="btn btn--small"
              onClick={() => {
                setSelectedSupplierId(null);
                setEventDetail(null);
              }}
            >
              Close drill-down
            </button>
          </div>

          {eventError && <p className="prism-error" role="alert">{eventError}</p>}
          {eventLoading ? (
            <p className="results__muted" role="status">Loading deduplicated operational events…</p>
          ) : eventDetail ? (
            <>
              <div className="prism-chip-row" style={{ marginBottom: '0.6rem' }}>
                <span className="prism-chip">{eventDetail.data_source_label}</span>
                <span className="prism-chip prism-chip--match">
                  Deduplicated events: {eventDetail.deduplicated_event_count} (raw {eventDetail.raw_event_count})
                </span>
                <span className="prism-chip">
                  Duplicate retries collapsed: {eventDetail.duplicate_retry_count}
                </span>
                <span className="prism-chip">
                  Revalidation log rows: {eventDetail.revalidation_events?.length ?? 0}
                </span>
              </div>

              {eventDetail.events?.length > 0 ? (
                <div className="prism-operator-table-wrap">
                  <table className="prism-operator-table">
                    <thead>
                      <tr>
                        <th>Timestamp</th>
                        <th>Event Type</th>
                        <th>Destination / Offer</th>
                        <th>Latency &amp; Status</th>
                        <th>Price Delta</th>
                      </tr>
                    </thead>
                    <tbody>
                      {eventDetail.events.map((ev) => (
                        <tr key={ev.id}>
                          <td>{ev.occurred_at}</td>
                          <td><code>{ev.event_type}</code></td>
                          <td>{ev.destination || '—'} {ev.offer_id ? <>· <code>{ev.offer_id}</code></> : null}</td>
                          <td>{ev.latency_ms != null ? `${ev.latency_ms} ms` : '—'} · {ev.status_code || '—'}</td>
                          <td>{ev.price_delta_inr != null ? `₹${ev.price_delta_inr.toLocaleString('en-IN')}` : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="results__muted">No individual operational events recorded yet for this supplier scope.</p>
              )}
            </>
          ) : null}
        </section>
      )}
    </div>
  );
}
