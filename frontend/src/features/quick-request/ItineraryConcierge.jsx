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
import { formatDay, formatINR, formatSignedINR, plural, scrollToPlanner } from '../format.js';
import ClaraMedallion from './ClaraMedallion.jsx';
import {
  applyClaraProposal,
  executeItineraryCommand,
  getActiveBookingDelayOpen,
  parseItineraryCommand,
  undoClaraAction,
} from './itineraryActions.js';
import { freestDay, visitsOn } from './tripAnswers.js';
import './QuickRequest.css';

/** What to try first, written for the trip on screen. */
function tripSuggestions(pkg) {
  const open = freestDay(pkg);
  const visited = pkg.days?.find((d) => visitsOn(d).length);
  return [
    ...(visited ? [{ label: `What’s on Day ${visited.day_number}?`, text: `What is on day ${visited.day_number}?` }] : []),
    ...(open ? [{ label: `Add something to Day ${open.day_number}`, text: `Show attractions for day ${open.day_number}` }] : []),
    { label: 'Find a cheaper hotel', text: 'Find a cheaper hotel' },
    { label: 'What if our flight is late?', text: 'What if our flight is delayed by 3 hours?' },
    { label: 'Save this trip', text: 'Save this trip' },
  ];
}

const OPTION_SUGGESTIONS = [
  { label: 'Which is cheapest?', text: 'Which is the cheapest?' },
  { label: 'Which is fastest?', text: 'Which is the fastest?' },
  { label: 'Pick the best rated', text: 'Choose the best rated option' },
];

const ICONS = {
  close: 'M6 6l12 12M18 6L6 18',
  send: 'M12 19V5M6 11l6-6 6 6',
  play: 'M8 5.5v13l10-6.5z',
  stop: 'M7 7h10v10H7z',
  voice: 'M4 10v4h3l5 4V6L7 10zM15.5 9.5a4 4 0 0 1 0 5M18 7a8 8 0 0 1 0 10',
  mute: 'M4 10v4h3l5 4V6L7 10zM16 10l5 5M21 10l-5 5',
};
function Icon({ name }) {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICONS[name]} />
    </svg>
  );
}

/** Clara's compass, as on her voice button. */
const Mark = () => (
  <svg className="clara-mark" viewBox="0 0 32 32" aria-hidden="true">
    <circle cx="16" cy="16" r="14.5" />
    <path d="M16 6.5l2.6 6.9 6.9 2.6-6.9 2.6L16 25.5l-2.6-6.9L6.5 16l6.9-2.6z" />
  </svg>
);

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
  const suggestions = pkg ? tripSuggestions(pkg) : OPTION_SUGGESTIONS;
  const [input, setInput] = useState('');
  const open = useStore(bookingStore, (s) => s.claraOpen);
  const tripInView = useTripInView();
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState([]);
  const said = useStore(bookingStore, (s) => s.claraMessages);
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

  const say = (text, extra) => {
    addClaraMessage('clara', text, extra);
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
      setPendingProposal(null); // a change that did not fit will not fit on a second try
      if (outcome.ok) {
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
      places: (bookingStore.getState().meta.data?.countries ?? []).flatMap((country) => [country.name, ...(country.cities ?? [])]),
    });

    if (cmd.kind === 'CONFIRM') {
      await handleApplyProposal({ fromVoice });
      return;
    }
    if (cmd.kind === 'DISMISS') {
      dismissProposal();
      return;
    }
    // A question does not withdraw the change that is waiting for an answer.
    const keepProposal = cmd.kind === 'ANSWER' && !cmd.answer.asks ? pendingProposal : null;
    setQuickPicks([]);
    setPendingProposal(keepProposal);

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
        ? 'I’m not sure I follow. I can compare these holidays and open the one you like.'
        : 'I’m not sure I follow. I can tell you about this holiday or change it. You could try one of these.';
      say(hint);
      setQuickPicks(suggestions);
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
      if (cmd.pref) topicRef.current = { ...cmd, exclude: [...(cmd.exclude ?? []), ...(suggestedId ? [suggestedId] : [])] };
      else if (cmd.kind !== 'ANSWER') topicRef.current = cmd.kind === 'MOVE_ATTRACTION' ? { visit: cmd.named.ev.name } : null;
      else if (cmd.answer.visit || cmd.answer.option) topicRef.current = { visit: cmd.answer.visit, option: cmd.answer.option };
      say(outcome.speech, { ...(outcome.rows?.length && { rows: outcome.rows }), ...(outcome.link && { link: outcome.link }) });
      setPendingProposal(outcome.pendingProposal ?? keepProposal);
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
            : isOptionsMode
              ? `Comparing ${plural(options.length, 'holiday')}`
              : `${pkg.country}, ${[pkg.start_date, pkg.end_date].map((date) => formatDay(date).replace(/^\w+ /, '')).join(' to ')}`;
  const active = isListening || isComposing || isSpeaking;

  const lastReplyIndex = said.findLastIndex((m) => m.from === 'clara');
  // Never hide Clara's reply text behind voice synthesis latency.
  const textOf = (message, index) => (
    index === lastReplyIndex && voiceSettings.enabled && isSpeaking && spokenSubtitle ? spokenSubtitle : message.text
  );
  const activeStep = steps.at(-1)?.label;
  const idle = !busy && !isListening && !isTranscribing;
  function pick({ text, action }) {
    if (action !== 'EDIT_SEARCH') return void runCommand(text);
    showChangeOnPage();
    scrollToPlanner();
  }

  return createPortal(
    <div
      className={`clara-dock${open ? ' is-open' : ''}${tripInView || active ? '' : ' is-away'}`}
      onKeyDown={(e) => { if (e.key === 'Escape' && open) { e.stopPropagation(); closeChat(); } }}
    >
      {open && (
        <section id="clara-chat" className="clara-chat" aria-label="Chat with Clara">
          <header className="clara-chat__head">
            <Mark />
            <p className="clara-chat__who"><strong>Clara</strong> <span>{status}</span></p>
            <button
              type="button"
              className="clara-chat__icon"
              aria-pressed={voiceSettings.enabled}
              aria-label="Clara's voice"
              title={voiceSettings.enabled ? 'Clara reads replies to spoken questions. Turn off' : 'Let Clara read replies to spoken questions'}
              onClick={() => {
                unlockConciergeAudio();
                const next = !voiceSettings.enabled;
                voiceSettings.setEnabled(next);
                if (!next) speakerRef.current?.stop();
              }}
            >
              <Icon name={voiceSettings.enabled ? 'voice' : 'mute'} />
            </button>
            <button type="button" className="clara-chat__icon" aria-label="Close chat" onClick={closeChat}><Icon name="close" /></button>
          </header>

          <div className="clara-chat__thread" ref={threadRef}>
            {!said.length && (
              <div className="clara-chat__welcome">
                <p>{isOptionsMode ? 'Which of these feels right?' : `What shall we change in ${pkg.country}?`}</p>
                <span>{isOptionsMode ? 'Ask me to compare them, then I will open the one you like.' : 'Ask about any day, cost or flight. I show you every change before I make it.'}</span>
              </div>
            )}
            <ol className="clara-chat__messages" role="log" aria-label="Conversation with Clara">
              {said.map((message, index) => (
                <li key={index} className={`clara-chat__message is-${message.from}`}>
                  <p>
                    {textOf(message, index)}
                    {index === lastReplyIndex && voiceSettings.enabled && (
                      <button
                        type="button"
                        className={`clara-chat__play${isAudioBlocked ? ' is-blocked' : ''}`}
                        aria-label={isSpeaking ? 'Stop speaking' : 'Play this reply'}
                        onClick={() => {
                          unlockConciergeAudio();
                          if (isSpeaking) speakerRef.current?.stop();
                          else speakLine(message.text, { force: true });
                        }}
                      >
                        <Icon name={isSpeaking ? 'stop' : 'play'} />
                      </button>
                    )}
                  </p>
                  {message.rows && (
                    <dl className="clara-chat__facts">
                      {message.rows.map(([name, value], row) => <div key={row}><dt>{name}</dt><dd>{value}</dd></div>)}
                    </dl>
                  )}
                  {message.link && <a className="clara-chat__link" href={message.link.href}>{message.link.label}</a>}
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
              <div className="clara-chat__proposal" role="region" aria-label="Proposed itinerary change">
                <h3>{pendingProposal.title}</h3>
                <dl className="clara-chat__change">
                  <div><dt>Now</dt><dd>{pendingProposal.beforeLabel}</dd></div>
                  <div className="is-new"><dt>New</dt><dd>{pendingProposal.afterLabel}</dd></div>
                </dl>
                {(Number.isFinite(pendingProposal.priceDiff) || Number.isFinite(pendingProposal.newTotal)) && (
                  <p className="clara-chat__cost">
                    {Number.isFinite(pendingProposal.priceDiff) && (
                      <strong>{pendingProposal.priceDiff === 0 ? 'Same total' : formatSignedINR(pendingProposal.priceDiff)}</strong>
                    )}
                    {Number.isFinite(pendingProposal.newTotal) && <span>New total {formatINR(pendingProposal.newTotal)}</span>}
                  </p>
                )}
                {pendingProposal.starDropWarning && <p className="clara-chat__warn">{pendingProposal.starDropWarning}</p>}
                {pendingProposal.amenityNote && (
                  <p className="clara-chat__note">
                    {pendingProposal.amenityNote}{' '}
                    {pendingProposal.hotelOnlyUrl && <a href={pendingProposal.hotelOnlyUrl}>Open Hotels &amp; stays →</a>}
                  </p>
                )}
                <div className="clara-chat__actions">
                  <button type="button" className="btn btn--small btn--primary" onClick={() => void handleApplyProposal()}>
                    Apply change
                  </button>
                  <button type="button" className="btn btn--small" onClick={dismissProposal}>Keep current</button>
                  {pendingProposal.browseTarget && (
                    <button
                      type="button"
                      className="clara-chat__text"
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
                </div>
              </div>
            )}

            {idle && !pendingProposal && (lastUndo || quickPicks.length > 0 || !said.length) && (
              <div className={`clara-chat__picks${said.length ? '' : ' is-first'}`} role="group" aria-label="Suggestions">
                {lastUndo && (
                  <button type="button" onClick={() => void handleUndo()}>{lastUndo.label || 'Undo last change'}</button>
                )}
                {(said.length ? quickPicks : suggestions).map((entry) => (
                  <button key={entry.label} type="button" onClick={() => pick(entry)}>{entry.label}</button>
                ))}
              </div>
            )}
          </div>

          {error && <p className="talk-fill__error clara-chat__error" role="alert">{error}</p>}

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
              placeholder={isListening ? 'Listening…' : isOptionsMode ? 'Which is the cheapest?' : 'Ask or change anything'}
              onChange={(e) => { speakerRef.current?.stop(); setInput(e.target.value); setError(''); }}
            />
            <button type="submit" className="clara-chat__send" aria-label="Send" disabled={!idle || !input.trim()}>
              <Icon name="send" />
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
          <Mark />
          Ask Clara
          {(unread || pendingProposal) && <span className="clara-dock__dot" aria-hidden="true" />}
          {unread && <span className="clara-dock__sr">, new reply</span>}
        </button>
      )}
    </div>,
    document.body,
  );
}
