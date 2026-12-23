import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import {
  getMatchReviewQueue,
  getOperatorEntities,
  getOperatorHistory,
  getOperatorOverview,
  mergeOperatorEntities,
  reverseOperatorDecision,
  splitOperatorEntity,
} from '../../services/prismApi.js';
import { journeyHref, useJourney } from '../../state/journey.js';
import OperatorReviewDetail from './OperatorReviewDetail.jsx';
import './Prism.css';

const SupplierIntelligenceLab = lazy(() => import('./SupplierIntelligenceLab.jsx'));
const KnowledgeGraphPanel = lazy(() => import('./KnowledgeGraphPanel.jsx'));
const SupplierConnectivityPanel = lazy(() => import('./SupplierConnectivityPanel.jsx'));
const TrustRadarPanel = lazy(() => import('./TrustRadarPanel.jsx'));

const PAGE_SIZE = 10;

export function OperatorHeader() {
  const { pkg } = useJourney();
  return (
    <section className="planner prism-operator-hero" id="planner" aria-labelledby="operator-console-title">
      <div className="planner__head">
        <div>
          <p className="eyebrow">TBO Inventory Operations</p>
          <h2 className="planner__title" id="operator-console-title">Inventory Operator Console & Match Review</h2>
          <p className="results__muted">
            Inspect uncertain hotel, room, and experience matches, resolve contradictions transactionally with operator locks,
            and audit every mapping revision against the live canonical SQLite catalogue.
          </p>
          <p>
            These matches decide which suppliers are compared on every other page:{' '}
            <a className="link-button" href={journeyHref('sightseeing')}>Sightseeing</a> · <a className="link-button" href={journeyHref('prism')}>Hotels &amp; stays</a> ·{' '}
            <a className="link-button" href={journeyHref('legacy')}>{pkg ? `Your ${pkg.country} holiday` : 'Build my holiday'}</a>
          </p>
        </div>
      </div>
    </section>
  );
}

export function OperatorWorkspace() {
  const [tab, setTab] = useState('queue'); // 'queue' | 'entities' | 'history'
  const [overview, setOverview] = useState(null);
  const [queue, setQueue] = useState({ items: [], total: 0, available_filters: {} });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [selectedReviewId, setSelectedReviewId] = useState(null);

  // Filters & pagination for review queue
  const [filters, setFilters] = useState({
    destination: '',
    supplier: '',
    entity_type: 'all',
    status: 'pending',
    contradiction_type: '',
    data_quality_issue: '',
    q: '',
  });
  const [page, setPage] = useState(0);

  // Canonical entities browser state (Merge / Split)
  const [entityType, setEntityType] = useState('hotel');
  const [entitySearch, setEntitySearch] = useState('');
  const [entities, setEntities] = useState({ items: [], total: 0, catalogue_revision: 0 });
  const [splitTarget, setSplitTarget] = useState(null);
  const [splitOfferIds, setSplitOfferIds] = useState([]);
  const [mergeSource, setMergeSource] = useState('');
  const [mergeTarget, setMergeTarget] = useState('');
  const [entityReason, setEntityReason] = useState('');
  const [entityError, setEntityError] = useState('');
  const [entityBusy, setEntityBusy] = useState(false);

  // Audit history & reversal state
  const [history, setHistory] = useState({ items: [], total: 0, catalogue_revision: 0 });
  const [reverseTarget, setReverseTarget] = useState(null);
  const [reverseReason, setReverseReason] = useState('');
  const [reverseError, setReverseError] = useState('');

  const refreshOverviewAndQueue = useCallback((signal) => {
    setLoading(true);
    setError('');
    const query = {
      status: filters.status,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
      ...(filters.destination && { destination: filters.destination }),
      ...(filters.supplier && { supplier: filters.supplier }),
      ...(filters.entity_type !== 'all' && { entity_type: filters.entity_type }),
      ...(filters.contradiction_type && { contradiction_type: filters.contradiction_type }),
      ...(filters.data_quality_issue && { data_quality_issue: filters.data_quality_issue }),
      ...(filters.q.trim() && { q: filters.q.trim() }),
    };
    Promise.all([
      getOperatorOverview({ signal }),
      getMatchReviewQueue(query, { signal }),
    ])
      .then(([ov, qData]) => {
        setOverview(ov);
        setQueue(qData);
        setLoading(false);
      })
      .catch((err) => {
        if (err?.name === 'AbortError') return;
        setError(err?.message || 'Could not load operator console data.');
        setLoading(false);
      });
  }, [filters, page]);

  useEffect(() => {
    const controller = new AbortController();
    refreshOverviewAndQueue(controller.signal);
    return () => controller.abort();
  }, [refreshOverviewAndQueue]);

  const loadEntities = useCallback((signal) => {
    getOperatorEntities({ entity_type: entityType, q: entitySearch.trim() || undefined, limit: 15, offset: 0 }, { signal })
      .then((data) => setEntities(data))
      .catch((err) => { if (err?.name !== 'AbortError') setEntityError(err?.message || 'Could not load canonical groups.'); });
  }, [entityType, entitySearch]);

  const loadHistory = useCallback((signal) => {
    getOperatorHistory({ limit: 30, offset: 0, signal })
      .then((data) => setHistory(data))
      .catch((err) => { if (err?.name !== 'AbortError') setReverseError(err?.message || 'Could not load decision history.'); });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    if (tab === 'entities') loadEntities(controller.signal);
    if (tab === 'history') loadHistory(controller.signal);
    return () => controller.abort();
  }, [tab, loadEntities, loadHistory]);

  function handleResolved(result) {
    setSelectedReviewId(null);
    const revalNote = result.itineraries_requiring_revalidation?.length
      ? ` · ${result.itineraries_requiring_revalidation.length} saved itinerary snapshot(s) flagged for revalidation`
      : '';
    setNotice(`Committed "${result.action}" on ${result.review_id} (catalogue rev #${result.catalogue_revision}${revalNote}).`);
    refreshOverviewAndQueue();
    if (tab === 'history') loadHistory();
  }

  async function handleMerge(event) {
    event.preventDefault();
    if (!mergeSource || !mergeTarget || !entityReason.trim()) {
      setEntityError('Select both source and target canonical IDs and provide a reason.');
      return;
    }
    setEntityBusy(true);
    setEntityError('');
    try {
      const res = await mergeOperatorEntities({
        entity_type: entityType,
        source_canonical_id: mergeSource,
        target_canonical_id: mergeTarget,
        reason: entityReason.trim(),
        expected_revision: overview?.catalogue_revision ?? entities.catalogue_revision,
      });
      setNotice(`Merged ${res.source_canonical_id} into ${res.target_canonical_id} (catalogue rev #${res.catalogue_revision}).`);
      setMergeSource('');
      setMergeTarget('');
      setEntityReason('');
      refreshOverviewAndQueue();
      loadEntities();
    } catch (err) {
      setEntityError(err?.message || 'Merge failed.');
    } finally {
      setEntityBusy(false);
    }
  }

  async function handleSplit(event) {
    event.preventDefault();
    if (!splitTarget || !splitOfferIds.length || !entityReason.trim()) {
      setEntityError('Select a subset of offers to split and provide a reason.');
      return;
    }
    setEntityBusy(true);
    setEntityError('');
    try {
      const res = await splitOperatorEntity({
        entity_type: entityType,
        canonical_id: splitTarget.id,
        offer_ids: splitOfferIds,
        reason: entityReason.trim(),
        expected_revision: overview?.catalogue_revision ?? entities.catalogue_revision,
      });
      setNotice(`Split ${res.moved_offer_ids.length} offer(s) into new entity ${res.new_canonical_id} (catalogue rev #${res.catalogue_revision}).`);
      setSplitTarget(null);
      setSplitOfferIds([]);
      setEntityReason('');
      refreshOverviewAndQueue();
      loadEntities();
    } catch (err) {
      setEntityError(err?.message || 'Split failed.');
    } finally {
      setEntityBusy(false);
    }
  }

  async function handleReverse(auditId) {
    if (!reverseReason.trim()) {
      setReverseError('Enter a reason for reversing this decision.');
      return;
    }
    setReverseError('');
    try {
      const res = await reverseOperatorDecision(auditId, {
        reason: reverseReason.trim(),
        expected_revision: overview?.catalogue_revision ?? history.catalogue_revision,
      });
      setNotice(`Reversed audit #${auditId} (new audit #${res.audit_id}, catalogue rev #${res.catalogue_revision}).`);
      setReverseTarget(null);
      setReverseReason('');
      refreshOverviewAndQueue();
      loadHistory();
    } catch (err) {
      setReverseError(err?.message || 'Could not reverse decision.');
    }
  }

  const counts = overview?.counts;
  const dq = overview?.data_quality;
  const pageCount = Math.max(1, Math.ceil((queue.total || 0) / PAGE_SIZE));

  return (
    <section className="results prism-results prism-operator" id="operator-workspace" aria-label="Inventory Operator Workspace">
      <div className="pkg">
        {notice && <p className="change-notice" role="status">{notice}</p>}
        {error && <p className="prism-error" role="alert">{error}</p>}

        {/* Overview Metrics Strip (Section 14) */}
        <section className="prism-operator-stats" aria-label="Inventory health overview">
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Pending reviews</span>
            <strong className="prism-stat-card__value">{counts?.pending_reviews ?? '—'}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Uncertain hotels</span>
            <strong className="prism-stat-card__value">{counts?.uncertain_hotels ?? '—'}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Uncertain rooms</span>
            <strong className="prism-stat-card__value">{counts?.uncertain_rooms ?? '—'}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Uncertain experiences</span>
            <strong className="prism-stat-card__value">{counts?.uncertain_experiences ?? '—'}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Quarantined rows</span>
            <strong className="prism-stat-card__value">{counts?.quarantined_records ?? '—'}</strong>
          </div>
          <div className="prism-stat-card">
            <span className="prism-stat-card__label">Resolved / Locked</span>
            <strong className="prism-stat-card__value">{counts ? `${counts.resolved_reviews} / ${counts.locked_mappings}` : '—'}</strong>
          </div>
        </section>

        {overview && (
          <details className="prism-details" style={{ marginBottom: '1rem' }}>
            <summary>
              Data quality, quarantine log & authorization (Catalogue rev #{overview.catalogue_revision} · {overview.authorization?.mode})
            </summary>
            <p className="attraction-details__meta">
              Missing hotel coordinates: {dq?.missing_coordinates ?? 0} ·
              Missing hotel addresses: {dq?.missing_address ?? 0} ·
              Incomplete room attributes: {dq?.missing_room_attributes ?? 0} ·
              Incomplete experience inclusions: {dq?.incomplete_experience_inclusions ?? 0} ·
              Saved itineraries needing revalidation: {counts?.itineraries_requiring_revalidation ?? 0}
            </p>
            <p className="attraction-details__note">{overview.authorization?.documentation}</p>
            {overview.recent_quarantine?.length > 0 && (
              <>
                <h4>Quarantined supplier records ({overview.recent_quarantine.length})</h4>
                <ul className="results__reasons">
                  {overview.recent_quarantine.map((q) => (
                    <li key={q.id}>
                      [{q.kind}] {q.supplier || 'Unknown supplier'} · <code>{q.external_id || 'no-id'}</code> — {q.reason_codes.join(', ')}: {q.messages.join(' ')}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </details>
        )}

        {/* View Switcher */}
        <div className="prism-buttons" role="tablist" aria-label="Operator sections" style={{ marginBottom: '1rem' }}>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'queue'} aria-pressed={tab === 'queue'} onClick={() => setTab('queue')}>
            Review queue ({counts?.pending_reviews ?? 0})
          </button>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'entities'} aria-pressed={tab === 'entities'} onClick={() => setTab('entities')}>
            Canonical groups (Merge / Split)
          </button>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'history'} aria-pressed={tab === 'history'} onClick={() => setTab('history')}>
            Decision & reversal history
          </button>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'lab'} aria-pressed={tab === 'lab'} onClick={() => setTab('lab')}>
            Intelligence Lab
          </button>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'trust'} aria-pressed={tab === 'trust'} onClick={() => setTab('trust')}>
            Trust Radar
          </button>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'graph'} aria-pressed={tab === 'graph'} onClick={() => setTab('graph')}>
            Knowledge Graph
          </button>
          <button type="button" className="btn btn--small" role="tab" aria-selected={tab === 'connectors'} aria-pressed={tab === 'connectors'} onClick={() => setTab('connectors')}>
            Connectors
          </button>
        </div>

        {/* TAB 1: Review Queue (Section 15) */}
        {tab === 'queue' && (
          <div>
            <div className="prism-operator-filters">
              <div className="field">
                <label className="field__label" htmlFor="op-filter-status">Status</label>
                <select id="op-filter-status" className="field__control" value={filters.status} onChange={(e) => { setFilters((f) => ({ ...f, status: e.target.value })); setPage(0); }}>
                  <option value="pending">Pending</option>
                  <option value="resolved">Resolved</option>
                  <option value="deferred">Deferred</option>
                  <option value="unresolved">Unresolved</option>
                  <option value="all">All</option>
                </select>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="op-filter-type">Entity type</label>
                <select id="op-filter-type" className="field__control" value={filters.entity_type} onChange={(e) => { setFilters((f) => ({ ...f, entity_type: e.target.value })); setPage(0); }}>
                  <option value="all">All types</option>
                  <option value="hotel">Hotel</option>
                  <option value="room">Room</option>
                  <option value="experience">Experience</option>
                </select>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="op-filter-dest">Destination</label>
                <select id="op-filter-dest" className="field__control" value={filters.destination} onChange={(e) => { setFilters((f) => ({ ...f, destination: e.target.value })); setPage(0); }}>
                  <option value="">All destinations</option>
                  {(queue.available_filters?.destinations || []).map((d) => <option key={d} value={d}>{d}</option>)}
                </select>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="op-filter-sup">Supplier</label>
                <select id="op-filter-sup" className="field__control" value={filters.supplier} onChange={(e) => { setFilters((f) => ({ ...f, supplier: e.target.value })); setPage(0); }}>
                  <option value="">All suppliers</option>
                  {(queue.available_filters?.suppliers || []).map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="op-filter-conflict">Contradiction</label>
                <select id="op-filter-conflict" className="field__control" value={filters.contradiction_type} onChange={(e) => { setFilters((f) => ({ ...f, contradiction_type: e.target.value })); setPage(0); }}>
                  <option value="">Any</option>
                  {(queue.available_filters?.contradiction_types || []).map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="op-filter-q">Search</label>
                <input id="op-filter-q" type="search" className="field__control" placeholder="Property, supplier, code…" value={filters.q} onChange={(e) => { setFilters((f) => ({ ...f, q: e.target.value })); setPage(0); }} />
              </div>
            </div>

            {loading && <p role="status">Loading match review queue…</p>}
            {!loading && !queue.items.length && (
              <p className="attraction-details__note">No review items match the active filters.</p>
            )}
            {!loading && queue.items.length > 0 && (
              <div className="prism-table-scroll" tabIndex={0}>
                <table className="prism-table">
                  <thead>
                    <tr>
                      <th scope="col">Entity</th>
                      <th scope="col">Record A vs Record B</th>
                      <th scope="col">Destination</th>
                      <th scope="col">Signals & Missing</th>
                      <th scope="col">Status</th>
                      <th scope="col">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {queue.items.map((item) => (
                      <tr key={item.review_id}>
                        <td>
                          <strong>{item.entity_type}</strong>
                          <div className="attraction-details__meta">{item.priority} · {item.match_classification}</div>
                        </td>
                        <td>
                          <div><strong>{item.left_summary?.name}</strong> ({item.left_summary?.supplier})</div>
                          <div>vs <strong>{item.right_summary?.name}</strong> ({item.right_summary?.supplier})</div>
                          <div className="attraction-details__meta">{item.review_reason}</div>
                        </td>
                        <td>{item.destination}</td>
                        <td>
                          <div className="prism-chip-row">
                            {(item.contradiction_codes || []).slice(0, 3).map((c) => (
                              <span key={c} className="prism-chip prism-chip--conflict">{c}</span>
                            ))}
                            {(item.missing_attributes || []).slice(0, 2).map((m) => (
                              <span key={m} className="prism-chip prism-chip--unknown">missing: {m}</span>
                            ))}
                          </div>
                        </td>
                        <td>{item.status}</td>
                        <td>
                          <button type="button" className="btn btn--small" onClick={() => setSelectedReviewId(item.review_id)}>
                            Inspect
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {pageCount > 1 && (
              <div className="prism-buttons" style={{ marginTop: '0.75rem' }}>
                <button type="button" className="btn btn--small" disabled={page === 0} onClick={() => setPage((p) => Math.max(0, p - 1))}>Previous</button>
                <span className="attraction-details__meta">Page {page + 1} of {pageCount} ({queue.total} total)</span>
                <button type="button" className="btn btn--small" disabled={page >= pageCount - 1} onClick={() => setPage((p) => p + 1)}>Next</button>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: Canonical Groups — Direct Merge / Split */}
        {tab === 'entities' && (
          <div>
            <div className="prism-operator-filters">
              <div className="field">
                <label className="field__label" htmlFor="op-ent-type">Entity type</label>
                <select id="op-ent-type" className="field__control" value={entityType} onChange={(e) => { setEntityType(e.target.value); setSplitTarget(null); }}>
                  <option value="hotel">Canonical hotels</option>
                  <option value="experience">Canonical experiences</option>
                </select>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="op-ent-search">Filter canonical groups</label>
                <input id="op-ent-search" type="search" className="field__control" placeholder="Name or canonical ID…" value={entitySearch} onChange={(e) => setEntitySearch(e.target.value)} />
              </div>
            </div>

            {entityError && <p className="prism-error" role="alert">{entityError}</p>}

            <form className="prism-operator-panel" onSubmit={handleMerge}>
              <h3>Merge two compatible canonical groups</h3>
              <div className="prism-operator-filters">
                <div className="field">
                  <label className="field__label" htmlFor="op-merge-src">Source canonical ID (moves into target)</label>
                  <input id="op-merge-src" className="field__control" value={mergeSource} onChange={(e) => setMergeSource(e.target.value)} placeholder="hotel-..." />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="op-merge-tgt">Target canonical ID</label>
                  <input id="op-merge-tgt" className="field__control" value={mergeTarget} onChange={(e) => setMergeTarget(e.target.value)} placeholder="hotel-..." />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="op-entity-reason">Operator reason</label>
                  <input id="op-entity-reason" className="field__control" value={entityReason} onChange={(e) => setEntityReason(e.target.value)} placeholder="Verified same physical property…" />
                </div>
              </div>
              <button type="submit" className="btn btn--small btn--primary" disabled={entityBusy}>Merge groups</button>
            </form>

            {splitTarget && (
              <form className="prism-operator-panel" onSubmit={handleSplit}>
                <h3>Split offers from {splitTarget.name} (<code>{splitTarget.id}</code>)</h3>
                <p className="attraction-details__meta">Select a strict subset of offers to move into a new canonical group (all supplier offers are preserved):</p>
                <div className="prism-checks" style={{ marginBottom: '0.5rem' }}>
                  {(splitTarget.offers || []).map((o) => (
                    <label key={o.offer_id}>
                      <input
                        type="checkbox"
                        checked={splitOfferIds.includes(o.offer_id)}
                        onChange={(e) => setSplitOfferIds((prev) => e.target.checked ? [...prev, o.offer_id] : prev.filter((id) => id !== o.offer_id))}
                      />
                      {o.offer_id} ({o.supplier})
                    </label>
                  ))}
                </div>
                <div className="field" style={{ marginBottom: '0.5rem' }}>
                  <label className="field__label" htmlFor="op-split-reason">Split reason</label>
                  <input id="op-split-reason" className="field__control" value={entityReason} onChange={(e) => setEntityReason(e.target.value)} placeholder="Distinct building / street number…" />
                </div>
                <div className="prism-buttons">
                  <button type="submit" className="btn btn--small btn--primary" disabled={entityBusy}>Commit split</button>
                  <button type="button" className="btn btn--small" onClick={() => { setSplitTarget(null); setSplitOfferIds([]); }}>Cancel</button>
                </div>
              </form>
            )}

            <div className="prism-table-scroll" tabIndex={0}>
              <table className="prism-table">
                <thead>
                  <tr>
                    <th scope="col">Canonical entity</th>
                    <th scope="col">Destination</th>
                    <th scope="col">Offers</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(entities.items || []).map((ent) => (
                    <tr key={ent.id}>
                      <td>
                        <strong>{ent.name}</strong>
                        <div className="attraction-details__meta"><code>{ent.id}</code></div>
                      </td>
                      <td>{ent.destination}</td>
                      <td>{ent.offer_count}</td>
                      <td>
                        <div className="prism-buttons">
                          {ent.offer_count > 1 && (
                            <button type="button" className="btn btn--small" onClick={() => { setSplitTarget(ent); setSplitOfferIds([]); setEntityError(''); }}>
                              Split
                            </button>
                          )}
                          <button type="button" className="btn btn--small" onClick={() => setMergeSource(ent.id)}>Set as source</button>
                          <button type="button" className="btn btn--small" onClick={() => setMergeTarget(ent.id)}>Set as target</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB 3: Audit & Reversal History (Section 20) */}
        {tab === 'history' && (
          <div>
            {reverseError && <p className="prism-error" role="alert">{reverseError}</p>}
            {!history.items?.length ? (
              <p className="attraction-details__note">No operator mapping decisions recorded yet.</p>
            ) : (
              <div className="prism-table-scroll" tabIndex={0}>
                <table className="prism-table">
                  <thead>
                    <tr>
                      <th scope="col">Audit #</th>
                      <th scope="col">Action & Actor</th>
                      <th scope="col">Reason</th>
                      <th scope="col">Affected offers</th>
                      <th scope="col">Reversal</th>
                    </tr>
                  </thead>
                  <tbody>
                    {history.items.map((row) => (
                      <tr key={row.audit_id}>
                        <td>#{row.audit_id}<div className="attraction-details__meta">rev #{row.catalogue_revision ?? '—'}</div></td>
                        <td><strong>{row.action}</strong><div className="attraction-details__meta">{row.actor} · {row.created_at}</div></td>
                        <td>{row.reason || '—'}</td>
                        <td><code>{(row.affected_offer_ids || []).join(', ') || row.entity_id}</code></td>
                        <td>
                          {row.reversible ? (
                            reverseTarget === row.audit_id ? (
                              <div className="prism-buttons">
                                <input className="field__control" placeholder="Reversal reason…" value={reverseReason} onChange={(e) => setReverseReason(e.target.value)} />
                                <button type="button" className="btn btn--small btn--primary" onClick={() => handleReverse(row.audit_id)}>Confirm reverse</button>
                                <button type="button" className="btn btn--small" onClick={() => setReverseTarget(null)}>Cancel</button>
                              </div>
                            ) : (
                              <button type="button" className="btn btn--small" onClick={() => { setReverseTarget(row.audit_id); setReverseReason(''); setReverseError(''); }}>
                                Reverse decision
                              </button>
                            )
                          ) : (
                            <span className="attraction-details__meta">{row.reversal_blocked_reason || 'Not reversible'}</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* TAB 4: Supplier Intelligence Lab & Evaluation (Feature #18/#24/#28, lazy-loaded) */}
        {tab === 'lab' && (
          <Suspense fallback={<p className="results__muted" role="status">Loading Supplier Intelligence Lab…</p>}>
            <SupplierIntelligenceLab onNotice={setNotice} />
          </Suspense>
        )}

        {/* TAB 5: Dedicated Supplier Trust Radar Dashboard (Feature #15, lazy-loaded) */}
        {tab === 'trust' && (
          <Suspense fallback={<p className="results__muted" role="status">Loading Supplier Trust Radar…</p>}>
            <TrustRadarPanel />
          </Suspense>
        )}

        {/* TAB 6: Travel Knowledge Graph Explorer (Feature #29, lazy-loaded) */}
        {tab === 'graph' && (
          <Suspense fallback={<p className="results__muted" role="status">Loading Travel Knowledge Graph…</p>}>
            <KnowledgeGraphPanel />
          </Suspense>
        )}

        {/* TAB 6: Multi-Supplier Connectivity Framework (Feature #26, lazy-loaded) */}
        {tab === 'connectors' && (
          <Suspense fallback={<p className="results__muted" role="status">Loading Supplier Connectors…</p>}>
            <SupplierConnectivityPanel onNotice={setNotice} />
          </Suspense>
        )}
      </div>

      {selectedReviewId && (
        <OperatorReviewDetail
          reviewId={selectedReviewId}
          onClose={() => setSelectedReviewId(null)}
          onResolved={handleResolved}
        />
      )}
    </section>
  );
}
