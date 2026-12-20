/**
 * ItineraryConcierge: Clara's chat box while a trip (or the list of trip options) is on screen.
 *
 * A small "Ask Clara" button in the bottom-right corner that opens a chat window above it. Rendered by
 * `PackagePanel` (open PLANNED itinerary) and `PackageOptions` (pick-your-trip screen) into <body>, so it
 * takes no room in the page. Listens by voice (`⌥ Space` or the mic) or text, previews authoritative backend swaps before applying (with one-click Undo), and only
 * speaks out loud when the traveler initiates voice input (or presses ▸ replay).
 */
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  createConciergeVoice,
  unlockConciergeAudio,
  useConciergeVoiceSettings,
} from '../../services/speech/conciergeVoice.js';
import { playEarcon } from '../../services/speech/earcons.js';
import { createSpeechController, isSpeechSupported } from '../../services/speech/speechRecognizer.js';
import { addClaraMessage, bookingStore, clearClaraHighlight, openChange, setClaraOpen } from '../../state/bookingStore.js';
import { useStore } from '../../state/store.js';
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

/** True while the trip is on screen. The chat belongs to the trip, so it steps aside when the traveler scrolls back up to the form. */
function useTripInView() {
  const [inView, setInView] = useState(true);
  useEffect(() => {
    const trip = document.getElementById('holiday');
    if (!trip || typeof IntersectionObserver === 'undefined') return undefined;
    const observer = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), { rootMargin: '0px 0px -25% 0px' });
    observer.observe(trip);
    return () => observer.disconnect();
  }, []);
  return inView;
}

export default function ItineraryConcierge({ pkg = null, options = null, onOpenAtlas, speechCtor }) {
  const isOptionsMode = Boolean(!pkg && Array.isArray(options) && options.length > 0);
  const [input, setInput] = useState('');
  const open = useStore(bookingStore, (s) => s.claraOpen);
  const tripInView = useTripInView();
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState([]);
  const said = useStore(bookingStore, (s) => s.claraMessages);
  const messages = said.length ? said : [{
    from: 'clara',
    text: isOptionsMode
      ? 'Tell me which option feels right (cheapest, fastest, or best rated) and I will open it for you.'
      : 'Ask me to shift an attraction, compare a cheaper hotel, test a flight delay, or save this trip.',
  }];
  const [unread, setUnread] = useState(false);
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
  const inputRef = useRef(null);
  const launcherRef = useRef(null);
  const threadRef = useRef(null);
  const openRef = useRef(open);
  openRef.current = open;
  // The last thing asked about, so "something cheaper" or "with a pool" continues it instead of starting over.
  const topicRef = useRef(null);

  const say = (text) => {
    addClaraMessage('clara', text);
    if (!openRef.current) setUnread(true);
  };

  function openChat() {
    setUnread(false);
    setClaraOpen(true);
  }

  function closeChat() {
    if (controllerRef.current) controllerRef.current.cancel();
    speakerRef.current?.stop();
    setClaraOpen(false);
    requestAnimationFrame(() => launcherRef.current?.focus());
  }

  useEffect(() => { if (open) inputRef.current?.focus({ preventScroll: true }); }, [open]);
  // Keep the newest message in view. Not scrollIntoView: it would also move the page, away from the change being shown.
  useEffect(() => { if (threadRef.current) threadRef.current.scrollTop = threadRef.current.scrollHeight; }, [open, said, busy, pendingProposal, quickPicks, voiceSnap.status]);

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

  /** On a phone the chat covers most of the trip: step aside so the saved change can be seen. */
  function showChangeOnPage() {
    if (!window.matchMedia?.('(max-width: 640px)')?.matches) return;
    openRef.current = false;
    setClaraOpen(false);
  }

  function dismissProposal() {
    clearClaraHighlight();
    setPendingProposal(null);
    say('Kept your current itinerary unchanged.');
  }

  async function handleApplyProposal({ fromVoice = false } = {}) {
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
      if (outcome.ok) {
        setPendingProposal(null);
        setLastUndo(outcome.undoAction ?? null);
        setQuickPicks(outcome.quickPicks ?? []);
        showChangeOnPage();
      }
      say(outcome.speech);
      if (fromVoice) speakLine(outcome.speech);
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
      if (outcome.ok) {
        setLastUndo(null);
        showChangeOnPage();
      }
      say(outcome.speech);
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
    setInput('');
    setSteps([]);
    addClaraMessage('you', clean);

    const cmd = parseItineraryCommand(clean, {
      pkg: pkgRef.current,
      options: optionsRef.current,
      delayOpen: getActiveBookingDelayOpen(),
      hasProposal: Boolean(pendingProposal),
      previous: topicRef.current,
    });

    if (cmd.kind === 'CONFIRM') {
      await handleApplyProposal({ fromVoice });
      return;
    }
    if (cmd.kind === 'DISMISS') {
      dismissProposal();
      return;
    }
    setQuickPicks([]);
    setPendingProposal(null);

    if (cmd.kind === 'UNDO_LAST') {
      if (lastUndoRef.current) {
        await handleUndo({ fromVoice });
      } else {
        const msg = 'There is no recent change to undo.';
        say(msg);
        if (fromVoice) speakLine(msg);
      }
      return;
    }

    if (cmd.kind === 'UNKNOWN') {
      const hint = isOptionsMode
        ? 'Say "pick the cheapest", "pick the fastest", or "choose the best rated" and I will select it for you.'
        : 'Try asking me to shift an attraction on Day 2, compare a cheaper hotel, test a 3-hour flight delay, or save this trip.';
      say(hint);
      playEarcon('error');
      if (fromVoice) speakLine(hint);
      return;
    }

    setBusy(true);
    try {
      const outcome = await executeItineraryCommand(cmd, {
        pkg: pkgRef.current,
        onStep: (nextSteps) => {
          if (mountedRef.current) setSteps(nextSteps);
        },
        onOpenAtlas,
      });
      if (!mountedRef.current) {
        // choosing an option replaces this list with the trip, whose own chat shows the reply
        if (cmd.kind === 'CHOOSE_OPTION' && bookingStore.getState().result.packageId) addClaraMessage('clara', outcome.speech);
        return;
      }
      playEarcon(outcome.ok ? 'complete' : 'error');
      const suggestedId = outcome.pendingProposal?.suggestedId;
      topicRef.current = cmd.pref ? { ...cmd, exclude: [...(cmd.exclude ?? []), ...(suggestedId ? [suggestedId] : [])] } : null;
      say(outcome.speech);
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
      setUnread(false);
      setClaraOpen(true);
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

  const medallionState = isListening
    ? 'listening'
    : isComposing
      ? 'composing'
      : isSpeaking
        ? 'speaking'
        : 'idle';
  const medallionLevel = isListening ? voiceSnap.audioLevel : isSpeaking ? speakLevel : 0;

  const status = isListening
    ? 'Listening'
    : isTranscribing
      ? 'Transcribing'
      : busy
        ? 'Checking'
        : isPreparingVoice
          ? 'Composing'
          : isSpeaking
            ? 'Speaking'
            : pendingProposal
              ? 'Review change'
              : isOptionsMode ? 'Helps you choose' : 'Helps you adjust this trip';
  const active = isListening || isComposing || isSpeaking;

  const lastReplyIndex = messages.findLastIndex((m) => m.from === 'clara');
  // Never hide Clara's reply text behind voice synthesis latency.
  const textOf = (message, index) => (
    index === lastReplyIndex && voiceSettings.enabled && isSpeaking && spokenSubtitle ? spokenSubtitle : message.text
  );
  const suggestions = isOptionsMode ? OPTION_SUGGESTIONS : PACKAGE_SUGGESTIONS;
  const activeStep = steps.at(-1)?.label;

  return createPortal(
    <div
      className={`clara-dock concierge--itinerary${open ? ' is-open' : ''}${tripInView || active ? '' : ' is-away'}`}
      onKeyDown={(e) => { if (e.key === 'Escape' && open) { e.stopPropagation(); closeChat(); } }}
    >
      {open && (
        <section id="clara-chat" className={`clara-chat concierge is-state-${medallionState}`} aria-label="Chat with Clara">
          <header className="clara-chat__head">
            <span className={`concierge__status-dot${active ? ' is-live' : ''}`} aria-hidden="true" />
            <p className="clara-chat__who"><strong>Clara</strong> <span>{status}</span></p>
            <button
              type="button"
              className={`concierge__tool${voiceSettings.enabled ? ' is-on' : ' is-muted'}`}
              aria-pressed={voiceSettings.enabled}
              aria-label="Clara's voice"
              onClick={() => {
                unlockConciergeAudio();
                const next = !voiceSettings.enabled;
                voiceSettings.setEnabled(next);
                if (!next) speakerRef.current?.stop();
              }}
            >
              {voiceSettings.enabled ? 'Voice on' : 'Voice off'}
            </button>
            <button type="button" className="clara-chat__close" aria-label="Close chat" onClick={closeChat}>×</button>
          </header>

          <div className="clara-chat__thread" ref={threadRef}>
            <ol className="clara-chat__messages" role="log" aria-label="Conversation with Clara">
              {messages.map((message, index) => (
                <li key={index} className={`clara-chat__message is-${message.from}`}>
                  <span>{textOf(message, index)}</span>
                  {index === lastReplyIndex && voiceSettings.enabled && (
                    <button
                      type="button"
                      className={`concierge__replay${isAudioBlocked ? ' is-blocked' : ''}`}
                      aria-label={isSpeaking ? 'Stop speaking' : 'Play this reply'}
                      onClick={() => {
                        unlockConciergeAudio();
                        if (isSpeaking) speakerRef.current?.stop();
                        else speakLine(message.text, { force: true });
                      }}
                    >
                      {isSpeaking ? '■' : isAudioBlocked ? '▸ Tap to hear' : '▸'}
                    </button>
                  )}
                </li>
              ))}
            </ol>

            {(busy || isTranscribing) && (
              <p className="clara-chat__working" role="status">
                {isTranscribing ? 'Writing down what you said' : activeStep ?? 'Checking live options'}
                <span className="concierge__dots" aria-hidden="true"><i /><i /><i /></span>
              </p>
            )}

            {pendingProposal && !busy && (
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
                  <button type="button" className="btn btn--small btn--primary" onClick={() => void handleApplyProposal()}>
                    Apply change
                  </button>
                  {pendingProposal.browseTarget && (
                    <button
                      type="button"
                      className="btn btn--small"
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
                  <button type="button" className="btn btn--small" onClick={dismissProposal}>Keep current</button>
                </div>
              </div>
            )}

            {!busy && !isListening && !isTranscribing && !pendingProposal && (
              <div className="concierge__picks" role="group" aria-label="Suggestions">
                {lastUndo && (
                  <button type="button" className="concierge__pick" onClick={() => void handleUndo()}>
                    {lastUndo.label || 'Undo last change'}
                  </button>
                )}
                {(lastUndo || quickPicks.length ? quickPicks : suggestions).map((pick) => (
                  <button key={pick.label} type="button" className="concierge__pick" onClick={() => void runCommand(pick.text)}>
                    {pick.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          {error && <p className="talk-fill__error concierge__notice clara-chat__error" role="alert">{error}</p>}

          <form
            className="clara-chat__composer"
            onSubmit={(e) => {
              e.preventDefault();
              void runCommand(input);
            }}
          >
            <ClaraMedallion
              compact
              state={medallionState}
              level={medallionLevel}
              disabled={busy || !micAvailable}
              ariaLabel={isListening ? 'Stop listening' : isTranscribing ? 'Cancel transcription' : 'Talk to Clara'}
              ariaPressed={isListening}
              onClick={toggleMic}
            />
            <input
              ref={inputRef}
              type="text"
              className="clara-chat__input"
              aria-label="Ask Clara to adjust this itinerary"
              value={input}
              maxLength={500}
              readOnly={busy || isListening || isTranscribing}
              placeholder={isListening ? 'Listening…' : isOptionsMode ? 'Try "pick the cheapest"' : 'Try "find a cheaper hotel"'}
              onChange={(e) => { speakerRef.current?.stop(); setInput(e.target.value); setError(''); }}
            />
            <button type="submit" className="clara-chat__send" aria-label="Send" disabled={busy || isListening || isTranscribing || !input.trim()}>
              ↑
            </button>
          </form>
        </section>
      )}

      {!open && (
        <button
          ref={launcherRef}
          type="button"
          className="clara-dock__launcher"
          aria-expanded="false"
          onClick={openChat}
        >
          <span className={`concierge__status-dot${unread || pendingProposal || active ? ' is-live' : ''}`} aria-hidden="true" />
          Ask Clara
          {unread && <span className="clara-dock__sr">, new reply</span>}
        </button>
      )}
    </div>,
    document.body,
  );
}
