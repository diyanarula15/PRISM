import { memo, useCallback, useEffect, useState } from 'react';
import {
  getKnowledgeGraphNeighborhood,
  queryKnowledgeGraphPaths,
} from '../../services/prismApi.js';
import { amount, MISSING } from './prismFormat.js';

const DESTINATIONS = ['Bali', 'Bangkok', 'Dubai', 'Jaipur', 'Singapore', 'Tokyo'];
const INTEREST_OPTIONS = ['nature', 'culture', 'food', 'history', 'adventure', 'relaxation', 'wellness', 'shopping', 'architecture'];

function RadialNeighborhoodSvg({ neighborhood }) {
  const nodes = neighborhood?.nodes ?? [];
  const edges = neighborhood?.edges ?? [];
  const center = nodes.find((n) => n.is_center) || nodes[0];
  const spokes = nodes.filter((n) => !n.is_center).slice(0, 12);
  if (!center) return null;

  const width = 560;
  const height = 270;
  const cx = width / 2;
  const cy = height / 2;
  const rx = 205;
  const ry = 98;

  const positions = new Map([[`${center.type}:${center.id}`, { x: cx, y: cy }]]);
  spokes.forEach((node, idx) => {
    const angle = (2 * Math.PI * idx) / Math.max(1, spokes.length) - Math.PI / 2;
    positions.set(`${node.type}:${node.id}`, {
      x: cx + rx * Math.cos(angle),
      y: cy + ry * Math.sin(angle),
    });
  });

  const relByNode = new Map();
  for (const e of edges) {
    const sk = `${e.source_entity_type}:${e.source_entity_id}`;
    const tk = `${e.target_entity_type}:${e.target_entity_id}`;
    if (sk === `${center.type}:${center.id}`) relByNode.set(tk, e.relationship_type);
    else if (tk === `${center.type}:${center.id}`) relByNode.set(sk, e.relationship_type);
  }

  return (
    <div className="prism-kg-svg-wrap" role="img" aria-label={`Focused knowledge graph neighborhood for ${center.label}`}>
      <svg viewBox={`0 0 ${width} ${height}`} className="prism-kg-svg">
        {spokes.map((node) => {
          const key = `${node.type}:${node.id}`;
          const pos = positions.get(key);
          const rel = relByNode.get(key) || 'LINKED';
          const mx = (cx + pos.x) / 2;
          const my = (cy + pos.y) / 2;
          return (
            <g key={`edge-${key}`}>
              <line x1={cx} y1={cy} x2={pos.x} y2={pos.y} className="prism-kg-edge" />
              <text x={mx} y={my - 3} textAnchor="middle" className="prism-kg-rel">{rel}</text>
            </g>
          );
        })}
        {spokes.map((node) => {
          const key = `${node.type}:${node.id}`;
          const pos = positions.get(key);
          const short = node.label.length > 22 ? `${node.label.slice(0, 20)}…` : node.label;
          return (
            <g key={`node-${key}`}>
              <circle cx={pos.x} cy={pos.y} r="10" className="prism-kg-node" />
              <text x={pos.x} y={pos.y + 22} textAnchor="middle" className="prism-kg-label">{short}</text>
            </g>
          );
        })}
        <g>
          <circle cx={cx} cy={cy} r="16" className="prism-kg-node prism-kg-node--center" />
          <text x={cx} y={cy + 30} textAnchor="middle" className="prism-kg-label prism-kg-label--center">
            {center.label.length > 28 ? `${center.label.slice(0, 26)}…` : center.label}
          </text>
        </g>
      </svg>
    </div>
  );
}

const KnowledgeGraphPanel = memo(function KnowledgeGraphPanel() {
  const [destination, setDestination] = useState('Bali');
  const [selectedInterest, setSelectedInterest] = useState('culture');
  const [refundableOnly, setRefundableOnly] = useState(true);
  const [maxMinutes, setMaxMinutes] = useState(35);
  const [minAttractions, setMinAttractions] = useState(2);

  const [pathsData, setPathsData] = useState(null);
  const [pathsLoading, setPathsLoading] = useState(true);
  const [pathsError, setPathsError] = useState('');

  const [neighborhood, setNeighborhood] = useState(null);
  const [nbLoading, setNbLoading] = useState(false);

  const runPathQuery = useCallback((signal) => {
    setPathsLoading(true);
    setPathsError('');
    queryKnowledgeGraphPaths(
      {
        destination,
        interests: selectedInterest ? [selectedInterest] : [],
        refundable_only: refundableOnly,
        max_minutes: maxMinutes,
        min_attractions: minAttractions,
        limit: 10,
      },
      { signal },
    )
      .then((res) => {
        setPathsData(res);
        setPathsLoading(false);
        const first = res?.candidates?.[0];
        if (first) {
          setNbLoading(true);
          getKnowledgeGraphNeighborhood({ entity_type: 'hotel', entity_id: first.canonical_id, limit: 30 }, { signal })
            .then((nb) => { setNeighborhood(nb); setNbLoading(false); })
            .catch(() => setNbLoading(false));
        } else {
          setNeighborhood(null);
        }
      })
      .catch((err) => {
        if (err?.name === 'AbortError') return;
        setPathsError(err?.message || 'Could not query Travel Knowledge Graph paths.');
        setPathsLoading(false);
      });
  }, [destination, selectedInterest, refundableOnly, maxMinutes, minAttractions]);

  useEffect(() => {
    const controller = new AbortController();
    runPathQuery(controller.signal);
    return () => controller.abort();
  }, [runPathQuery]);

  function inspectEntity(entityType, entityId) {
    setNbLoading(true);
    getKnowledgeGraphNeighborhood({ entity_type: entityType, entity_id: entityId, limit: 35 })
      .then((nb) => { setNeighborhood(nb); setNbLoading(false); })
      .catch(() => setNbLoading(false));
  }

  return (
    <div className="prism-lab" aria-label="Travel Knowledge Graph Explorer">
      <section className="prism-lab-section">
        <p className="eyebrow">Feature #29 · Relational Derived Travel Knowledge Graph (Playbook §16)</p>
        <h3>Cross-category path query &amp; focused neighborhood explorer</h3>
        <p className="attraction-details__meta">
          Live relational queries over <code>prism_knowledge_graph_edges</code> (11 canonical edge types) + persisted route estimates.
          Operator merges, splits, and relinks invalidate old edges immediately. Graph paths never imply unverified inclusions or live availability (AC-29.03).
        </p>

        <div className="prism-operator-filters" style={{ marginTop: '0.75rem' }}>
          <div className="field">
            <label className="field__label" htmlFor="kg-dest">Destination</label>
            <select id="kg-dest" className="field__control" value={destination} onChange={(e) => setDestination(e.target.value)}>
              {DESTINATIONS.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </div>
          <div className="field">
            <label className="field__label" htmlFor="kg-interest">Preferred attraction interest</label>
            <select id="kg-interest" className="field__control" value={selectedInterest} onChange={(e) => setSelectedInterest(e.target.value)}>
              <option value="">Any interest</option>
              {INTEREST_OPTIONS.map((tag) => <option key={tag} value={tag}>{tag}</option>)}
            </select>
          </div>
          <div className="field">
            <label className="field__label" htmlFor="kg-mins">Max transit (min)</label>
            <input id="kg-mins" type="number" min="10" max="120" step="5" className="field__control" value={maxMinutes} onChange={(e) => setMaxMinutes(Number(e.target.value) || 35)} />
          </div>
          <div className="field">
            <label className="field__label" htmlFor="kg-min-att">Min nearby attractions</label>
            <input id="kg-min-att" type="number" min="1" max="8" className="field__control" value={minAttractions} onChange={(e) => setMinAttractions(Number(e.target.value) || 2)} />
          </div>
          <label className="prism-dna-check" style={{ alignSelf: 'end', paddingBottom: '0.35rem' }}>
            <input type="checkbox" checked={refundableOnly} onChange={(e) => setRefundableOnly(e.target.checked)} />
            <span>Refundable offers only</span>
          </label>
        </div>
      </section>

      {pathsError && <p className="prism-error" role="alert">{pathsError}</p>}

      {/* Cross-category Path Results (FR-29.02) */}
      <section className="prism-lab-section" aria-label="Knowledge graph path results">
        <h4>
          Matching hotels with verified relationship paths
          {pathsData ? ` (${pathsData.total_matches} matches · catalogue rev #${pathsData.catalogue_revision})` : ''}
        </h4>
        {pathsLoading ? (
          <p className="results__muted" role="status">Querying knowledge graph paths…</p>
        ) : !pathsData?.candidates?.length ? (
          <p className="attraction-details__note">No hotels matched these graph path criteria. Try increasing max transit minutes or lowering minimum attractions.</p>
        ) : (
          <div className="prism-table-scroll" role="region" aria-label="Knowledge graph hotel paths" tabIndex={0}>
            <table className="prism-table">
              <thead>
                <tr>
                  <th>Canonical Hotel</th>
                  <th>Suppliers &amp; Offers</th>
                  <th>Nearby Attractions</th>
                  <th>Concrete Relationship Paths (Provenance)</th>
                  <th>Inspect</th>
                </tr>
              </thead>
              <tbody>
                {pathsData.candidates.map((cand) => (
                  <tr key={cand.canonical_id}>
                    <td>
                      <strong>{cand.canonical_name}</strong>
                      <div className="attraction-details__meta">
                        {cand.property_type} · {cand.quality_rating ? `${cand.quality_rating}/5` : MISSING} · from {amount(cand.min_sample_price_inr)}
                      </div>
                    </td>
                    <td>{cand.suppliers.length} supplier(s) · {cand.matching_offer_count} offer(s)</td>
                    <td><strong>{cand.nearby_attraction_count}</strong> within {maxMinutes}m</td>
                    <td>
                      <ul className="results__reasons" style={{ margin: 0 }}>
                        {cand.relationship_paths.slice(0, 3).map((path) => <li key={path}>{path}</li>)}
                      </ul>
                    </td>
                    <td>
                      <button type="button" className="btn btn--small" onClick={() => inspectEntity('hotel', cand.canonical_id)}>
                        Focus neighborhood
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {pathsData?.disclaimer && <p className="attraction-details__meta" style={{ marginTop: '0.45rem' }}>{pathsData.disclaimer}</p>}
      </section>

      {/* Focused Neighborhood Visualization (FR-29.04 — never a decorative full-graph hairball!) */}
      <section className="prism-lab-section" aria-label="Focused entity neighborhood">
        <h4>
          Focused entity neighborhood
          {neighborhood?.center ? `: ${neighborhood.center.label} (${neighborhood.node_count} nodes · ${neighborhood.edge_count} edges)` : ''}
        </h4>
        {nbLoading ? (
          <p className="results__muted" role="status">Loading focused neighborhood…</p>
        ) : neighborhood ? (
          <>
            <RadialNeighborhoodSvg neighborhood={neighborhood} />
            <details className="prism-details" style={{ marginTop: '0.6rem' }}>
              <summary>Edge provenance &amp; confidence ledger ({neighborhood.edge_count} edges)</summary>
              <div className="prism-table-scroll" role="region" aria-label="Neighborhood edges" tabIndex={0}>
                <table className="prism-table">
                  <thead>
                    <tr>
                      <th>Source</th>
                      <th>Relationship</th>
                      <th>Target</th>
                      <th>Provenance</th>
                      <th>Confidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {neighborhood.edges.map((e, i) => (
                      <tr key={`${e.source_entity_id}-${e.relationship_type}-${e.target_entity_id}-${i}`}>
                        <td><code>{e.source_entity_type}:{e.source_entity_id}</code></td>
                        <td><span className="prism-chip">{e.relationship_type}</span></td>
                        <td><code>{e.target_entity_type}:{e.target_entity_id}</code></td>
                        <td>{e.provenance}</td>
                        <td>{Number.isFinite(e.confidence) ? `${Math.round(e.confidence * 100)}%` : MISSING}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </>
        ) : (
          <p className="attraction-details__note">Select &ldquo;Focus neighborhood&rdquo; on any matched hotel to inspect its canonical relationships.</p>
        )}
      </section>
    </div>
  );
});

export default KnowledgeGraphPanel;
