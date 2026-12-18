import { useEffect, useState } from 'react';
import { getMatchReviewDetail, resolveMatchReview } from '../../services/prismApi.js';
import { amount, MISSING } from './prismFormat.js';

const show = (v) => (v === '' || v == null ? MISSING : typeof v === 'boolean' ? (v ? 'Yes' : 'No') : String(v));

const STATE_LABELS = {
  match: 'Match',
  conflict: 'Conflict',
  unknown: 'Missing',
  different: 'Differs',
};

export default function OperatorReviewDetail({ reviewId, onClose, onResolved }) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [confirmAction, setConfirmAction] = useState(null);
  const [targetCanonicalId, setTargetCanonicalId] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setActionError('');
    setConfirmAction(null);
    getMatchReviewDetail(reviewId, { signal: controller.signal })
      .then((data) => {
        setDetail(data);
        setTargetCanonicalId(data?.record_a?.canonical_id || '');
        setLoading(false);
      })
      .catch((err) => {
        if (err?.name === 'AbortError') return;
        setError(err?.message || 'Could not load review details.');
        setLoading(false);
      });
    return () => controller.abort();
  }, [reviewId]);

  async function submitAction(action) {
    if (!detail) return;
    const consequential = ['confirm_equivalent', 'keep_separate', 'merge', 'split', 'relink'].includes(action);
    if (consequential && !reason.trim()) {
      setActionError('Enter a brief operator reason before committing a mapping decision.');
      return;
    }
    setSubmitting(true);
    setActionError('');
    try {
      const payload = {
        action,
        reason: reason.trim() || `Operator action: ${action}`,
        expected_revision: detail.expected_revision,
        ...(action === 'relink' && targetCanonicalId.trim() ? { target_canonical_id: targetCanonicalId.trim() } : {}),
      };
      const result = await resolveMatchReview(reviewId, payload);
      setConfirmAction(null);
      setSubmitting(false);
      onResolved(result);
    } catch (err) {
      setActionError(err?.message || 'Could not apply operator decision.');
      setSubmitting(false);
    }
  }

  return (
    <div className="attraction-details-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside className="attraction-details prism-drawer prism-operator-drawer" role="dialog" aria-modal="true" aria-labelledby="operator-review-title">
        <header className="attraction-details__header">
          <div>
            <p className="eyebrow">Side-by-side match review</p>
            <h2 className="attraction-details__title" id="operator-review-title">
              {detail ? `${detail.entity_type.toUpperCase()} · ${detail.review_id}` : `Review ${reviewId}`}
            </h2>
          </div>
          <button type="button" className="btn btn--small" onClick={onClose}>Close</button>
        </header>

        <div className="attraction-details__body">
          {loading && <p role="status">Loading supplier records and matching evidence…</p>}
          {error && <p className="prism-error" role="alert">{error}</p>}

          {detail && !loading && (
            <>
              <section className="attraction-details__section">
                <p className="attraction-details__meta">
                  Status: <strong>{detail.status}</strong> · Priority: <strong>{detail.priority}</strong> ·
                  Proposed: <strong>{detail.matching_evidence?.proposed_classification}</strong> ·
                  Catalogue rev #{detail.catalogue_revision} · Algorithm {detail.matching_evidence?.algorithm_version}
                </p>
                <p>{detail.review_reason}</p>
                {detail.matching_evidence?.reason_codes?.length > 0 && (
                  <div className="prism-chip-row" aria-label="Decision reason codes">
                    {detail.matching_evidence.reason_codes.map((code) => (
                      <span
                        key={code}
                        className={`prism-chip ${code.includes('CONFLICT') || code.includes('DIVERGENCE') ? 'prism-chip--conflict' : code.includes('MISSING') || code.includes('INSUFFICIENT') ? 'prism-chip--unknown' : 'prism-chip--match'}`}
                      >
                        {code}
                      </span>
                    ))}
                  </div>
                )}
              </section>

              <section className="attraction-details__section">
                <h3>Field-by-field record comparison</h3>
                <div className="prism-table-scroll" tabIndex={0}>
                  <table className="prism-table prism-table--compare">
                    <thead>
                      <tr>
                        <th scope="col">Field</th>
                        <th scope="col">Record A ({detail.record_a.supplier})</th>
                        <th scope="col">Record B ({detail.record_b.supplier})</th>
                        <th scope="col">Signal</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(detail.matching_evidence?.field_comparisons || []).map((row) => (
                        <tr key={row.field} className={`prism-cmp-row prism-cmp-row--${row.state}`}>
                          <th scope="row">{row.label}</th>
                          <td>{show(row.left)}</td>
                          <td>{show(row.right)}</td>
                          <td>
                            <span className={`prism-chip prism-chip--${row.state}`}>
                              {STATE_LABELS[row.state] || row.state}
                            </span>
                          </td>
                        </tr>
                      ))}
                      <tr>
                        <th scope="row">External / Offer ID</th>
                        <td><code>{detail.record_a.external_id}</code> / <code>{detail.record_a.offer_id}</code></td>
                        <td><code>{detail.record_b.external_id}</code> / <code>{detail.record_b.offer_id}</code></td>
                        <td>—</td>
                      </tr>
                      <tr>
                        <th scope="row">Current canonical ID</th>
                        <td>
                          <code>{detail.record_a.canonical_id}</code>
                          {detail.record_a.link?.locked_by_operator && <span className="prism-chip prism-chip--match">Locked</span>}
                        </td>
                        <td>
                          <code>{detail.record_b.canonical_id}</code>
                          {detail.record_b.link?.locked_by_operator && <span className="prism-chip prism-chip--match">Locked</span>}
                        </td>
                        <td>{detail.record_a.canonical_id === detail.record_b.canonical_id ? 'Same group' : 'Separate'}</td>
                      </tr>
                      <tr>
                        <th scope="row">All-in offer price</th>
                        <td>{amount(detail.record_a.commercial?.total_price)}</td>
                        <td>{amount(detail.record_b.commercial?.total_price)}</td>
                        <td>Commercial</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="attraction-details__section">
                <h3>Operator matching evidence</h3>
                <p className="attraction-details__meta">
                  Name similarity: {detail.matching_evidence?.name_similarity ?? MISSING} ·
                  Address similarity: {detail.matching_evidence?.address_similarity ?? MISSING} ·
                  Distance: {detail.matching_evidence?.geo_distance_m != null ? `${detail.matching_evidence.geo_distance_m} m` : MISSING} ·
                  Heuristic score: {detail.matching_evidence?.decision_score ?? MISSING}
                </p>
                <p className="attraction-details__note">{detail.matching_evidence?.score_note}</p>
                {detail.matching_evidence?.conflicting_evidence?.length > 0 && (
                  <div className="prism-conflict-box" role="note">
                    <strong>Conflicting evidence</strong>
                    <ul className="results__reasons">
                      {detail.matching_evidence.conflicting_evidence.map((item) => <li key={item}>{item}</li>)}
                    </ul>
                  </div>
                )}
                {detail.matching_evidence?.missing_attributes?.length > 0 && (
                  <p className="attraction-details__meta">
                    Missing attributes: <strong>{detail.matching_evidence.missing_attributes.join(', ')}</strong>
                  </p>
                )}
                {detail.matching_evidence?.fingerprint && (
                  <div className="prism-fingerprint">
                    <p><strong>Experience Fingerprint:</strong> {detail.matching_evidence.fingerprint.result_label}</p>
                    <p className="attraction-details__meta">Shared: {(detail.matching_evidence.fingerprint.shared || []).join('; ') || 'None'}</p>
                    <p className="attraction-details__meta">Different: {(detail.matching_evidence.fingerprint.different || []).join('; ') || 'None'}</p>
                    <p className="attraction-details__meta">Unknown: {(detail.matching_evidence.fingerprint.unknown || []).join('; ') || 'None'}</p>
                  </div>
                )}
                {detail.affected_itineraries?.length > 0 && (
                  <p className="attraction-details__note">
                    Note: {detail.affected_itineraries.length} saved itinerary snapshot(s) reference these offers and will be flagged for quote revalidation (historical totals stay untouched).
                  </p>
                )}

                <details className="prism-details">
                  <summary>Raw source provenance & decision history</summary>
                  <p className="attraction-details__meta">
                    Record A raw run: {detail.record_a.raw_provenance?.run_id || MISSING} ·
                    Record B raw run: {detail.record_b.raw_provenance?.run_id || MISSING}
                  </p>
                  <ul className="results__reasons">
                    {(detail.decision_history || []).map((d) => (
                      <li key={d.decision_id}>
                        v{d.decision_version} [{d.decision_source}] → {d.classification} ({d.reviewer_id || 'algorithm'}) · {d.decided_at}
                      </li>
                    ))}
                  </ul>
                </details>
              </section>

              <section className="attraction-details__section">
                <h3>Operator decision</h3>
                <div className="field">
                  <label className="field__label" htmlFor="operator-reason-input">Decision reason (required for mapping changes)</label>
                  <textarea
                    id="operator-reason-input"
                    className="field__control"
                    rows={2}
                    value={reason}
                    disabled={submitting}
                    placeholder="Explain the verified evidence supporting your decision…"
                    onChange={(e) => { setReason(e.target.value); setActionError(''); }}
                  />
                </div>
                {confirmAction === 'relink' && (
                  <div className="field" style={{ marginTop: '0.5rem' }}>
                    <label className="field__label" htmlFor="operator-relink-target">Target canonical ID for Record B</label>
                    <input
                      id="operator-relink-target"
                      className="field__control"
                      value={targetCanonicalId}
                      onChange={(e) => setTargetCanonicalId(e.target.value)}
                    />
                  </div>
                )}
                {actionError && <p className="prism-error" role="alert">{actionError}</p>}

                <div className="prism-buttons" style={{ marginTop: '0.75rem' }}>
                  <button type="button" className="btn btn--primary btn--small" disabled={submitting} onClick={() => setConfirmAction('confirm_equivalent')}>
                    Confirm equivalent / Merge
                  </button>
                  <button type="button" className="btn btn--small" disabled={submitting} onClick={() => setConfirmAction('keep_separate')}>
                    Keep separate
                  </button>
                  {detail.record_a.canonical_id === detail.record_b.canonical_id && (
                    <button type="button" className="btn btn--small" disabled={submitting} onClick={() => setConfirmAction('split')}>
                      Split group
                    </button>
                  )}
                  <button type="button" className="btn btn--small" disabled={submitting} onClick={() => setConfirmAction('relink')}>
                    Relink Record B
                  </button>
                  <button type="button" className="btn btn--small" disabled={submitting} onClick={() => submitAction('mark_unresolved')}>
                    Mark unresolved
                  </button>
                  <button type="button" className="btn btn--small" disabled={submitting} onClick={() => submitAction('defer_review')}>
                    Defer review
                  </button>
                </div>

                {confirmAction && (
                  <div className="prism-confirm-bar" role="region" aria-label="Confirm operator action">
                    <p>
                      Commit <strong>{confirmAction.replace('_', ' ')}</strong> at catalogue rev #{detail.expected_revision}?
                      This locks both supplier mappings against silent re-ingestion overwrite and records an audit event.
                    </p>
                    <div className="prism-buttons">
                      <button type="button" className="btn btn--primary btn--small" disabled={submitting} onClick={() => submitAction(confirmAction)}>
                        {submitting ? 'Applying…' : 'Confirm & commit'}
                      </button>
                      <button type="button" className="btn btn--small" disabled={submitting} onClick={() => setConfirmAction(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
