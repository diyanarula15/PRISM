import { memo, useCallback, useEffect, useState } from 'react';
import {
  clearConnectorReplayCache,
  dismissPrismQuarantine,
  getConnectorReplayCache,
  listPrismQuarantine,
  listSupplierConnectors,
  replayPrismQuarantine,
  resetSupplierConnectorCircuit,
  syncSupplierConnector,
} from '../../services/prismApi.js';
import { MISSING } from './prismFormat.js';
import { TBO_SEARCH_DEFAULTS, buildTboSearchParams, validateTboSearch } from './tboSearchForm.js';

function formatTs(ts) {
  if (!ts || typeof ts !== 'string') return 'Never synced';
  return ts.length >= 19 ? `${ts.slice(0, 19).replace('T', ' ')}Z` : ts;
}

function formatBytes(n) {
  const num = Number(n ?? 0);
  if (!Number.isFinite(num) || num <= 0) return '0 B';
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(2)} MB`;
}

function resultSource(result) {
  if (result.cache_hit) return result.cache?.stale ? 'Expired replay' : 'Cache hit';
  if (result.source === 'live_tbo_staging') return 'Live response';
  return result.source;
}

const SupplierConnectivityPanel = memo(function SupplierConnectivityPanel({ onNotice }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [lastResult, setLastResult] = useState(null);
  const [error, setError] = useState('');

  // Feature #26 TBO Staging controls (Quota + SQLite Replay Cache)
  const [tboMode, setTboMode] = useState('replay_only');
  const [tboEndpoint, setTboEndpoint] = useState('hotel_search');
  const [tboSearch, setTboSearch] = useState(TBO_SEARCH_DEFAULTS);
  const [countryCode, setCountryCode] = useState('');
  const [cityList, setCityList] = useState(null);
  const [replayCache, setReplayCache] = useState(null);

  // Feature #01 Dead-Letter Quarantine triage
  const [quarantineStatus, setQuarantineStatus] = useState('open');
  const [quarantineData, setQuarantineData] = useState(null);
  const [busyQuarantineId, setBusyQuarantineId] = useState(null);

  const loadAuxData = useCallback((signal, statusFilter = quarantineStatus) => {
    getConnectorReplayCache('tbo-staging-api', { limit: 25, signal })
      .then((res) => setReplayCache(res))
      .catch(() => null);
    listPrismQuarantine({ status: statusFilter, limit: 30, signal })
      .then((res) => setQuarantineData(res))
      .catch(() => null);
  }, [quarantineStatus]);

  const loadConnectors = useCallback((signal) => {
    setLoading(true);
    setError('');
    listSupplierConnectors({ signal })
      .then((res) => {
        setData(res);
        setLoading(false);
        loadAuxData(signal);
      })
      .catch((err) => {
        if (err?.name === 'AbortError') return;
        setError(err?.message || 'Could not load supplier connectors.');
        setLoading(false);
      });
  }, [loadAuxData]);

  useEffect(() => {
    const controller = new AbortController();
    loadConnectors(controller.signal);
    return () => controller.abort();
  }, [loadConnectors]);

  async function handleSync(connectorId, bodyOrFault = null) {
    setBusyId(connectorId);
    setError('');
    try {
      const payload = typeof bodyOrFault === 'string'
        ? { simulate_fault: bodyOrFault }
        : (bodyOrFault && typeof bodyOrFault === 'object' ? bodyOrFault : {});
      const res = await syncSupplierConnector(connectorId, payload);
      setLastResult(res);
      if (payload.endpoint === 'city_list') {
        const requestedCountry = payload.search_params?.CountryCode;
        setCityList(requestedCountry && res.status === 'ok' && Array.isArray(res.cities)
          ? { country: requestedCountry, cities: res.cities }
          : null);
      }
      const directoryResult = res.status === 'ok' && (res.endpoint === 'city_list' || res.endpoint === 'hotel_static');
      onNotice?.(
        res.message
          || (directoryResult && `${res.endpoint} · ${resultSource(res) || res.status} · Live calls ${res.live_api_calls_used ?? MISSING}`)
          || `Synced ${connectorId}: ${res.ingestion?.inserted ?? res.records_fetched ?? 0} inserted, ${res.ingestion?.quarantined ?? 0} quarantined (${res.freshness_state}).`,
      );
      loadConnectors();
    } catch (err) {
      setError(err?.message || `Connector action failed for ${connectorId}.`);
    } finally {
      setBusyId('');
    }
  }

  async function handleReset(connectorId) {
    setBusyId(connectorId);
    setError('');
    try {
      await resetSupplierConnectorCircuit(connectorId);
      onNotice?.(`Reset circuit breaker and rate limiter for ${connectorId}.`);
      loadConnectors();
    } catch (err) {
      setError(err?.message || `Could not reset circuit for ${connectorId}.`);
    } finally {
      setBusyId('');
    }
  }

  async function handleClearReplayCache() {
    setBusyId('tbo-staging-api');
    setError('');
    try {
      const res = await clearConnectorReplayCache('tbo-staging-api', { includeFixtures: false });
      setCityList(null);
      onNotice?.(`Cleared ${res.deleted_entries ?? 0} non-fixture replay cache entry(s).`);
      loadConnectors();
    } catch (err) {
      setError(err?.message || 'Could not clear replay cache.');
    } finally {
      setBusyId('');
    }
  }

  async function handleReplayQuarantine(record) {
    setBusyQuarantineId(record.id);
    setError('');
    try {
      const res = await replayPrismQuarantine(record.id, {});
      onNotice?.(
        res.replayed
          ? `Quarantine #${record.id} replayed successfully into run ${res.resolution?.replayed_run_id || res.ingestion?.run_id}.`
          : `Quarantine #${record.id} still failed validation (remaining quarantined: ${res.ingestion?.counts?.quarantined ?? 1}).`,
      );
      loadAuxData(undefined, quarantineStatus);
    } catch (err) {
      setError(err?.message || `Could not replay quarantine record #${record.id}.`);
    } finally {
      setBusyQuarantineId(null);
    }
  }

  async function handleDismissQuarantine(record) {
    setBusyQuarantineId(record.id);
    setError('');
    try {
      await dismissPrismQuarantine(record.id, 'Dismissed via operator quarantine triage');
      onNotice?.(`Dismissed quarantine record #${record.id}.`);
      loadAuxData(undefined, quarantineStatus);
    } catch (err) {
      setError(err?.message || `Could not dismiss quarantine record #${record.id}.`);
    } finally {
      setBusyQuarantineId(null);
    }
  }

  if (loading && !data) {
    return <p className="results__muted" role="status">Loading supplier connectivity registry…</p>;
  }

  const connectors = data?.connectors ?? [];
  const tboConnector = connectors.find((c) => c.connector_id === 'tbo-staging-api');
  const tboQuota = tboConnector?.quota ?? null;
  const quotaPct = tboQuota?.calls_limit
    ? Math.min(100, Math.round((tboQuota.calls_used / tboQuota.calls_limit) * 100))
    : 0;
  const quarantineItems = quarantineData?.items ?? [];
  const quarantineCounts = quarantineData?.status_counts ?? {};

  // Omitting parameters in replay_only requests the latest cached response for the endpoint.
  const tboUsesSearch = tboEndpoint === 'hotel_search' && tboMode !== 'shadow_fixture';
  const tboStrictSearch = tboUsesSearch && (tboMode === 'live_refresh' || tboMode === 'cache_first');
  const tboCityFilled = Boolean(tboSearch.cityCode.trim() || tboSearch.hotelCodes.trim());
  const tboSearchTouched = tboCityFilled || Boolean(tboSearch.checkIn || tboSearch.checkOut || tboSearch.hotelCodes.trim());
  const tboSearchErrors = tboUsesSearch && (tboStrictSearch || tboSearchTouched) ? validateTboSearch(tboSearch) : [];
  // replay_only: Run stays enabled with no params unless a City code or hotel codes are filled and the form is invalid.
  const tboSearchInvalid = tboStrictSearch ? tboSearchErrors.length > 0 : (tboCityFilled && tboSearchErrors.length > 0);
  const tboSendSearch = tboUsesSearch && (tboStrictSearch || tboCityFilled) && !tboSearchInvalid;
  const cityDirectory = tboEndpoint === 'city_list';
  const hotelDirectory = tboEndpoint === 'hotel_static';
  const directory = cityDirectory || hotelDirectory;
  const country = countryCode.trim().toUpperCase();
  const city = tboSearch.cityCode.trim();
  const cities = cityList?.country === country ? cityList.cities : [];
  const allowEmpty = tboMode === 'replay_only';
  const validDirectoryCode = cityDirectory ? /^[A-Z]{2}$/.test(country) : Boolean(city);
  const replayLatest = allowEmpty && !(cityDirectory ? country : city);
  const tboInvalid = tboSearchInvalid || (directory && (tboMode === 'shadow_fixture' || (!validDirectoryCode && !replayLatest)));
  const tboSyncBody = { mode: tboMode, endpoint: tboEndpoint };
  if (tboSendSearch) tboSyncBody.search_params = buildTboSearchParams(tboSearch);
  if (cityDirectory && country) tboSyncBody.search_params = { CountryCode: country };
  if (hotelDirectory && city) tboSyncBody.search_params = { CityCode: city, IsDetailedResponse: 'true' };
  const setTboField = (field) => (e) => setTboSearch((prev) => ({ ...prev, [field]: e.target.value }));
  const selectDirectoryCity = (event) => {
    const cityCode = event.target.value;
    setTboSearch((prev) => ({ ...prev, cityCode, hotelCodes: '' }));
  };

  return (
    <div className="prism-lab" aria-label="Multi-Supplier Connectivity Framework">
      {error && <p className="prism-error" role="alert">{error}</p>}

      <section className="prism-lab-section">
        <p className="eyebrow">Feature #26 · Resilient Multi-Supplier Connectivity (Playbook §20)</p>
        <h3>Partner connectors, rate limiters, circuit breakers &amp; freshness states</h3>
        <p className="attraction-details__meta">
          Demo mode executes zero outbound live partner calls (AC-26.02). Server-side credentials are checked by environment
          variable presence only — secrets never appear in SQLite, logs, or frontend responses. Outages surface stale fallback
          timestamps without fabricating availability (AC-26.03).
        </p>

        {lastResult && (
          <div className="prism-explain-block" role="status">
            <p className="eyebrow">Last connector operation ({lastResult.connector_id})</p>
            <p className="attraction-details__note">
              Status: <strong>{lastResult.status}</strong> · Freshness: <strong>{lastResult.freshness_state}</strong>
              {lastResult.endpoint && ` · ${lastResult.endpoint}`}
              {lastResult.source && ` · ${resultSource(lastResult)}`}
              {lastResult.live_api_calls_used != null && ` · Live API calls: ${lastResult.live_api_calls_used}`}
              {lastResult.ingest_timings_ms && (
                ` · Preparation ${lastResult.ingest_timings_ms.prepare} ms · Matching and storage ${lastResult.ingest_timings_ms.persist} ms`
              )}
              {lastResult.pages_fetched != null && ` · ${lastResult.pages_fetched} page(s), ${lastResult.records_fetched} record(s)`}
              {lastResult.ingestion?.run_id && (
                ` · Run ${lastResult.ingestion.run_id} (rev #${lastResult.ingestion.catalogue_revision}, +${lastResult.ingestion.inserted ?? 0} ins / ${lastResult.ingestion.quarantined ?? 0} quarantined)`
              )}
              {lastResult.message && ` — ${lastResult.message}`}
            </p>
            {lastResult.stress_summary && (
              <p className="attraction-details__meta">
                Stress fixture: {lastResult.stress_summary.hotel_suppliers} hotel suppliers ·{' '}
                {lastResult.stress_summary.valid_room_offers} GDS room offers ·{' '}
                {lastResult.stress_summary.burj_khalifa_variants} Burj Khalifa variants across{' '}
                {lastResult.stress_summary.burj_khalifa_distinct_inclusion_buckets} inclusion buckets ·{' '}
                {lastResult.stress_summary.malformed_quarantine_traps} quarantine traps
              </p>
            )}
            {lastResult.partial_errors?.length > 0 && (
              <ul className="results__reasons">
                {lastResult.partial_errors.map((pe) => <li key={pe}>{pe}</li>)}
              </ul>
            )}
          </div>
        )}
      </section>

      {tboConnector && tboQuota && (
        <section className="prism-lab-section" aria-label="TBO Staging Quota & Replay Cache">
          <p className="eyebrow">TBO Staging Connector · Hard Daily Call-Quota Guard &amp; SQLite Replay Cache</p>
          <h3>Zero-waste multi-supplier staging proxy ({tboQuota.quota_window})</h3>

          <div className="prism-chip-row" style={{ marginBottom: '8px' }}>
            <span className={`prism-chip ${tboQuota.dev_remaining === 0 ? 'prism-chip--warn' : 'prism-chip--match'}`}>
              Daily calls: {tboQuota.calls_used}/{tboQuota.calls_limit} ({quotaPct}%)
            </span>
            <span className="prism-chip prism-chip--match">
              Finale reserve locked: {tboQuota.finale_reserve} calls
            </span>
            <span className="prism-chip prism-chip--match">
              Replay hits: {tboQuota.replay_hits} ({tboQuota.calls_saved_pct}% API calls saved)
            </span>
            <span className="prism-chip">
              Cache: {tboQuota.replay_cache_entries} entries ({formatBytes(tboQuota.replay_cache_compressed_bytes)} zlib)
            </span>
            {tboQuota.blocked_calls > 0 && (
              <span className="prism-chip prism-chip--different">
                Quota-blocked: {tboQuota.blocked_calls}
              </span>
            )}
          </div>

          <div
            role="progressbar"
            aria-label="TBO Staging daily API quota used"
            aria-valuenow={tboQuota.calls_used}
            aria-valuemin={0}
            aria-valuemax={tboQuota.calls_limit}
            style={{
              height: '8px',
              borderRadius: '4px',
              background: 'rgba(148, 163, 184, 0.25)',
              overflow: 'hidden',
              marginBottom: '12px',
            }}
          >
            <div
              style={{
                width: `${quotaPct}%`,
                height: '100%',
                background: quotaPct >= 85 ? 'var(--danger, #e11d48)' : 'var(--accent, #2563eb)',
                transition: 'width 200ms ease',
              }}
            />
          </div>

          <div className="prism-buttons" style={{ alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
            <label className="attraction-details__meta" htmlFor="tbo-sync-mode-select">
              Sync mode:{' '}
              <select
                id="tbo-sync-mode-select"
                aria-label="TBO Staging sync mode"
                value={tboMode}
                onChange={(e) => setTboMode(e.target.value)}
              >
                <option value="replay_only">replay_only (0 live calls)</option>
                <option value="cache_first">cache_first (SQLite cache → live)</option>
                <option value="live_refresh">live_refresh (quota-guarded live)</option>
                <option value="shadow_fixture">shadow_fixture (70 suppliers + 150 Burj)</option>
              </select>
            </label>
            <label className="attraction-details__meta" htmlFor="tbo-endpoint-select">
              Endpoint:{' '}
              <select
                id="tbo-endpoint-select"
                aria-label="TBO Staging endpoint"
                value={tboEndpoint}
                onChange={(e) => setTboEndpoint(e.target.value)}
              >
                <option value="hotel_search">hotel_search</option>
                <option value="sightseeing_search">sightseeing_search</option>
                <option value="city_list">city_list</option>
                <option value="hotel_static">hotel_static</option>
              </select>
            </label>
          </div>

          {directory && (tboMode === 'shadow_fixture' ? (
            <p className="attraction-details__meta">Choose a replay or live mode to load a directory.</p>
          ) : (
            <fieldset aria-label="TBO directory" style={{ border: 0, padding: 0, marginBottom: '10px' }}>
              <legend className="field__label">{cityDirectory ? 'Find a city code' : 'Prepare a hotel list'}</legend>
              <div className="prism-buttons" style={{ alignItems: 'flex-end', flexWrap: 'wrap', gap: '8px' }}>
                {cityDirectory && (
                  <div className="field">
                    <label className="field__label" htmlFor="tbo-country">Country code</label>
                    <input
                      id="tbo-country"
                      className="field__control"
                      placeholder="e.g. AE"
                      maxLength={2}
                      value={countryCode}
                      onChange={(event) => {
                        setCountryCode(event.target.value);
                        setCityList(null);
                        setTboSearch((prev) => ({ ...prev, cityCode: '', hotelCodes: '' }));
                      }}
                    />
                  </div>
                )}
                {cities.length > 0 && (
                  <div className="field">
                    <label className="field__label" htmlFor="tbo-cities">Choose a city</label>
                    <select id="tbo-cities" className="field__control" value={city} onChange={selectDirectoryCity}>
                      <option value="">Select a city</option>
                      {cities.map(({ code, name }) => <option key={code} value={code}>{name} ({code})</option>)}
                    </select>
                  </div>
                )}
                {hotelDirectory && (
                  <div className="field">
                    <label className="field__label" htmlFor="tbo-static-city">City code</label>
                    <input id="tbo-static-city" className="field__control" value={tboSearch.cityCode} onChange={selectDirectoryCity} />
                  </div>
                )}
              </div>
              <p className="attraction-details__meta">
                {cityDirectory
                  ? 'Run city_list for a two-letter country code. Choose a city, then run hotel_static.'
                  : 'Run hotel_static for the city, then use hotel_search with the same city code and no hotel codes.'}
                {allowEmpty && ' Leave the code empty to replay the latest entry.'}
                {tboMode === 'cache_first' && ' Fresh directories are reused without a live call.'}
                {tboMode === 'live_refresh' && ' A live refresh uses supplier quota even when a directory is cached.'}
              </p>
            </fieldset>
          ))}

          {tboUsesSearch && (
            <fieldset aria-label="TBO search parameters" style={{ border: 0, padding: 0, margin: '0 0 10px' }}>
              <legend className="field__label">TBO search parameters (hotel_search)</legend>
              <div className="prism-buttons" style={{ alignItems: 'flex-end', flexWrap: 'wrap', gap: '8px' }}>
                <div className="field">
                  <label className="field__label" htmlFor="tbo-search-city">City code</label>
                  <input
                    id="tbo-search-city"
                    className="field__control"
                    type="text"
                    value={tboSearch.cityCode}
                    onChange={setTboField('cityCode')}
                    placeholder="e.g. 130443"
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="tbo-search-checkin">Check-in</label>
                  <input
                    id="tbo-search-checkin"
                    className="field__control"
                    type="date"
                    value={tboSearch.checkIn}
                    onChange={setTboField('checkIn')}
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="tbo-search-checkout">Check-out</label>
                  <input
                    id="tbo-search-checkout"
                    className="field__control"
                    type="date"
                    value={tboSearch.checkOut}
                    onChange={setTboField('checkOut')}
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="tbo-search-nationality">Guest nationality</label>
                  <input
                    id="tbo-search-nationality"
                    className="field__control"
                    type="text"
                    maxLength={2}
                    value={tboSearch.nationality}
                    onChange={setTboField('nationality')}
                    style={{ textTransform: 'uppercase' }}
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="tbo-search-adults">Adults per room</label>
                  <input
                    id="tbo-search-adults"
                    className="field__control"
                    type="number"
                    min="1"
                    max="9"
                    step="1"
                    value={tboSearch.adults}
                    onChange={setTboField('adults')}
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="tbo-search-hotel-codes">Hotel codes (or City code)</label>
                  <input
                    id="tbo-search-hotel-codes"
                    className="field__control"
                    type="text"
                    value={tboSearch.hotelCodes}
                    onChange={setTboField('hotelCodes')}
                    placeholder="comma-separated, max 100"
                  />
                </div>
              </div>
              {tboSearchInvalid && (
                <p className="prism-error" role="alert" style={{ marginTop: '8px' }}>
                  {tboSearchErrors.join(' ')}
                </p>
              )}
            </fieldset>
          )}

          <div className="prism-buttons" style={{ alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
            <button
              type="button"
              className="btn btn--small btn--primary"
              disabled={busyId === 'tbo-staging-api' || tboInvalid}
              onClick={() => handleSync('tbo-staging-api', tboSyncBody)}
            >
              {busyId === 'tbo-staging-api' ? 'Running…' : `Run TBO (${tboMode})`}
            </button>
            <button
              type="button"
              className="btn btn--small"
              disabled={busyId === 'tbo-staging-api'}
              onClick={() => handleSync('tbo-staging-api', { mode: 'shadow_fixture', endpoint: 'hotel_search' })}
            >
              Seed 70-Supplier + 150 Burj Stress
            </button>
            <button
              type="button"
              className="btn btn--small"
              disabled={busyId === 'tbo-staging-api'}
              onClick={handleClearReplayCache}
            >
              Clear live replay cache
            </button>
          </div>

          {replayCache?.items?.length > 0 && (
            <div className="prism-table-scroll" style={{ marginTop: '10px' }} role="region" aria-label="TBO Replay Cache entries" tabIndex={0}>
              <table className="prism-table">
                <thead>
                  <tr>
                    <th>Endpoint &amp; Origin</th>
                    <th>Recorded</th>
                    <th>Size (zlib)</th>
                    <th>Replay Hits</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {replayCache.items.slice(0, 8).map((entry) => (
                    <tr key={entry.cache_key}>
                      <td>
                        <code>{entry.endpoint_name}</code>{' '}
                        <span className="prism-chip">{entry.is_fixture_seed ? 'shadow fixture' : 'recorded live'}</span>
                      </td>
                      <td>{formatTs(entry.recorded_at)}</td>
                      <td>
                        {formatBytes(entry.compressed_bytes)} / {formatBytes(entry.raw_bytes)} ({entry.compression_ratio}×)
                      </td>
                      <td>{entry.hit_count}</td>
                      <td>{entry.is_expired ? 'expired (replay_only ok)' : `HTTP ${entry.http_status}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <section className="prism-lab-section" aria-label="Registered supplier connectors">
        <div className="prism-table-scroll" role="region" aria-label="Supplier connector status table" tabIndex={0}>
          <table className="prism-table">
            <thead>
              <tr>
                <th>Connector &amp; Mode</th>
                <th>Capabilities</th>
                <th>Circuit &amp; Rate Limit</th>
                <th>Freshness &amp; Last Verified</th>
                <th>Contract / Resilience Actions</th>
              </tr>
            </thead>
            <tbody>
              {connectors.map((c) => {
                const isBusy = busyId === c.connector_id;
                const cbState = c.circuit_breaker?.state ?? 'closed';
                const capList = Object.entries(c.capabilities ?? {})
                  .filter(([, v]) => v)
                  .map(([k]) => k.replace(/_/g, ' '));
                const modeLabel = c.mode === 'authorized_live'
                  ? (c.credentials_configured ? 'Authorized live (ready)' : 'Authorized live (unconfigured)')
                  : c.mode === 'tbo_staging'
                    ? (c.credentials_configured ? 'TBO Staging (live + replay)' : 'TBO Staging (replay / shadow ready)')
                    : 'Sandbox contract';
                return (
                  <tr key={c.connector_id}>
                    <td>
                      <strong>{c.supplier_name}</strong>
                      <div className="attraction-details__meta">
                        <code>{c.connector_id}</code> · {c.kind} · adapter <code>{c.adapter_name}</code>
                      </div>
                      <div className="prism-chip-row" style={{ marginTop: '4px' }}>
                        <span className={`prism-chip ${c.mode === 'authorized_live' ? 'prism-chip--warn' : 'prism-chip--match'}`}>
                          {modeLabel}
                        </span>
                      </div>
                    </td>
                    <td>
                      <div>{capList.join(', ') || MISSING}</div>
                      {c.required_env_var_names?.length > 0 && (
                        <div className="attraction-details__meta">
                          Env vars: {c.required_env_var_names.join(', ')} (values never exposed)
                        </div>
                      )}
                    </td>
                    <td>
                      <span className={`prism-chip ${cbState === 'open' ? 'prism-chip--different' : cbState === 'half_open' ? 'prism-chip--warn' : 'prism-chip--match'}`}>
                        Circuit: {cbState}
                      </span>
                      <div className="attraction-details__meta">
                        Tokens: {c.rate_limiter?.tokens_available ?? 0}/{c.rate_limiter?.capacity ?? 0} · failures: {c.circuit_breaker?.consecutive_failures ?? 0}/{c.circuit_breaker?.failure_threshold ?? 0}
                      </div>
                    </td>
                    <td>
                      <strong>{c.freshness_state}</strong>
                      <div className="attraction-details__meta">{formatTs(c.last_verified_at)}</div>
                    </td>
                    <td>
                      <div className="prism-buttons">
                        <button
                          type="button"
                          className="btn btn--small btn--primary"
                          disabled={isBusy || (c.mode === 'tbo_staging' && tboInvalid)}
                          onClick={() => handleSync(c.connector_id, c.mode === 'tbo_staging' ? tboSyncBody : null)}
                        >
                          {isBusy ? 'Syncing…' : 'Sync now'}
                        </button>
                        {c.mode === 'sandbox_contract' && (
                          <>
                            <button type="button" className="btn btn--small" disabled={isBusy} onClick={() => handleSync(c.connector_id, 'timeout')}>
                              Test timeout
                            </button>
                            <button type="button" className="btn btn--small" disabled={isBusy} onClick={() => handleSync(c.connector_id, 'rate_limit')}>
                              Test 429
                            </button>
                            <button type="button" className="btn btn--small" disabled={isBusy} onClick={() => handleSync(c.connector_id, 'partial_error')}>
                              Test partial
                            </button>
                          </>
                        )}
                        {(cbState !== 'closed' || (c.rate_limiter?.tokens_available ?? 1) < 1) && (
                          <button type="button" className="btn btn--small" disabled={isBusy} onClick={() => handleReset(c.connector_id)}>
                            Reset circuit
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {quarantineData && (
        <section className="prism-lab-section" aria-label="Dead-Letter Quarantine Triage">
          <p className="eyebrow">Feature #01 · Ingestion Dead-Letter Quarantine Queue</p>
          <h3>Malformed supplier records isolated from canonical catalogue</h3>
          <div className="prism-buttons" style={{ alignItems: 'center', marginBottom: '8px' }}>
            {['open', 'replayed', 'dismissed', 'all'].map((st) => (
              <button
                key={st}
                type="button"
                className={`btn btn--small ${quarantineStatus === st ? 'btn--primary' : ''}`}
                onClick={() => {
                  setQuarantineStatus(st);
                  loadAuxData(undefined, st);
                }}
              >
                {st} ({st === 'all' ? quarantineData.total : (quarantineCounts[st] ?? 0)})
              </button>
            ))}
          </div>

          {quarantineItems.length === 0 ? (
            <p className="attraction-details__meta">No quarantined records in status "{quarantineStatus}".</p>
          ) : (
            <div className="prism-table-scroll" role="region" aria-label="Quarantined records table" tabIndex={0}>
              <table className="prism-table">
                <thead>
                  <tr>
                    <th>ID &amp; Kind</th>
                    <th>Adapter / Run</th>
                    <th>Validation Errors</th>
                    <th>Status</th>
                    <th>Triage Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {quarantineItems.map((rec) => {
                    const isQBusy = busyQuarantineId === rec.id;
                    return (
                      <tr key={rec.id}>
                        <td>
                          <strong>#{rec.id}</strong> · {rec.kind}
                          <div className="attraction-details__meta">
                            <code>{rec.external_id || 'missing-id'}</code>
                          </div>
                        </td>
                        <td>
                          <code>{rec.adapter_name}</code>
                          <div className="attraction-details__meta">{rec.run_id}</div>
                        </td>
                        <td>
                          <ul className="results__reasons" style={{ margin: 0 }}>
                            {(rec.messages ?? rec.reason_codes ?? []).slice(0, 3).map((e, i) => <li key={`${rec.id}-${i}`}>{e}</li>)}
                          </ul>
                        </td>
                        <td>
                          <span className={`prism-chip ${rec.resolution_status === 'open' ? 'prism-chip--warn' : 'prism-chip--match'}`}>
                            {rec.resolution_status}
                          </span>
                        </td>
                        <td>
                          {rec.resolution_status === 'open' ? (
                            <div className="prism-buttons">
                              <button
                                type="button"
                                className="btn btn--small btn--primary"
                                disabled={isQBusy}
                                onClick={() => handleReplayQuarantine(rec)}
                              >
                                {isQBusy ? 'Working…' : 'Replay'}
                              </button>
                              <button
                                type="button"
                                className="btn btn--small"
                                disabled={isQBusy}
                                onClick={() => handleDismissQuarantine(rec)}
                              >
                                Dismiss
                              </button>
                            </div>
                          ) : (
                            <span className="attraction-details__meta">
                              {rec.replayed_run_id ? `Run ${rec.replayed_run_id}` : formatTs(rec.resolved_at)}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
});

export default SupplierConnectivityPanel;
