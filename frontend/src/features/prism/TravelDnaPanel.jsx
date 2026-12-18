import { memo, useEffect, useState } from 'react';
import {
  getPreferenceSuggestions,
  recordPreferenceFeedback,
  updateTravelerConsent,
} from '../../services/prismApi.js';
import { useStore } from '../../state/store.js';
import { humanize } from '../format.js';
import {
  isTravelDnaCustomized,
  prismStore,
  resetTravelDna,
  saveCurrentTravelDnaProfile,
  setTravelDnaHardConstraint,
  setTravelDnaInterestWeight,
  setTravelDnaSoftField,
  TRAVEL_DNA_SOFT_FIELDS,
} from './prismState.js';

const PROVENANCE_LABELS = {
  explicit: { text: 'Explicit', cls: 'prism-chip--match' },
  preset: { text: 'Preset', cls: 'prism-chip--different' },
  inferred: { text: 'Inferred', cls: 'prism-chip--different' },
  neutral_default: { text: 'Neutral default', cls: 'prism-chip--unknown' },
};

const WALKING_LIMIT_OPTIONS = [
  { value: '', label: 'No hard limit' },
  { value: '1000', label: 'Max 1,000 m walking' },
  { value: '2000', label: 'Max 2,000 m walking' },
  { value: '3500', label: 'Max 3,500 m walking' },
];

const DAILY_TRANSIT_OPTIONS = [
  { value: '', label: 'No hard limit' },
  { value: '60', label: 'Max 60 min / day' },
  { value: '90', label: 'Max 90 min / day' },
  { value: '120', label: 'Max 120 min / day' },
];

const TravelDnaPanel = memo(function TravelDnaPanel({ disabled = false }) {
  const selectedInterests = useStore(prismStore, (state) => state.form.interests);
  const travelDna = useStore(prismStore, (state) => state.travelDna);
  const dnaStatus = useStore(prismStore, (state) => state.dnaStatus);
  const [open, setOpen] = useState(false);
  const [profileName, setProfileName] = useState('');
  const [learningConsent, setLearningConsent] = useState(false);
  const [retentionPolicy, setRetentionPolicy] = useState('session_only');
  const [suggestions, setSuggestions] = useState(null);
  const [learnNotice, setLearnNotice] = useState('');
  const [learnBusy, setLearnBusy] = useState(false);

  const activeProfileId = travelDna.profile_id || '';

  useEffect(() => {
    if (!open || !activeProfileId) {
      setSuggestions(null);
      return undefined;
    }
    const controller = new AbortController();
    getPreferenceSuggestions(activeProfileId, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted && res) {
          setSuggestions(res);
          setLearningConsent(Boolean(res.learning_consent));
          setRetentionPolicy(res.retention_policy || 'session_only');
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, [open, activeProfileId]);

  async function handleToggleConsent(nextConsent, nextRetention) {
    if (!activeProfileId) {
      setLearningConsent(nextConsent);
      setRetentionPolicy(nextRetention || (nextConsent ? 'profile_retained' : 'session_only'));
      setLearnNotice('Save this Travel DNA profile first to persist opt-in preference learning across trips.');
      return;
    }
    setLearnBusy(true);
    setLearnNotice('');
    try {
      const res = await updateTravelerConsent(activeProfileId, {
        learning_consent: nextConsent,
        retention_policy: nextRetention || (nextConsent ? 'profile_retained' : 'session_only'),
        purge_learned_on_opt_out: true,
      });
      setLearningConsent(Boolean(res?.profile?.learning_consent));
      setRetentionPolicy(res?.profile?.retention_policy || 'session_only');
      setSuggestions(res?.suggestions || null);
      setLearnNotice(
        nextConsent
          ? 'Opt-in preference learning enabled. Explicit overrides and hard constraints remain untouched.'
          : `Opted out of preference learning (${res?.purged_signals ?? 0} learned signal(s) cleared). Session-only mode active.`,
      );
    } catch (err) {
      setLearnNotice(err?.message || 'Could not update preference learning consent.');
    } finally {
      setLearnBusy(false);
    }
  }

  async function handleQuickFeedback(signalType) {
    if (!activeProfileId) return;
    setLearnBusy(true);
    try {
      const res = await recordPreferenceFeedback(activeProfileId, {
        signal_type: signalType,
        target_entity_type: 'preferences',
        payload: { interests: selectedInterests ?? [] },
      });
      setSuggestions(res?.suggestions || null);
      setLearnNotice(
        res?.recorded
          ? `Recorded consented "${signalType}" signal and refreshed suggestions.`
          : 'Learning consent is opted out — signal was not recorded (AC-25.01).',
      );
    } catch (err) {
      setLearnNotice(err?.message || 'Could not record preference feedback.');
    } finally {
      setLearnBusy(false);
    }
  }

  const customized = isTravelDnaCustomized(travelDna);
  const hc = travelDna.hard_constraints || {};
  const activeHardCount = [
    hc.require_refundable,
    hc.wheelchair_accessible_only,
    hc.max_walking_distance_m != null,
    hc.max_daily_travel_minutes != null,
  ].filter(Boolean).length;
  const activeSoftCount = TRAVEL_DNA_SOFT_FIELDS.filter(({ key }) => typeof travelDna[key] === 'number').length;

  return (
    <details
      className="prism-details prism-dna-panel"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        Customize Travel DNA
        {customized && (
          <span className="prism-chip prism-chip--match" style={{ marginLeft: '0.5rem' }}>
            {activeHardCount > 0 ? `${activeHardCount} hard` : ''}{activeHardCount > 0 && activeSoftCount > 0 ? ' · ' : ''}{activeSoftCount > 0 ? `${activeSoftCount} soft` : activeHardCount === 0 ? 'Custom weights' : ''}
          </span>
        )}
      </summary>
      {open && (
        <div className="prism-dna-body">
        <p className="results__muted">
          Hard constraints are strict eligibility filters that fit scores never override. Unanswered soft sliders stay at transparent neutral defaults (50%).
        </p>

        <fieldset className="prism-dna-group" disabled={disabled}>
          <legend className="eyebrow">Hard constraints (never overridden by fit)</legend>
          <div className="prism-checks">
            <label>
              <input
                type="checkbox"
                checked={Boolean(hc.require_refundable)}
                onChange={(e) => setTravelDnaHardConstraint('require_refundable', e.target.checked)}
              />
              Require refundable offers only
            </label>
            <label>
              <input
                type="checkbox"
                checked={Boolean(hc.wheelchair_accessible_only)}
                onChange={(e) => setTravelDnaHardConstraint('wheelchair_accessible_only', e.target.checked)}
              />
              Wheelchair-accessible experiences only
            </label>
          </div>
          <div className="prism-dna-limits">
            <div className="field">
              <label className="field__label" htmlFor="dna-max-walking">Hard walking limit</label>
              <select
                id="dna-max-walking"
                className="field__control"
                value={hc.max_walking_distance_m != null ? String(hc.max_walking_distance_m) : ''}
                onChange={(e) => setTravelDnaHardConstraint('max_walking_distance_m', e.target.value ? Number(e.target.value) : null)}
              >
                {WALKING_LIMIT_OPTIONS.map((opt) => (
                  <option key={opt.value || 'none'} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label className="field__label" htmlFor="dna-max-transit">Hard daily transit cap</label>
              <select
                id="dna-max-transit"
                className="field__control"
                value={hc.max_daily_travel_minutes != null ? String(hc.max_daily_travel_minutes) : ''}
                onChange={(e) => setTravelDnaHardConstraint('max_daily_travel_minutes', e.target.value ? Number(e.target.value) : null)}
              >
                {DAILY_TRANSIT_OPTIONS.map((opt) => (
                  <option key={opt.value || 'none'} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </div>
          </div>
        </fieldset>

        <fieldset className="prism-dna-group" disabled={disabled}>
          <legend className="eyebrow">Soft priorities (weighted fit out of 100)</legend>
          <div className="prism-dna-sliders">
            {TRAVEL_DNA_SOFT_FIELDS.map(({ key, label, low, high }) => {
              const rawVal = travelDna[key];
              const isNeutral = typeof rawVal !== 'number';
              const displayPct = Math.round((isNeutral ? 0.5 : rawVal) * 100);
              const provKey = isNeutral ? 'neutral_default' : (travelDna.provenance?.[key] || 'explicit');
              const prov = PROVENANCE_LABELS[provKey] || PROVENANCE_LABELS.explicit;
              return (
                <div className="prism-dna-slider" key={key}>
                  <div className="prism-dna-slider__head">
                    <label className="field__label" htmlFor={`dna-${key}`}>{label}</label>
                    <span className={`prism-chip ${prov.cls}`}>{prov.text}</span>
                  </div>
                  <div className="prism-dna-slider__row">
                    <input
                      id={`dna-${key}`}
                      type="range"
                      min="0"
                      max="100"
                      step="5"
                      value={displayPct}
                      aria-label={label}
                      onChange={(e) => setTravelDnaSoftField(key, Number(e.target.value) / 100)}
                    />
                    <span className="prism-dna-slider__val">
                      {isNeutral ? '50% (default)' : `${displayPct}%`}
                    </span>
                    {!isNeutral && (
                      <button
                        type="button"
                        className="btn btn--small"
                        aria-label={`Clear ${label}`}
                        onClick={() => setTravelDnaSoftField(key, null)}
                      >
                        Clear
                      </button>
                    )}
                  </div>
                  <div className="prism-dna-slider__scale">
                    <span>{low}</span>
                    <span>{high}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </fieldset>

        {Boolean(selectedInterests?.length) && (
          <fieldset className="prism-dna-group" disabled={disabled}>
            <legend className="eyebrow">Selected interest priority weights</legend>
            <div className="prism-dna-weights">
              {selectedInterests.map((tag) => {
                const rawW = travelDna.interest_weights?.[tag];
                const pct = Math.round((typeof rawW === 'number' ? rawW : 1) * 100);
                return (
                  <label className="prism-dna-weight-item" key={tag}>
                    <span>{humanize(tag)} ({pct}%)</span>
                    <input
                      type="range"
                      min="10"
                      max="100"
                      step="10"
                      value={pct}
                      aria-label={`${humanize(tag)} weight`}
                      onChange={(e) => setTravelDnaInterestWeight(tag, Number(e.target.value) / 100)}
                    />
                  </label>
                );
              })}
            </div>
          </fieldset>
        )}

        <div className="prism-dna-actions">
          <div className="prism-dna-save">
            <input
              type="text"
              className="field__control"
              placeholder="Optional profile name to save…"
              aria-label="Travel DNA profile name"
              value={profileName}
              disabled={disabled || dnaStatus.status === 'saving'}
              onChange={(e) => setProfileName(e.target.value)}
            />
            <button
              type="button"
              className="btn btn--small"
              disabled={disabled || dnaStatus.status === 'saving' || !profileName.trim()}
              onClick={async () => {
                const saved = await saveCurrentTravelDnaProfile(profileName);
                if (saved) setProfileName('');
              }}
            >
              {dnaStatus.status === 'saving' ? 'Saving…' : 'Save Travel DNA'}
            </button>
          </div>
          <button
            type="button"
            className="btn btn--small"
            disabled={disabled}
            onClick={() => resetTravelDna({ triggerSearch: true })}
          >
            Reset Travel DNA overrides
          </button>
        </div>
        {dnaStatus.message && <p className="attraction-details__meta" role="status">{dnaStatus.message}</p>}
        {dnaStatus.error && <p className="prism-error" role="alert">{dnaStatus.error}</p>}

        {/* Feature #25 — Consent-Based Preference Learning (strictly opt-in; session-only default) */}
        <fieldset className="prism-dna-group" disabled={disabled || learnBusy}>
          <legend className="eyebrow">Consent-based preference learning (#25 · opt-in only)</legend>
          <p className="attraction-details__meta">
            Session-only mode works with zero history. Opt-in learning only suggests soft preferences — explicit overrides always win and hard constraints are never inferred.
          </p>
          <div className="prism-dna-checks">
            <label className="prism-dna-check">
              <input
                type="checkbox"
                checked={learningConsent}
                onChange={(e) => handleToggleConsent(e.target.checked)}
              />
              <span>Allow opt-in preference learning from my explicit likes &amp; plan choices</span>
            </label>
            <div className="field">
              <label className="field__label" htmlFor="dna-retention-policy">Retention policy</label>
              <select
                id="dna-retention-policy"
                className="field__control"
                value={retentionPolicy}
                onChange={(e) => handleToggleConsent(e.target.value === 'profile_retained' ? learningConsent : false, e.target.value)}
              >
                <option value="session_only">Session only (no history stored)</option>
                <option value="profile_retained">Retain learned signals on saved profile</option>
                <option value="delete_requested">Delete learned history</option>
              </select>
            </div>
          </div>

          {activeProfileId && learningConsent && (
            <div className="prism-buttons" style={{ marginTop: '0.5rem' }}>
              <button type="button" className="btn btn--small" onClick={() => handleQuickFeedback('explicit_like')}>
                Like current interests
              </button>
              <button type="button" className="btn btn--small" onClick={() => handleToggleConsent(false, 'session_only')}>
                Opt out &amp; clear learned data
              </button>
            </div>
          )}

          {suggestions?.notice && <p className="attraction-details__meta" style={{ marginTop: '0.4rem' }}>{suggestions.notice}</p>}
          {suggestions?.suggested_interest_weights && Object.keys(suggestions.suggested_interest_weights).length > 0 && (
            <ul className="results__reasons" style={{ marginTop: '0.35rem' }}>
              {Object.entries(suggestions.suggested_interest_weights).map(([tag, info]) => (
                <li key={tag}>
                  <strong>Suggested {humanize(tag)} ({Math.round(info.suggested_weight * 100)}%):</strong> {info.why_inferred}{' '}
                  <button
                    type="button"
                    className="attraction-link"
                    onClick={() => setTravelDnaInterestWeight(tag, info.suggested_weight)}
                  >
                    Apply suggestion
                  </button>
                </li>
              ))}
            </ul>
          )}
          {suggestions?.blocked_by_explicit_overrides?.length > 0 && (
            <p className="attraction-details__meta">
              Explicit override priority active: {suggestions.blocked_by_explicit_overrides.map((b) => b.field).join(', ')} kept at your explicit value.
            </p>
          )}
          {learnNotice && <p className="attraction-details__meta" role="status">{learnNotice}</p>}
        </fieldset>
        </div>
      )}
    </details>
  );
});

export default TravelDnaPanel;
