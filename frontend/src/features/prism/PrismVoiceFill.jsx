/**
 * Native Talk-to-Fill strip inside PRISM (`/?demo=prism`).
 *
 * Speak or type naturally: destination, dates, days, adults, budget, pace,
 * interests, and flexible cancellation fill directly into the PRISM controls
 * below with live visual pulse feedback and one-click Undo. Zero network calls
 * on mount; never triggers discovery automatically.
 */
import { useEffect, useId, useRef, useState } from 'react';
import { parsePrismRequest } from '../../services/quickRequestApi.js';
import { createConciergeVoice, unlockConciergeAudio, useConciergeVoiceSettings } from '../../services/speech/conciergeVoice.js';
import { playEarcon } from '../../services/speech/earcons.js';
import { createSpeechController, isSpeechSupported } from '../../services/speech/speechRecognizer.js';
import { offerElsewhere } from '../quick-request/claraPages.js';
import ClaraMedallion from '../quick-request/ClaraMedallion.jsx';
import { interestsAreChosen } from './prismState.js';
import '../quick-request/QuickRequest.css';

const WAVE_WEIGHTS = [0.35, 0.7, 0.5, 0.92, 1.0, 0.8, 0.94, 0.62, 0.82, 0.44];

const PRISM_SAMPLES = [
  { label: 'Kyoto · 5d · Food & Culture', text: '5 days in Kyoto from 10 April 2027, 2 adults, relaxed pace, street food, temples and nature, budget 80k, flexible cancellation' },
  { label: 'Bali · 4d · Spa & Beaches', text: 'Bali 4 days starting 12 April, couple, wellness spa and beaches, slow pace, ₹65,000' },
  { label: 'Dubai · Active · Shopping', text: 'Switch to Dubai for 3 days, active pace, skyscrapers, luxury malls and nightlife, budget 90k' },
];

export default function PrismVoiceFill({
  form,
  availableDestinations,
  supportedDateRange,
  recentlyFilled = [],
  canUndo = false,
  disabled = false,
  onLiveFill,
  onUndo,
  onPickCandidate,
  speechCtor,
  speechContext = 'prism',
  // The same bar serves other pages (sightseeing): they pass their own parser, examples and wording.
  parseRequest,
  samples = PRISM_SAMPLES,
  placeholder = 'Talk or type to fill: "5 days in Kyoto, relaxed pace, food & culture, ₹80,000"',
  listeningHint = 'Listening… say destination, days, budget, pace & interests',
  label = 'Talk or type to fill PRISM preferences',
  inputLabel = 'Talk or type to fill PRISM form',
  autoRunText = '',
  autoRunVoice = false,
}) {
  const [input, setInput] = useState('');
  const [lastHeard, setLastHeard] = useState('');
  const optionsId = useId();
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [lang, setLang] = useState('en-IN');
  const [parsing, setParsing] = useState(false);
  const [lastResult, setLastResult] = useState(null);
  const [error, setError] = useState('');
  const [voiceSnap, setVoiceSnap] = useState({
    status: 'idle', provider: 'browser', finalText: '', interimText: '', audioLevel: 0, errorCode: null, errorMessage: null,
  });
  const [speakState, setSpeakState] = useState('idle');
  const [speakLevel, setSpeakLevel] = useState(0);
  const [spokenSubtitle, setSpokenSubtitle] = useState(null);
  const voiceSettings = useConciergeVoiceSettings();

  const controllerRef = useRef(null);
  const speakerRef = useRef(null);
  const abortRef = useRef(null);
  const formRef = useRef(form);
  const voiceSettingsRef = useRef(voiceSettings);
  const runPrismFillRef = useRef(null);
  const mountedRef = useRef(true);
  const inputRef = useRef(null);
  const prevVoiceStatusRef = useRef('idle');

  useEffect(() => { formRef.current = form; }, [form]);
  useEffect(() => { voiceSettingsRef.current = voiceSettings; }, [voiceSettings]);

  async function runPrismFill(rawText, { fromVoice = false } = {}) {
    const clean = String(rawText || '').trim();
    if (!clean || disabled || clean.length > 2000) return;
    speakerRef.current?.stop();
    abortRef.current?.abort();
    const abort = new AbortController();
    abortRef.current = abort;
    setParsing(true);
    setError('');
    if (fromVoice) setLastHeard(clean);
    try {
      const parsed = parseRequest ? await parseRequest(clean, { signal: abort.signal }) : await parsePrismRequest(clean, {
        signal: abort.signal,
        currentForm: {
          ...formRef.current,
          ...(interestsAreChosen(formRef.current.interests ?? []) ? { interests_chosen: true } : {}),
        },
        availableDestinations,
        supportedDateRange,
      });
      if (!mountedRef.current || abort.signal.aborted) return;
      const outcome = sightseeing
        ? await onLiveFill?.(parsed, { signal: abort.signal })
        : onLiveFill?.(parsed);
      if (!mountedRef.current || abort.signal.aborted || outcome?.cancelled) return;
      const feedback = { ...parsed, ...(outcome?.reply && { concierge_reply: outcome.reply }),
        link: parseRequest ? parsed.link : offerElsewhere(clean, 'stays', { filled: outcome?.applied?.length }) };
      setLastResult(feedback);
      if (outcome?.applied?.length || outcome?.reset) {
        playEarcon('filled');
        setInput('');
        if (!fromVoice) setLastHeard('');
      } else if (parsed.status === 'UNSUPPORTED_INTENT') {
        playEarcon('error');
      }
      const spoken = [feedback.concierge_reply || feedback.next_prompt, feedback.link?.why].filter(Boolean).join(' ');
      // Only auto-speak out loud when the traveler spoke by voice; typed requests stay silent.
      if (fromVoice && spoken && voiceSettingsRef.current.enabled) {
        setSpokenSubtitle('');
        void speakerRef.current?.speak(spoken, { voice: voiceSettingsRef.current.preset });
      }
    } catch (err) {
      if (mountedRef.current && !abort.signal.aborted && err?.name !== 'AbortError') {
        setError(err?.message || 'Could not parse that preference. Please try again.');
        playEarcon('error');
      }
    } finally {
      if (mountedRef.current && !abort.signal.aborted) setParsing(false);
    }
  }

  runPrismFillRef.current = runPrismFill;

  useEffect(() => {
    mountedRef.current = true;
    const speaker = createConciergeVoice({
      onStateChange: (st) => {
        if (!mountedRef.current) return;
        setSpeakState(st);
        if (st === 'idle' || st === 'blocked') setSpokenSubtitle(null);
      },
      onSubtitleUpdate: (txt) => { if (mountedRef.current) setSpokenSubtitle(txt); },
      onLevelChange: (lvl) => { if (mountedRef.current) setSpeakLevel(lvl); },
    });
    speakerRef.current = speaker;
    const ctrl = createSpeechController({
      context: speechContext,
      SpeechCtor: speechCtor,
      onUpdate: (snap) => {
        if (!mountedRef.current) return;
        const prev = prevVoiceStatusRef.current;
        prevVoiceStatusRef.current = snap.status;
        setVoiceSnap(snap);
        if (snap.status === 'listening' && prev !== 'listening') {
          playEarcon('start');
        }
        if (snap.status === 'listening' && (snap.finalText || snap.interimText)) {
          setInput([snap.finalText, snap.interimText].filter(Boolean).join(' '));
        }
        if (snap.status === 'error' && snap.errorMessage) {
          setError(snap.errorMessage);
          if (speechContext === 'sightseeing') requestAnimationFrame(() => inputRef.current?.focus());
          playEarcon('error');
        }
      },
      onFinal: (transcript) => {
        if (!mountedRef.current) return;
        setInput(transcript);
        playEarcon('stop');
        void runPrismFillRef.current?.(transcript, { fromVoice: true });
      },
    });
    controllerRef.current = ctrl;
    return () => {
      mountedRef.current = false;
      speaker.stop();
      ctrl.cancel();
      abortRef.current?.abort();
    };
  }, [speechCtor, speechContext]);

  // A request handed over from another page (the home page's Ask Clara box) runs once.
  const autoRan = useRef(false);
  useEffect(() => {
    if (!autoRunText || autoRan.current || disabled) return;
    // Wait out the development effect replay. A destination change may disable
    // this mounted bar temporarily but must never replay the home request.
    const timer = setTimeout(() => {
      autoRan.current = true;
      setInput(autoRunText);
      void runPrismFillRef.current?.(autoRunText, { fromVoice: autoRunVoice });
    }, 0);
    return () => clearTimeout(timer);
  }, [autoRunText, autoRunVoice, disabled]);

  const isListening = voiceSnap.status === 'listening' || voiceSnap.status === 'connecting';
  const isTranscribing = voiceSnap.status === 'transcribing';
  const sightseeing = speechContext === 'sightseeing';
  const micAvailable = sightseeing || Boolean(speechCtor || isSpeechSupported());

  function toggleMic() {
    if (disabled) return;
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
    void controllerRef.current?.start({ lang, context: speechContext });
  }

  const candidateIssues = (lastResult?.issues ?? []).filter((i) => i.candidates?.length);
  // When a phrase isn't understood, Clara's reply already says what is set so far; the generic notice would ask for it all again.
  const errorIssues = (lastResult?.issues ?? []).filter((i) => i.severity === 'error' && !i.candidates?.length
    && !(i.code === 'UNSUPPORTED_INTENT' && lastResult.concierge_reply));
  // Notes Clara's reply already says are not listed a second time.
  const warningIssues = (lastResult?.issues ?? []).filter((i) => (i.severity === 'warning' || i.severity === 'clarification') && !i.candidates?.length
    && !lastResult.concierge_reply?.includes(i.message));

  const voiceControls = (
    <>
      <button
        type="button"
        className="talk-fill__chip-btn"
        aria-label={`PRISM speech language: ${lang === 'en-IN' ? 'Indian English' : 'Hindi and Hinglish'}`}
        onClick={() => {
          const next = lang === 'en-IN' ? 'hi-IN' : 'en-IN';
          setLang(next);
          if (isListening) {
            controllerRef.current?.cancel();
            void controllerRef.current?.start({ lang: next, context: speechContext });
          }
        }}
      >
        {lang === 'en-IN' ? 'EN-IN' : 'हिं+EN'}
      </button>
      <button
        type="button"
        className={`talk-fill__chip-btn${voiceSettings.enabled ? ' is-on' : ' is-muted'}`}
        title={voiceSettings.enabled ? 'Mute Clara UK concierge voice' : 'Enable Clara UK concierge voice'}
        aria-label={voiceSettings.enabled ? 'Mute British concierge voice' : 'Enable British concierge voice'}
        aria-pressed={voiceSettings.enabled}
        onClick={() => {
          const next = !voiceSettings.enabled;
          voiceSettings.setEnabled(next);
          if (!next) speakerRef.current?.stop();
        }}
      >
        {voiceSettings.enabled ? (speakState === 'speaking' ? 'UK ●' : 'UK ♪') : 'UK ✕'}
      </button>
    </>
  );

  return (
    <section className={`talk-fill prism-voice-fill${sightseeing ? ' prism-voice-fill--sightseeing' : ''}`} aria-label={label}>
      <div className={`talk-fill__bar${isListening ? ' is-listening' : ''}${isTranscribing ? ' is-transcribing' : ''}`}>
        <ClaraMedallion
          compact
          state={isListening ? 'listening' : (isTranscribing || parsing || speakState === 'loading') ? 'composing' : speakState === 'speaking' ? 'speaking' : 'idle'}
          level={isListening ? voiceSnap.audioLevel : speakState === 'speaking' ? speakLevel : 0}
          disabled={disabled || !micAvailable}
          ariaLabel={isListening ? 'Stop PRISM voice input' : isTranscribing ? 'Cancel PRISM transcription' : speechContext === 'sightseeing' ? 'Ask Clara by voice' : 'Speak PRISM preferences'}
          ariaPressed={isListening}
          onClick={toggleMic}
        />

        <div className="talk-fill__input-wrap">
          {isListening ? (
            <div className="talk-fill__live-caption" role="status" aria-live="polite">
              <span className="talk-fill__wave" aria-hidden="true">
                {WAVE_WEIGHTS.map((w, idx) => (
                  <span
                    key={idx}
                    className="talk-fill__wave-bar"
                    style={{ height: `${Math.round(5 + w * Math.max(0.25, voiceSnap.audioLevel) * 16)}px` }}
                  />
                ))}
              </span>
              <span className="talk-fill__caption-text">
                {voiceSnap.finalText && <span>{voiceSnap.finalText} </span>}
                {voiceSnap.interimText && <em className="talk-fill__interim">{voiceSnap.interimText}</em>}
                {!voiceSnap.finalText && !voiceSnap.interimText && (
                  <span className="talk-fill__placeholder">{voiceSnap.status === 'connecting' ? 'Starting microphone…' : listeningHint}</span>
                )}
              </span>
            </div>
          ) : (
            <input
              ref={inputRef}
              type="text"
              className="talk-fill__input"
              aria-label={inputLabel}
              value={input}
              maxLength={2000}
              disabled={disabled || isTranscribing}
              placeholder={
                isTranscribing
                  ? 'Transcribing speech…'
                  : placeholder
              }
              onChange={(e) => { setInput(e.target.value); setError(''); setLastHeard(''); }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  unlockConciergeAudio();
                  void runPrismFill(input);
                }
              }}
            />
          )}
        </div>

        <div className="talk-fill__controls">
          {sightseeing ? (
            <button
              type="button"
              className="talk-fill__options"
              aria-label="Examples and voice settings"
              title="Examples and voice settings"
              aria-controls={optionsId}
              aria-expanded={optionsOpen}
              onClick={() => setOptionsOpen(open => !open)}
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden="true">
                <path d="M3 7h3m5 0h10M3 17h10m5 0h3" />
                <circle cx="8.5" cy="7" r="2.5" />
                <circle cx="15.5" cy="17" r="2.5" />
              </svg>
            </button>
          ) : voiceControls}
          <button
            type="button"
            className="btn btn--primary btn--small"
            disabled={disabled || parsing || (!sightseeing && (isTranscribing || !input.trim()))}
            onClick={() => {
              if (sightseeing && (isListening || isTranscribing || !input.trim())) toggleMic();
              else { unlockConciergeAudio(); void runPrismFill(input); }
            }}
          >
            {sightseeing
              ? (isListening ? 'Stop' : isTranscribing ? 'Cancel' : parsing ? 'Searching…' : input.trim() ? 'Search' : 'Ask Clara')
              : parsing ? 'Filling…' : 'Fill'}
          </button>
        </div>
      </div>

      {(recentlyFilled.length > 0 || canUndo) && (
        <div className="talk-fill__slots">
          {recentlyFilled.map((k) => (
            <span key={k} className="talk-fill__slot is-filled is-fresh">
              ✓ {k.replace('_', ' ')}
            </span>
          ))}
          {canUndo && (
            <button type="button" className="link-button talk-fill__undo" onClick={onUndo}>
              Undo
            </button>
          )}
        </div>
      )}

      {candidateIssues.length > 0 && (
        <div className="talk-fill__choices">
          {candidateIssues.map((issue, idx) => (
            <div key={`${issue.field}-${idx}`} className="talk-fill__choice-row">
              <span>{issue.message}</span>
              <span className="talk-fill__choice-btns">
                {issue.candidates.map((cand) => (
                  <button
                    key={String(cand)}
                    type="button"
                    className="talk-fill__choice-pill"
                    onClick={() => {
                      onPickCandidate?.(issue.field, cand);
                      playEarcon('filled');
                      setLastResult((prev) => prev
                        ? { ...prev, issues: (prev.issues ?? []).filter((it) => it !== issue) }
                        : prev);
                    }}
                  >
                    {String(cand)}
                  </button>
                ))}
              </span>
            </div>
          ))}
        </div>
      )}

      {lastHeard && !isListening && !isTranscribing && (
        <p className="talk-fill__heard">
          <span>Heard: “{lastHeard}”</span>
          <button
            type="button"
            className="link-button talk-fill__heard-edit"
            onClick={() => {
              setInput(lastHeard);
              setLastHeard('');
              inputRef.current?.focus();
            }}
          >
            Edit
          </button>
        </p>
      )}
      {error && <p className="talk-fill__error" role="alert">{error}</p>}
      {!error && errorIssues.length > 0 && <p className="talk-fill__error" role="alert">{errorIssues[0].message}</p>}
      {!error && warningIssues.length > 0 && (
        <ul className="talk-fill__warnings" role="status" style={{ margin: '0.35rem 0 0', paddingLeft: '1.15rem', fontSize: '0.9rem' }}>
          {warningIssues.map((w, idx) => (
            <li key={`${w.code || w.field}-${idx}`}>{w.message}</li>
          ))}
        </ul>
      )}
      {!error && errorIssues.length === 0 && (lastResult?.concierge_reply || lastResult?.next_prompt) && !candidateIssues.some((ci) => ci.message === (lastResult.concierge_reply || lastResult.next_prompt)) && (() => {
        const fullLine = lastResult.concierge_reply || lastResult.next_prompt;
        const shown = (voiceSettings.enabled && speakState === 'speaking' && spokenSubtitle) ? spokenSubtitle : fullLine;
        return (
          <p className="concierge__reply talk-fill__nudge" role="status" aria-live="polite">
            {shown}
          </p>
        );
      })()}
      {!error && lastResult?.link && (
        <p className="talk-fill__elsewhere">
          {lastResult.link.why} <a href={lastResult.link.href}>{lastResult.link.label}</a>
        </p>
      )}

      <div
        id={optionsId}
        className="talk-fill__samples"
        hidden={sightseeing && !optionsOpen}
        aria-label={sightseeing ? 'Examples and voice settings' : 'PRISM voice fill examples'}
      >
        {sightseeing && voiceControls}
        <span className="talk-fill__samples-label">Try:</span>
        {samples.map((s) => (
          <button
            key={s.label}
            type="button"
            className="talk-fill__sample"
            disabled={disabled || parsing || isListening || isTranscribing}
            onClick={() => {
              setInput(s.text);
              void runPrismFill(s.text);
            }}
          >
            {s.label}
          </button>
        ))}
      </div>
    </section>
  );
}
