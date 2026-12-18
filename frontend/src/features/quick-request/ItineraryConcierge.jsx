/**
 * ItineraryConcierge: Post-Search Live Decision Clara Concierge.
 *
 * Lives cleanly inside `PackagePanel` (open PLANNED itinerary) and `PackageOptions`
 * (pick-your-trip screen). Listens by voice (`⌥ Space` or orbital medallion) or text,
 * previews authoritative backend swaps before applying (with one-click Undo), and only
 * speaks out loud when the traveler initiates voice input (or presses ▸ replay).
 */
import { useEffect, useRef, useState } from 'react';
import {
  BRITISH_VOICE_PRESETS,
  createConciergeVoice,
  unlockConciergeAudio,
  useConciergeVoiceSettings,
} from '../../services/speech/conciergeVoice.js';
import { playEarcon } from '../../services/speech/earcons.js';
import { createSpeechController, isSpeechSupported } from '../../services/speech/speechRecognizer.js';
import { clearClaraHighlight, openChange } from '../../state/bookingStore.js';
import { formatINR, formatSignedINR } from '../format.js';
import ClaraMedallion from './ClaraMedallion.jsx';
import {
  applyClaraProposal,
  executeItineraryCommand,
  getActiveBookingDelayOpen,
  parseItineraryCommand,
  undoClaraAction,
} from './itineraryActions.js';
import './QuickRequest.css';

const SPECTRUM_WEIGHTS = [
  0.22, 0.36, 0.52, 0.68, 0.84, 0.96, 1.0, 0.92,
  0.98, 0.88, 0.74, 0.58, 0.44, 0.32, 0.22,
];

const PACKAGE_SUGGESTIONS = [
  { label: 'Shift an attraction', text: 'Shift the attraction on Day 2 to something else' },
  { label: 'Compare cheaper hotel', text: 'Find a cheaper hotel' },
  { label: 'Test +3h flight delay', text: 'What if our flight is delayed by 3 hours?' },
  { label: 'Save this trip', text: 'Save this trip' },
];

const OPTION_SUGGESTIONS = [
  { label: 'Pick cheapest', text: 'Pick the cheapest option' },
  { label: 'Pick fastest', text: 'Pick the fastest option' },
  { label: 'Pick best rated', text: 'Choose the best rated option' },
];

export default function ItineraryConcierge({ pkg = null, options = null, onOpenAtlas, speechCtor }) {
  const isOptionsMode = Boolean(!pkg && Array.isArray(options) && options.length > 0);
  const [input, setInput] = useState('');
  const [lastHeard, setLastHeard] = useState('');
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState([]);
  const [reply, setReply] = useState(
    isOptionsMode
      ? 'Tell me which option feels right (cheapest, fastest, or best rated) and I will open it for you.'
      : "I'm right here while you review your itinerary. Ask me to shift an attraction, compare a cheaper hotel, test a flight delay, or save this trip.",
  );
  const [pendingProposal, setPendingProposal] = useState(null);
  const [lastUndo, setLastUndo] = useState(null);
  const [quickPicks, setQuickPicks] = useState([]);
  const [speakState, setSpeakState] = useState('idle');
  const [speakLevel, setSpeakLevel] = useState(0);
  const [spokenSubtitle, setSpokenSubtitle] = useState(null);
  const [error, setError] = useState('');
  const [voiceSnap, setVoiceSnap] = useState({
    status: 'idle', provider: 'browser', finalText: '', interimText: '', audioLevel: 0, errorCode: null, errorMessage: null,
  });

  const voiceSettings = useConciergeVoiceSettings();
  const speakerRef = useRef(null);
  const controllerRef = useRef(null);
  const pkgRef = useRef(pkg);
  const optionsRef = useRef(options);
  const voiceSettingsRef = useRef(voiceSettings);
  const lastUndoRef = useRef(lastUndo);
  const runCommandRef = useRef(null);
  const toggleMicRef = useRef(null);
  const mountedRef = useRef(true);
  const rootRef = useRef(null);

  useEffect(() => { pkgRef.current = pkg; }, [pkg]);
  useEffect(() => { optionsRef.current = options; }, [options]);
  useEffect(() => { voiceSettingsRef.current = voiceSettings; }, [voiceSettings]);
  useEffect(() => { lastUndoRef.current = lastUndo; }, [lastUndo]);

  function speakLine(text, { force = false } = {}) {
    const vs = voiceSettingsRef.current;
    if (!text || (!vs.enabled && !force)) return;
    setSpokenSubtitle('');
    void speakerRef.current?.speak(text, { voice: vs.preset, force });
  }

  async function handleApplyProposal() {
    if (!pendingProposal || busy) return;
    speakerRef.current?.stop();
    setError('');
    setBusy(true);
    try {
      const outcome = await applyClaraProposal(pendingProposal, pkgRef.current, {
        onStep: (nextSteps) => { if (mountedRef.current) setSteps(nextSteps); },
      });
      if (!mountedRef.current) return;
      playEarcon(outcome.ok ? 'complete' : 'error');
      setReply(outcome.speech);
      if (outcome.ok) {
        setPendingProposal(null);
        setLastUndo(outcome.undoAction ?? null);
        setQuickPicks(outcome.quickPicks ?? []);
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(err?.message || 'Could not apply that change.');
        playEarcon('error');
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  async function handleUndo({ fromVoice = false } = {}) {
    const activeUndo = lastUndoRef.current;
    if (!activeUndo || busy) return;
    speakerRef.current?.stop();
    setError('');
    setBusy(true);
    try {
      const outcome = await undoClaraAction(activeUndo, pkgRef.current, {
        onStep: (nextSteps) => { if (mountedRef.current) setSteps(nextSteps); },
      });
      if (!mountedRef.current) return;
      playEarcon(outcome.ok ? 'complete' : 'error');
      setReply(outcome.speech);
      if (outcome.ok) setLastUndo(null);
      if (fromVoice) speakLine(outcome.speech);
    } catch (err) {
      if (mountedRef.current) {
        setError(err?.message || 'Could not undo that change.');
        playEarcon('error');
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  async function runCommand(rawText, { fromVoice = false } = {}) {
    const clean = String(rawText || '').trim();
    if (!clean || busy) return;
    speakerRef.current?.stop();
    setError('');
    setQuickPicks([]);
    setPendingProposal(null);
    setSteps([]);
    if (fromVoice) setLastHeard(clean);

    const cmd = parseItineraryCommand(clean, {
      pkg: pkgRef.current,
      options: optionsRef.current,
      delayOpen: getActiveBookingDelayOpen(),
    });

    if (cmd.kind === 'UNDO_LAST') {
      setInput('');
      if (lastUndoRef.current) {
        await handleUndo({ fromVoice });
      } else {
        const msg = 'There is no recent change to undo.';
        setReply(msg);
        if (fromVoice) speakLine(msg);
      }
      return;
    }

    if (cmd.kind === 'UNKNOWN') {
      const hint = isOptionsMode
        ? 'Say "pick the cheapest", "pick the fastest", or "choose the best rated" and I will select it for you.'
        : 'Try asking me to shift an attraction on Day 2, compare a cheaper hotel, test a 3-hour flight delay, or save this trip.';
      setReply(hint);
      playEarcon('error');
      if (fromVoice) speakLine(hint);
      return;
    }

    setBusy(true);
    setInput('');
    try {
      const outcome = await executeItineraryCommand(cmd, {
        pkg: pkgRef.current,
        onStep: (nextSteps) => {
          if (mountedRef.current) setSteps(nextSteps);
        },
        onOpenAtlas,
      });
      if (!mountedRef.current) return;
      playEarcon(outcome.ok ? 'complete' : 'error');
      setReply(outcome.speech);
      setPendingProposal(outcome.pendingProposal ?? null);
      setQuickPicks(outcome.quickPicks ?? []);
      // Only auto-speak out loud when the traveler spoke via microphone; typed/clicked requests stay silent.
      if (fromVoice) speakLine(outcome.speech);
    } catch (err) {
      if (mountedRef.current) {
        const msg = err?.message || 'Could not complete that request.';
        setError(msg);
        playEarcon('error');
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  runCommandRef.current = runCommand;

  useEffect(() => {
    mountedRef.current = true;
    const speaker = createConciergeVoice({
      onStateChange: (st) => {
        if (!mountedRef.current) return;
        setSpeakState(st);
        if (st === 'idle' || st === 'blocked') setSpokenSubtitle(null);
      },
      onSubtitleUpdate: (txt) => {
        if (mountedRef.current) setSpokenSubtitle(txt);
      },
      onLevelChange: (lvl) => {
        if (mountedRef.current) setSpeakLevel(lvl);
      },
    });
    speakerRef.current = speaker;

    const ctrl = createSpeechController({
      context: 'wanderline',
      SpeechCtor: speechCtor,
      onUpdate: (snap) => {
        if (!mountedRef.current) return;
        setVoiceSnap(snap);
        if (snap.status === 'listening' && (snap.finalText || snap.interimText)) {
          setInput([snap.finalText, snap.interimText].filter(Boolean).join(' '));
        }
        if (snap.status === 'error' && snap.errorMessage) {
          setError(snap.errorMessage);
          playEarcon('error');
        }
      },
      onFinal: (transcript) => {
        if (!mountedRef.current) return;
        setInput(transcript);
        playEarcon('stop');
        void runCommandRef.current?.(transcript, { fromVoice: true });
      },
    });
    controllerRef.current = ctrl;

    const onPtt = () => {
      if (!mountedRef.current) return;
      rootRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' });
      toggleMicRef.current?.();
    };
    window.addEventListener('clara:ptt-itinerary', onPtt);

    return () => {
      mountedRef.current = false;
      window.removeEventListener('clara:ptt-itinerary', onPtt);
      speaker.stop();
      ctrl.cancel();
    };
  }, [speechCtor]);

  const isListening = voiceSnap.status === 'listening' || voiceSnap.status === 'connecting';
  const isTranscribing = voiceSnap.status === 'transcribing';
  const isPreparingVoice = speakState === 'loading';
  const isSpeaking = speakState === 'speaking';
  const isAudioBlocked = speakState === 'blocked';
  const isComposing = isTranscribing || busy || isPreparingVoice;
  const micAvailable = Boolean(speechCtor || isSpeechSupported());

  function toggleMic() {
    if (busy) return;
    unlockConciergeAudio();
    speakerRef.current?.stop();
    if (isTranscribing) {
      controllerRef.current?.cancel();
      return;
    }
    if (isListening) {
      controllerRef.current?.stop();
      return;
    }
    setError('');
    void controllerRef.current?.start({ lang: 'en-IN', context: 'wanderline' });
  }
  toggleMicRef.current = toggleMic;

  function cycleVoicePreset() {
    unlockConciergeAudio();
    const idx = BRITISH_VOICE_PRESETS.findIndex((p) => p.id === voiceSettings.preset);
    const next = BRITISH_VOICE_PRESETS[(idx + 1) % BRITISH_VOICE_PRESETS.length];
    voiceSettings.setPreset(next.id);
    if (!voiceSettings.enabled) voiceSettings.setEnabled(true);
    void speakerRef.current?.speak('Hello, Clara here.', { voice: next.id, force: true });
  }

  const medallionState = isListening
    ? 'listening'
    : isComposing
      ? 'composing'
      : isSpeaking
        ? 'speaking'
        : 'idle';
  const medallionLevel = isListening ? voiceSnap.audioLevel : isSpeaking ? speakLevel : 0;

  const statusTag = isListening
    ? 'Listening'
    : isTranscribing
      ? 'Transcribing'
      : busy
        ? 'Checking'
        : isPreparingVoice
          ? 'Composing'
          : isSpeaking
            ? 'Speaking'
            : isAudioBlocked
              ? 'Tap ▸ to hear'
              : pendingProposal
                ? 'Review change'
                : 'Live Agent';

  // Never hide Clara's reply text behind voice synthesis latency.
  const visibleReply = (voiceSettings.enabled && isSpeaking && typeof spokenSubtitle === 'string' && spokenSubtitle.length > 0)
    ? spokenSubtitle
    : reply;
  const suggestions = isOptionsMode ? OPTION_SUGGESTIONS : PACKAGE_SUGGESTIONS;

  return (
    <section
      ref={rootRef}
      className={`talk-fill concierge concierge--editorial concierge--itinerary is-state-${medallionState}`}
      aria-label="Clara live itinerary concierge"
    >
      <header className="concierge__head">
        <div className="concierge__identity">
          <span className={`concierge__status-dot${isListening || isSpeaking || isComposing ? ' is-live' : ''}`} aria-hidden="true" />
          <span className="concierge__name">Clara</span>
          <span className="concierge__sep" aria-hidden="true">/</span>
          <span className="concierge__role">{isOptionsMode ? 'Option Concierge' : 'Live Itinerary Agent'}</span>
          <span className={`concierge__badge${isListening || isSpeaking || isComposing ? ' is-live' : ''}`}>{statusTag}</span>
        </div>

        <div className="concierge__tools" role="toolbar" aria-label="Itinerary concierge controls">
          <span className="concierge__kbd-hint" title="Push-to-talk shortcut">⌥ Space</span>
          <span className="concierge__hairline-div" aria-hidden="true" />
          <button
            type="button"
            className={`concierge__tool${voiceSettings.enabled ? ' is-on' : ' is-muted'}`}
            aria-pressed={voiceSettings.enabled}
            onClick={() => {
              unlockConciergeAudio();
              const next = !voiceSettings.enabled;
              voiceSettings.setEnabled(next);
              if (!next) speakerRef.current?.stop();
            }}
          >
            <span>{voiceSettings.enabled ? voiceSettings.presetLabel : 'Voice off'}</span>
          </button>
          {voiceSettings.enabled && (
            <button
              type="button"
              className="concierge__tool concierge__tool--icon"
              aria-label={`Switch British voice style, currently ${voiceSettings.presetLabel}`}
              onClick={cycleVoicePreset}
            >
              ↻
            </button>
          )}
        </div>
      </header>

      <div className="concierge__stage">
        <div className="concierge__medallion-col">
          <ClaraMedallion
            state={medallionState}
            level={medallionLevel}
            disabled={busy || !micAvailable}
            ariaLabel={isListening ? 'Stop itinerary voice input' : isTranscribing ? 'Cancel transcription' : 'Ask Clara to adjust itinerary'}
            ariaPressed={isListening}
            onClick={toggleMic}
          />
        </div>

        <div className="concierge__body-col">
          {steps.length > 0 && (
            <ol className="concierge__steps" aria-label="Clara live actions">
              {steps.map((st, idx) => (
                <li key={`${st.label}-${idx}`} className={`concierge__step is-${st.status}`}>
                  <span className="concierge__step-mark" aria-hidden="true">
                    {st.status === 'done' ? '✓' : '●'}
                  </span>
                  <span>{st.label}</span>
                </li>
              ))}
            </ol>
          )}

          {isListening && (
            <div className="concierge__acoustic" role="status" aria-live="polite">
              <div className="concierge__spectrum" aria-hidden="true">
                {SPECTRUM_WEIGHTS.map((w, idx) => (
                  <span
                    key={idx}
                    className="concierge__spectrum-bar"
                    style={{ height: `${Math.round(3 + w * Math.max(0.18, voiceSnap.audioLevel) * 18)}px` }}
                  />
                ))}
              </div>
              <p className="concierge__live-transcript">
                {voiceSnap.finalText && <span>{voiceSnap.finalText} </span>}
                {voiceSnap.interimText && <em className="talk-fill__interim">{voiceSnap.interimText}</em>}
                {!voiceSnap.finalText && !voiceSnap.interimText && (
                  <span className="concierge__listen-prompt">
                    Listening: tell Clara what to shift, compare, test, or save…
                  </span>
                )}
              </p>
            </div>
          )}

          {!isListening && (isTranscribing || busy) && (
            <div className="concierge__composing" role="status" aria-live="polite">
              <span className="concierge__composing-label">
                {isTranscribing ? 'Listening to your note' : 'Clara is checking live options'}
                <span className="concierge__dots" aria-hidden="true"><i /><i /><i /></span>
              </span>
              <span className="concierge__shimmer-rule" aria-hidden="true" />
            </div>
          )}

          {!isListening && !isTranscribing && !busy && (
            <div className="concierge__dialogue">
              <p className={`concierge__reply talk-fill__nudge${isSpeaking ? ' is-speaking' : ''}`} role="status" aria-live="polite">
                <span className="concierge__quote-text">{visibleReply}</span>
                {isSpeaking && <span className="concierge__cursor-bead" aria-hidden="true" />}
                {voiceSettings.enabled && (
                  <button
                    type="button"
                    className={`concierge__replay${isAudioBlocked ? ' is-blocked' : ''}`}
                    aria-label={isSpeaking ? 'Stop speaking' : 'Replay concierge reply'}
                    onClick={() => {
                      unlockConciergeAudio();
                      if (isSpeaking) speakerRef.current?.stop();
                      else speakLine(reply, { force: true });
                    }}
                  >
                    {isSpeaking ? '■' : isAudioBlocked ? '▸ Tap to hear' : '▸'}
                  </button>
                )}
              </p>

              {pendingProposal && (
                <div className="concierge__proposal" role="region" aria-label="Proposed itinerary change">
                  <p className="eyebrow">{pendingProposal.title}</p>
                  <p className="concierge__proposal-diff">
                    <strong>{pendingProposal.beforeLabel}</strong> → <strong>{pendingProposal.afterLabel}</strong>
                    {Number.isFinite(pendingProposal.priceDiff) && (
                      <> · <span>{pendingProposal.priceDiff === 0 ? 'Same total' : formatSignedINR(pendingProposal.priceDiff)}</span></>
                    )}
                    {Number.isFinite(pendingProposal.newTotal) && (
                      <> · New total {formatINR(pendingProposal.newTotal)}</>
                    )}
                  </p>
                  {pendingProposal.starDropWarning && (
                    <p className="concierge__proposal-warn">{pendingProposal.starDropWarning}</p>
                  )}
                  {pendingProposal.amenityNote && (
                    <p className="concierge__proposal-note">
                      {pendingProposal.amenityNote}{' '}
                      {pendingProposal.hotelOnlyUrl && (
                        <a className="link-button" href={pendingProposal.hotelOnlyUrl}>
                          Open Hotels &amp; stays →
                        </a>
                      )}
                    </p>
                  )}
                  <div className="concierge__proposal-actions">
                    <button
                      type="button"
                      className="btn btn--small btn--primary"
                      disabled={busy}
                      onClick={handleApplyProposal}
                    >
                      Apply change
                    </button>
                    {pendingProposal.browseTarget && (
                      <button
                        type="button"
                        className="btn btn--small"
                        disabled={busy}
                        onClick={() => {
                          const target = pendingProposal.browseTarget;
                          clearClaraHighlight();
                          setPendingProposal(null);
                          openChange(target);
                        }}
                      >
                        Browse all options
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn--small"
                      disabled={busy}
                      onClick={() => {
                        clearClaraHighlight();
                        setPendingProposal(null);
                        setReply('Kept your current itinerary unchanged.');
                      }}
                    >
                      Keep current
                    </button>
                  </div>
                </div>
              )}

              {(lastUndo || quickPicks.length > 0) && (
                <div className="concierge__picks" role="group" aria-label="Follow-up actions">
                  {lastUndo && (
                    <button
                      type="button"
                      className="concierge__pick"
                      disabled={busy}
                      onClick={() => void handleUndo()}
                    >
                      {lastUndo.label || 'Undo last change'}
                    </button>
                  )}
                  {quickPicks.map((p, idx) => (
                    <button
                      key={p.label}
                      type="button"
                      className="concierge__pick"
                      style={{ '--stagger-idx': idx }}
                      onClick={() => {
                        if (p.text) void runCommand(p.text);
                      }}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {!isListening && (
            <div className={`concierge__input-rail${isTranscribing || busy ? ' is-busy' : ''}`}>
              <input
                type="text"
                className="talk-fill__input concierge__input"
                aria-label="Ask Clara to adjust this itinerary"
                value={input}
                maxLength={500}
                disabled={busy || isTranscribing}
                placeholder={
                  isOptionsMode
                    ? 'Ask Clara: "pick the cheapest", "choose the best rated", or "open the fastest"'
                    : 'Ask Clara: "shift the Day 2 attraction", "find a cheaper hotel", "test 3h delay", or "save this trip"'
                }
                onChange={(e) => { speakerRef.current?.stop(); setInput(e.target.value); setError(''); }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    void runCommand(input);
                  }
                }}
              />
              <button
                type="button"
                className="concierge__submit"
                disabled={busy || isTranscribing || !input.trim()}
                onClick={() => { void runCommand(input); }}
              >
                {busy ? 'Working…' : 'Ask Clara'}
                {!busy && <span className="concierge__arrow" aria-hidden="true">→</span>}
              </button>
            </div>
          )}

          {lastHeard && !isListening && !isTranscribing && (
            <p className="talk-fill__heard">
              <span>Heard: “{lastHeard}”</span>
            </p>
          )}
          {error && <p className="talk-fill__error concierge__notice" role="alert">{error}</p>}
        </div>
      </div>

      <footer className="concierge__footer">
        <div className="talk-fill__samples concierge__samples concierge__samples--flush" aria-label="Concierge actions">
          <span className="talk-fill__samples-label">Ask</span>
          {suggestions.map((s) => (
            <button
              key={s.label}
              type="button"
              className="talk-fill__sample"
              disabled={busy || isListening || isTranscribing}
              onClick={() => { void runCommand(s.text); }}
            >
              {s.label}
            </button>
          ))}
        </div>
      </footer>
    </section>
  );
}
