/**
 * Clara: Classical-Modern In-App British Travel Concierge.
 *
 * Architectural Swiss-editorial voice & live-fill surface aligned with Wanderline's
 * 60/30/10 visual system: bespoke orbital compass medallion (`ClaraMedallion`),
 * real-time word-synced editorial serif speech reveal, staggered contextual quick
 * picks, animated dossier completion hairline, and automatic Flexible Dates heatmap.
 * Never submits a holiday search automatically.
 */
import { useEffect, useRef, useState } from 'react';
import { parseQuickRequest } from '../../services/quickRequestApi.js';
import {
  BRITISH_VOICE_PRESETS,
  createConciergeVoice,
  unlockConciergeAudio,
  useConciergeVoiceSettings,
} from '../../services/speech/conciergeVoice.js';
import { playEarcon } from '../../services/speech/earcons.js';
import { createSpeechController, isSpeechSupported } from '../../services/speech/speechRecognizer.js';
import { buildPrismHandoffUrl } from '../format.js';
import { QUICK_FIELDS } from './applyableFields.js';
import ClaraMedallion from './ClaraMedallion.jsx';
import { offerElsewhere } from './claraPages.js';
import { exampleAnswer, nextQuestion } from './claraQuestions.js';

// Symmetrical tapered cosine envelope for the 18-bar fine acoustic line spectrum
const SPECTRUM_WEIGHTS = [
  0.22, 0.34, 0.48, 0.62, 0.78, 0.88, 0.96, 1.0, 0.92,
  0.98, 0.9, 0.8, 0.68, 0.54, 0.42, 0.3, 0.24, 0.18,
];

const GREETING = "Hello, tell me where you're dreaming of going, and I'll arrange the details for you.";

const EMPTY_SAMPLES = [
  { label: 'Japan · 6N · Family', text: "I want to take a trip to Japan for 6 nights, it's me, my brother and my parents, all adults, under 3.5 lakhs" },
  { label: 'Flexible dates · Bali', text: "I'm flexible with the dates for a 5 night Bali trip from Mumbai for two of us, budget 2.5 lakh" },
  { label: 'Singapore · 4N · Solo', text: 'Solo trip to Singapore from Chennai starting 12 April 2027 for 4 nights, under 1.5 lakh' },
];

const FOLLOWUP_SAMPLES = [
  { label: 'Flexible with dates', text: "I'm flexible with the dates, show me the date prices" },
  { label: 'Make it 5 nights', text: 'Actually make it 5 nights' },
  { label: 'Budget 4 lakh', text: 'Change budget to 4 lakh' },
];

function shortDisplay(field, value, departures) {
  if (value === '' || value == null) return null;
  if (field === 'departure') {
    const hit = departures.find((d) => d.airport === value);
    return hit ? `${hit.city} (${hit.airport})` : value;
  }
  if (field === 'budget') {
    const n = Number(String(value).replace(/[₹,\s]/g, ''));
    return Number.isFinite(n) && n > 0 ? `₹${n.toLocaleString('en-IN')}` : String(value);
  }
  if (field === 'start_date') {
    const dt = new Date(`${value}T00:00:00`);
    return Number.isNaN(dt.getTime()) ? value : dt.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
  }
  if (field === 'nights') return `${value}N`;
  if (field === 'adults') return `${value} ${Number(value) === 1 ? 'adult' : 'adults'}`;
  if (field === 'child_ages') return `Kids: ${value}`;
  return String(value);
}

export function MicSvg({ size = 16 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.85"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="9" y="2.5" width="6" height="11.5" rx="3" />
      <path d="M5.5 10.5a6.5 6.5 0 0 0 13 0" />
      <line x1="12" y1="17.5" x2="12" y2="21" />
      <line x1="8.5" y1="21" x2="15.5" y2="21" />
    </svg>
  );
}

function SpeakerSvg({ muted = false, size = 13 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.85"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
      {muted ? (
        <>
          <line x1="23" y1="9" x2="17" y2="15" />
          <line x1="17" y1="9" x2="23" y2="15" />
        </>
      ) : (
        <>
          <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
          <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
        </>
      )}
    </svg>
  );
}

export function VoiceFillToggle({ open, listening, transcribing = false, speaking = false, onClick }) {
  const active = listening || transcribing || speaking;
  const label = listening
    ? 'Listening…'
    : transcribing
      ? 'Transcribing…'
      : speaking
        ? 'Clara speaking…'
        : 'Speak to fill';
  return (
    <button
      type="button"
      className={`btn btn--small talk-fill__head-btn${open ? ' is-open' : ''}${active ? ' is-listening' : ''}`}
      aria-expanded={open}
      aria-controls="talk-to-fill-bar"
      onClick={onClick}
    >
      <MicSvg size={14} />
      <span>{label}</span>
    </button>
  );
}

export default function TalkToFillBar({
  open,
  autoStartVoice = false,
  autoRunText = '',
  autoRunVoice = false,
  onAutoStartConsumed,
  form,
  departures = [],
  recentlyFilled = [],
  canUndo = false,
  disabled = false,
  onLiveFill,
  onUndo,
  onPickCandidate,
  onOpenFlexibleDates,
  onVoiceStateChange,
  onClose,
  speechCtor,
}) {
  const [input, setInput] = useState('');
  const [lastHeard, setLastHeard] = useState('');
  const [lang, setLang] = useState('en-IN');
  const [handsFree, setHandsFree] = useState(true);
  const [parsing, setParsing] = useState(false);
  const [lastResult, setLastResult] = useState(null);
  const [error, setError] = useState('');
  const [speakState, setSpeakState] = useState('idle');
  const [speakLevel, setSpeakLevel] = useState(0);
  const [spokenSubtitle, setSpokenSubtitle] = useState(null);
  const [voiceSnap, setVoiceSnap] = useState({
    status: 'idle', provider: 'browser', finalText: '', interimText: '', audioLevel: 0, errorCode: null, errorMessage: null,
  });
  const voiceSettings = useConciergeVoiceSettings();

  const controllerRef = useRef(null);
  const speakerRef = useRef(null);
  const parseAbortRef = useRef(null);
  const autoListenTimerRef = useRef(null);
  const shouldAutoListenRef = useRef(false);
  const formRef = useRef(form);
  const langRef = useRef(lang);
  const handsFreeRef = useRef(handsFree);
  const voiceSettingsRef = useRef(voiceSettings);
  const flexibleDatesRef = useRef(false);
  const lastUiActionRef = useRef(null);
  // The question on screen and any children whose ages are still owed: sent with each reply, so "5" is understood.
  const askedFieldRef = useRef(null);
  const pendingChildrenRef = useRef(null);
  const runLiveFillRef = useRef(null);
  const toggleMicRef = useRef(null);
  const mountedRef = useRef(true);
  const inputRef = useRef(null);
  const prevVoiceStatusRef = useRef('idle');
  const voiceStateCbRef = useRef(onVoiceStateChange);

  useEffect(() => {
    formRef.current = form;
    if (form.start_date) flexibleDatesRef.current = false;
  }, [form]);
  useEffect(() => { langRef.current = lang; }, [lang]);
  useEffect(() => { handsFreeRef.current = handsFree; }, [handsFree]);
  useEffect(() => { voiceSettingsRef.current = voiceSettings; }, [voiceSettings]);
  useEffect(() => { voiceStateCbRef.current = onVoiceStateChange; }, [onVoiceStateChange]);

  function stopSpeaking() {
    if (autoListenTimerRef.current) clearTimeout(autoListenTimerRef.current);
    autoListenTimerRef.current = null;
    shouldAutoListenRef.current = false;
    speakerRef.current?.stop();
  }

  function speakConcierge(message, { autoListenAfter = false, force = false } = {}) {
    const vs = voiceSettingsRef.current;
    if (!message || (!vs.enabled && !force)) return;
    if (autoListenTimerRef.current) clearTimeout(autoListenTimerRef.current);
    shouldAutoListenRef.current = Boolean(autoListenAfter && handsFreeRef.current);
    setSpokenSubtitle('');
    void speakerRef.current?.speak(message, { voice: vs.preset, force });
  }

  async function runLiveFill(rawText, { fromVoice = false } = {}) {
    const clean = String(rawText || '').trim();
    if (!clean || disabled || clean.length > 2000) return;
    stopSpeaking();
    parseAbortRef.current?.abort();
    const abort = new AbortController();
    parseAbortRef.current = abort;
    setParsing(true);
    setError('');
    if (fromVoice) setLastHeard(clean);
    try {
      const contextPayload = {
        ...formRef.current,
        ...(flexibleDatesRef.current ? { flexible_dates: true } : {}),
        ...(lastUiActionRef.current ? { last_ui_action: lastUiActionRef.current } : {}),
        ...(askedFieldRef.current ? { asked_field: askedFieldRef.current } : {}),
        ...(pendingChildrenRef.current ? { pending_children: pendingChildrenRef.current } : {}),
      };
      const parsed = await parseQuickRequest(clean, {
        signal: abort.signal,
        currentForm: contextPayload,
        mode: 'live_fill',
      });
      if (!mountedRef.current || abort.signal.aborted) return;
      const asked = parsed.asked_field;
      const outcome = onLiveFill?.(parsed);
      // Hotel-only requests already have their own button.
      const link = (parsed.issues ?? []).some((i) => i.code === 'HOTEL_ONLY_REQUESTED') ? null
        : offerElsewhere(clean, 'holiday', { filled: outcome?.applied?.length });
      setLastResult({
        ...parsed,
        link,
        // what the asked field held when Clara asked; once it differs, the traveler has answered in the form
        asked_value: asked && !(parsed.cleared_fields ?? []).includes(asked) ? (formRef.current[asked] ?? '') : '',
      });
      const mergedStart = parsed.merged_fields?.start_date;
      if (parsed.action === 'RESET_FORM' || mergedStart) {
        flexibleDatesRef.current = false;
      } else if (parsed.flexible_dates) {
        flexibleDatesRef.current = true;
      }
      lastUiActionRef.current = parsed.ui_action || null;

      const appliedAnything = Boolean(outcome?.reset || outcome?.applied?.length || outcome?.cleared?.length);
      if (appliedAnything) {
        const allDone = (parsed.remaining_missing ?? []).length === 0 && parsed.status !== 'NEEDS_CORRECTION';
        playEarcon(allDone ? 'complete' : 'filled');
        setInput('');
        if (!fromVoice) setLastHeard('');
      } else if (parsed.flexible_dates || parsed.ui_action === 'OPEN_PRICE_LANDSCAPE') {
        playEarcon('filled');
        setInput('');
        if (!fromVoice) setLastHeard('');
      } else if (parsed.status === 'UNSUPPORTED_INTENT') {
        playEarcon('error');
      }

      const openingHeatmap = parsed.ui_action === 'OPEN_PRICE_LANDSCAPE' && typeof onOpenFlexibleDates === 'function';
      if (openingHeatmap) {
        onOpenFlexibleDates();
      }

      const spoken = [parsed.concierge_reply || parsed.next_prompt, link?.why].filter(Boolean).join(' ');
      const hasClarification = (parsed.issues ?? []).some((i) => i.severity !== 'warning' && i.code !== 'MISSING_FIELD');
      const stillNeedsInput = ((parsed.remaining_missing ?? []).length > 0 || hasClarification) && !openingHeatmap;
      // Only auto-speak out loud when the traveler spoke via microphone; typed text stays silent.
      if (fromVoice && spoken && voiceSettingsRef.current.enabled) {
        speakConcierge(spoken, { autoListenAfter: stillNeedsInput });
      }
    } catch (err) {
      if (mountedRef.current && err?.name !== 'AbortError') {
        setError(err?.message || 'Could not understand that phrase. Please try again.');
        playEarcon('error');
      }
    } finally {
      if (mountedRef.current && !abort.signal.aborted) {
        setParsing(false);
      }
    }
  }

  runLiveFillRef.current = runLiveFill;

  useEffect(() => {
    mountedRef.current = true;
    const speaker = createConciergeVoice({
      onStateChange: (st) => {
        if (!mountedRef.current) return;
        setSpeakState(st);
        if (st === 'idle' || st === 'blocked') setSpokenSubtitle(null);
        if (st === 'speaking') voiceStateCbRef.current?.('speaking');
        else if (st === 'idle' && prevVoiceStatusRef.current !== 'listening') {
          voiceStateCbRef.current?.('idle');
        }
      },
      onSubtitleUpdate: (txt) => {
        if (mountedRef.current) setSpokenSubtitle(txt);
      },
      onLevelChange: (lvl) => {
        if (mountedRef.current) setSpeakLevel(lvl);
      },
      onFinished: ({ interrupted }) => {
        if (!mountedRef.current || interrupted) return;
        if (shouldAutoListenRef.current && handsFreeRef.current && !controllerRef.current?.isActive()) {
          shouldAutoListenRef.current = false;
          autoListenTimerRef.current = setTimeout(() => {
            if (!mountedRef.current || controllerRef.current?.isActive()) return;
            void controllerRef.current?.start({ lang: langRef.current, context: 'wanderline' });
          }, 420);
        }
      },
    });
    speakerRef.current = speaker;

    const ctrl = createSpeechController({
      context: 'wanderline',
      SpeechCtor: speechCtor,
      onUpdate: (snap) => {
        if (!mountedRef.current) return;
        const prev = prevVoiceStatusRef.current;
        prevVoiceStatusRef.current = snap.status;
        setVoiceSnap(snap);
        voiceStateCbRef.current?.(snap.status);
        if (snap.status === 'listening' && prev !== 'listening') {
          playEarcon('start');
        }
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
        void runLiveFillRef.current?.(transcript, { fromVoice: true });
      },
    });
    controllerRef.current = ctrl;
    const onPlannerPtt = () => {
      if (mountedRef.current) toggleMicRef.current?.();
    };
    window.addEventListener('clara:ptt-planner', onPlannerPtt);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('clara:ptt-planner', onPlannerPtt);
      if (autoListenTimerRef.current) clearTimeout(autoListenTimerRef.current);
      speaker.stop();
      ctrl.cancel();
      parseAbortRef.current?.abort();
    };
  }, [speechCtor]);

  // A holiday request handed over from another page fills the form once. It never submits the search.
  const autoRan = useRef(false);
  useEffect(() => {
    if (!open || !autoRunText || autoRan.current || disabled) return undefined;
    const timer = setTimeout(() => {
      autoRan.current = true;
      setInput(autoRunText);
      setLastHeard(autoRunText);
      void runLiveFillRef.current?.(autoRunText, { fromVoice: autoRunVoice });
    }, 0);
    return () => clearTimeout(timer);
  }, [open, autoRunText, autoRunVoice, disabled]);

  useEffect(() => {
    if (!open) {
      stopSpeaking();
      controllerRef.current?.cancel();
      return;
    }
    if (autoStartVoice) {
      onAutoStartConsumed?.();
      if (isSpeechSupported() || speechCtor) {
        setError('');
        void controllerRef.current?.start({ lang, context: 'wanderline' });
      } else {
        inputRef.current?.focus();
      }
    }
  }, [open, autoStartVoice]);

  if (!open) return null;

  const isListening = voiceSnap.status === 'listening' || voiceSnap.status === 'connecting';
  const isTranscribing = voiceSnap.status === 'transcribing';
  const isPreparingVoice = speakState === 'loading';
  const isSpeaking = speakState === 'speaking';
  const isAudioBlocked = speakState === 'blocked';
  const isComposing = isTranscribing || parsing || isPreparingVoice;
  const voiceActive = isListening || isTranscribing;
  const micAvailable = Boolean(speechCtor || isSpeechSupported());

  function toggleMic() {
    if (disabled) return;
    unlockConciergeAudio();
    stopSpeaking();
    if (isTranscribing) {
      controllerRef.current?.cancel();
      return;
    }
    if (isListening) {
      controllerRef.current?.stop();
      return;
    }
    setError('');
    void controllerRef.current?.start({ lang, context: 'wanderline' });
  }
  toggleMicRef.current = toggleMic;

  function handleKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      unlockConciergeAudio();
      void runLiveFill(input);
    }
  }

  function cycleVoicePreset() {
    unlockConciergeAudio();
    const idx = BRITISH_VOICE_PRESETS.findIndex((p) => p.id === voiceSettings.preset);
    const next = BRITISH_VOICE_PRESETS[(idx + 1) % BRITISH_VOICE_PRESETS.length];
    voiceSettings.setPreset(next.id);
    if (!voiceSettings.enabled) voiceSettings.setEnabled(true);
    void speakerRef.current?.speak('Hello, Clara here.', { voice: next.id, force: true });
  }

  function handleQuickPick(pick) {
    unlockConciergeAudio();
    stopSpeaking();
    if (pick.action === 'OPEN_PRICE_LANDSCAPE') {
      onOpenFlexibleDates?.();
      return;
    }
    if (pick.action === 'OPEN_HOTEL_ONLY') {
      const targetUrl = buildPrismHandoffUrl({
        ...form,
        ...(lastResult?.merged_fields ?? {}),
        ...(lastResult?.metadata?.hotel_only_handoff ?? {}),
      });
      window.location.assign(targetUrl);
      return;
    }
    if (pick.field && pick.value != null) {
      onPickCandidate?.(pick.field, String(pick.value));
      playEarcon('filled');
      const nextForm = { ...form, [pick.field]: String(pick.value) };
      formRef.current = nextForm;
      if (pick.field === 'start_date') flexibleDatesRef.current = false;
      const canShowDates = Boolean(nextForm.departure && nextForm.country && nextForm.nights && nextForm.adults);
      const autoOpenFlex = Boolean(flexibleDatesRef.current && canShowDates && !nextForm.start_date && typeof onOpenFlexibleDates === 'function');
      const next = nextQuestion(nextForm, { pendingChildren: pendingChildrenRef.current });
      const missingNow = QUICK_FIELDS
        .filter(([k]) => nextForm[k] === '' && (k !== 'child_ages' || pendingChildrenRef.current))
        .map(([k]) => k);
      let reply = '';
      if (autoOpenFlex) {
        reply = `Lovely, ${pick.label} noted. Opening the flexible date prices for ${nextForm.country} right now so you can pick the best fare.`;
        onOpenFlexibleDates();
      } else if (!next) {
        reply = "Everything is beautifully in place. Whenever you're ready, tap Find Holidays and I'll arrange the best options.";
      } else if (next.field === 'start_date' && canShowDates) {
        reply = `Lovely, ${pick.label} noted. Do you have a first day in mind, or would you like me to show you the flexible date prices so you can pick the best fare?`;
      } else {
        reply = `Lovely, ${pick.label} noted. ${next.text}`;
      }
      const nextAction = autoOpenFlex
        ? 'OPEN_PRICE_LANDSCAPE'
        : (missingNow.includes('start_date') && canShowDates ? 'OFFER_PRICE_LANDSCAPE' : null);
      lastUiActionRef.current = nextAction;
      setLastResult((prev) => ({
        ...(prev || {}),
        concierge_reply: reply,
        next_prompt: reply,
        remaining_missing: missingNow,
        issues: [],
        quick_picks: [],
        ui_action: nextAction,
        asked_field: autoOpenFlex ? null : (next?.field ?? null),
        asked_value: '',
      }));
      // Quick-pick clicks stay silent (user can press ▸ to hear Clara anytime).
    }
  }

  const filledCount = QUICK_FIELDS.filter(([key]) => key !== 'child_ages' && form[key] !== '').length;
  const requiredTotal = QUICK_FIELDS.length - 1;
  const fillPercent = Math.round((filledCount / requiredTotal) * 100);
  const hasAnyFilled = filledCount > 0 || form.child_ages !== '';
  const landscapeReady = Boolean(form.departure && form.country && form.nights && form.adults);
  const candidateIssues = (lastResult?.issues ?? []).filter(
    (issue) => issue.candidates?.length && issue.field && issue.field !== 'request',
  );
  const errorIssues = (lastResult?.issues ?? []).filter(
    (issue) => issue.severity === 'error' && !issue.candidates?.length
      // mid-conversation Clara's own line says what is still missing; the generic notice asks for everything again
      && !(issue.code === 'UNSUPPORTED_INTENT' && hasAnyFilled),
  );
  const samples = hasAnyFilled && filledCount >= 3 ? FOLLOWUP_SAMPLES : EMPTY_SAMPLES;
  const liveMissingLabels = QUICK_FIELDS
    .filter(([key]) => key !== 'child_ages' && form[key] === '')
    .map(([, label]) => label);
  const hasBlockingClarification = (lastResult?.issues ?? []).some(
    (issue) => issue.severity === 'clarification' && issue.code !== 'MISSING_FIELD',
  );

  // What Clara says now, and the field a short reply would answer. The live form wins over her last message.
  const pendingChildren = form.child_ages === '' ? (lastResult?.pending_children ?? null) : null;
  const liveNext = nextQuestion(form, { pendingChildren });
  const startedOver = Boolean(lastResult && !hasAnyFilled
    && Object.values(lastResult.merged_fields ?? {}).some((v) => v != null && v !== '' && !(Array.isArray(v) && !v.length)));
  const answeredInForm = Boolean(lastResult?.asked_field && form[lastResult.asked_field] !== lastResult.asked_value);
  let askedField = lastResult?.asked_field ?? null;
  let conciergeLine;
  if (!lastResult || startedOver) {
    askedField = hasAnyFilled ? (liveNext?.field ?? null) : null;
    conciergeLine = !hasAnyFilled
      ? GREETING
      : liveNext
        ? `Hello, I have what you've filled in so far. ${liveNext.text}`
        : "Hello, everything is filled in. Tap Find Holidays when you're ready, or tell me what to change.";
  } else if (answeredInForm) {
    askedField = liveNext?.field ?? null;
    conciergeLine = liveNext ? `Lovely, I've noted that. ${liveNext.text}` : 'All trip details filled. Review and choose Find Holidays.';
  } else if (hasBlockingClarification) {
    conciergeLine = lastResult.concierge_reply || lastResult.next_prompt || '';
  } else if (liveMissingLabels.length === 0) {
    conciergeLine = lastResult.concierge_reply && (lastResult.remaining_missing ?? []).filter((f) => f !== 'child_ages').length === 0
      ? lastResult.concierge_reply
      : 'All trip details filled. Review and choose Find Holidays.';
  } else {
    conciergeLine = lastResult.concierge_reply || lastResult.next_prompt || `Still need: ${liveMissingLabels.slice(0, 3).join(', ')}.`;
  }
  askedFieldRef.current = askedField;
  pendingChildrenRef.current = startedOver ? null : pendingChildren;

  const showFlexibleDateCta = Boolean(
    onOpenFlexibleDates
    && form.start_date === ''
    && landscapeReady,
  );
  const showHotelOnlyCta = Boolean(
    lastResult?.ui_action === 'SUGGEST_HOTEL_ONLY'
    || (lastResult?.issues ?? []).some((i) => i.code === 'HOTEL_ONLY_REQUESTED'),
  );
  const hotelOnlyUrl = showHotelOnlyCta
    ? buildPrismHandoffUrl({
        ...form,
        ...(lastResult?.merged_fields ?? {}),
        ...(lastResult?.metadata?.hotel_only_handoff ?? {}),
      })
    : null;

  const quickPicks = (lastResult?.quick_picks ?? []).filter((p) => {
    if (p.action === 'OPEN_PRICE_LANDSCAPE') return false;
    if (p.action === 'OPEN_HOTEL_ONLY' && showHotelOnlyCta) return false;
    if (p.field && form[p.field] !== '') return false;
    return true;
  });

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
      : parsing
        ? 'Arranging'
        : isPreparingVoice
          ? 'Composing'
          : isSpeaking
            ? 'Speaking'
            : isAudioBlocked
              ? 'Tap ▸ to hear'
              : filledCount === requiredTotal
                ? 'Ready'
                : 'Standby';

  // Never hide Clara's reply text behind voice synthesis latency.
  const waitingForVoice = false;
  const showComposingStage = isTranscribing || parsing;
  const composingLabel = isTranscribing
    ? 'Listening to your note'
    : parsing
      ? 'Arranging your itinerary dossier'
      : 'Clara is composing her reply';

  const visibleReply = (voiceSettings.enabled && isSpeaking && typeof spokenSubtitle === 'string' && spokenSubtitle.length > 0)
    ? spokenSubtitle
    : conciergeLine;

  const showDialogueRow = Boolean(
    !isListening
    && errorIssues.length === 0
    && conciergeLine
    && !candidateIssues.some((ci) => ci.message === conciergeLine),
  );

  return (
    <section
      className={`talk-fill concierge concierge--editorial is-state-${medallionState}`}
      id="talk-to-fill-bar"
      aria-label="Travel concierge: talk or type to fill trip details"
    >
      {/* Classical Swiss-Editorial Hairline Header */}
      <header className="concierge__head">
        <div className="concierge__identity">
          <span
            className={`concierge__status-dot${isListening || isSpeaking || isComposing ? ' is-live' : ''}`}
            aria-hidden="true"
          />
          <span className="concierge__name">Clara</span>
          <span className="concierge__sep" aria-hidden="true">/</span>
          <span className="concierge__role">Private Concierge</span>
          <span className={`concierge__badge${isListening || isSpeaking || isComposing ? ' is-live' : ''}`}>
            {statusTag}
          </span>
        </div>

        <div className="concierge__tools" role="toolbar" aria-label="Concierge controls">
          <span className="concierge__kbd-hint" title="Push-to-talk shortcut">⌥ Space</span>
          <span className="concierge__hairline-div" aria-hidden="true" />
          <button
            type="button"
            className={`concierge__tool${voiceSettings.enabled ? ' is-on' : ' is-muted'}`}
            title={voiceSettings.enabled ? 'Mute Clara voice replies' : 'Unmute Clara British voice'}
            aria-label={voiceSettings.enabled ? 'Mute British concierge voice' : 'Enable British concierge voice'}
            aria-pressed={voiceSettings.enabled}
            onClick={() => {
              unlockConciergeAudio();
              const next = !voiceSettings.enabled;
              voiceSettings.setEnabled(next);
              if (!next) stopSpeaking();
            }}
          >
            <SpeakerSvg muted={!voiceSettings.enabled} size={12} />
            <span>{voiceSettings.enabled ? voiceSettings.presetLabel : 'Voice off'}</span>
          </button>

          {voiceSettings.enabled && (
            <button
              type="button"
              className="concierge__tool concierge__tool--icon"
              title="Switch British voice timbre (Velvet UK, Isabella UK, Lily UK)"
              aria-label={`Switch British voice style, currently ${voiceSettings.presetLabel}`}
              onClick={cycleVoicePreset}
            >
              ↻
            </button>
          )}

          <span className="concierge__hairline-div" aria-hidden="true" />

          <button
            type="button"
            className={`concierge__tool${handsFree ? ' is-on' : ' is-muted'}`}
            title="Hands-free conversation: automatically listen after Clara asks a question"
            aria-label={handsFree ? 'Disable hands-free reply' : 'Enable hands-free reply'}
            aria-pressed={handsFree}
            onClick={() => setHandsFree((v) => !v)}
          >
            <span className={`concierge__mini-dot${handsFree ? ' is-on' : ''}`} aria-hidden="true" />
            <span>Hands-free</span>
          </button>

          <span className="concierge__hairline-div" aria-hidden="true" />

          <button
            type="button"
            className="concierge__tool"
            title="Switch speech language between Indian English and Hindi/Hinglish"
            aria-label={`Speech language: ${lang === 'en-IN' ? 'Indian English' : 'Hindi and Hinglish'}`}
            onClick={() => {
              const next = lang === 'en-IN' ? 'hi-IN' : 'en-IN';
              setLang(next);
              if (isListening) {
                controllerRef.current?.cancel();
                void controllerRef.current?.start({ lang: next, context: 'wanderline' });
              }
            }}
          >
            {lang === 'en-IN' ? 'EN-IN' : 'हिं+EN'}
          </button>

          {onClose && (
            <>
              <span className="concierge__hairline-div" aria-hidden="true" />
              <button
                type="button"
                className="talk-fill__close"
                aria-label="Close voice fill bar"
                onClick={() => { stopSpeaking(); onClose(); }}
              >
                ×
              </button>
            </>
          )}
        </div>
      </header>

      {/* Editorial Two-Column Voice Stage: Orbital Medallion + Living Dialogue & Input */}
      <div className="concierge__stage">
        <div className="concierge__medallion-col">
          <ClaraMedallion
            state={medallionState}
            level={medallionLevel}
            disabled={disabled || !micAvailable}
            ariaLabel={isListening ? 'Stop listening' : isTranscribing ? 'Cancel transcription' : 'Start voice input'}
            ariaPressed={isListening}
            onClick={toggleMic}
          />

        </div>

        <div className="concierge__body-col">
          {/* Active Acoustic Listening Canvas */}
          {isListening && (
            <div className="concierge__acoustic" role="status" aria-live="polite">
              <div className="concierge__spectrum" aria-hidden="true">
                {SPECTRUM_WEIGHTS.map((w, idx) => (
                  <span
                    key={idx}
                    className="concierge__spectrum-bar"
                    style={{
                      height: `${Math.round(3 + w * Math.max(0.18, voiceSnap.audioLevel) * 18)}px`,
                    }}
                  />
                ))}
              </div>
              <p className="concierge__live-transcript">
                {voiceSnap.finalText && <span>{voiceSnap.finalText} </span>}
                {voiceSnap.interimText && <em className="talk-fill__interim">{voiceSnap.interimText}</em>}
                {!voiceSnap.finalText && !voiceSnap.interimText && (
                  <span className="concierge__listen-prompt">
                    Listening: describe your trip naturally, or mention flexible dates…
                  </span>
                )}
              </p>
            </div>
          )}

          {/* Shimmer-Horizon Composing / Transcribing State */}
          {!isListening && showComposingStage && (
            <div className="concierge__composing" role="status" aria-live="polite">
              <span className="concierge__composing-label">
                {composingLabel}
                <span className="concierge__dots" aria-hidden="true"><i /><i /><i /></span>
              </span>
              <span className="concierge__shimmer-rule" aria-hidden="true" />
            </div>
          )}

          {!isListening && !showComposingStage && lastResult?.link && (
            <p className="talk-fill__elsewhere">{lastResult.link.why} <a href={lastResult.link.href}>{lastResult.link.label}</a></p>
          )}

          {/* Editorial Serif Dialogue & Staggered Contextual Quick Picks */}
          {showDialogueRow && !showComposingStage && (
            <div className="concierge__dialogue">
              <p className={`concierge__reply talk-fill__nudge${isSpeaking ? ' is-speaking' : ''}`} role="status" aria-live="polite">
                <span className="concierge__quote-text">{visibleReply}</span>
                {isSpeaking && <span className="concierge__cursor-bead" aria-hidden="true" />}
                {voiceSettings.enabled && (
                  <button
                    type="button"
                    className={`concierge__replay${isAudioBlocked ? ' is-blocked' : ''}`}
                    title={isSpeaking || isPreparingVoice ? 'Stop Clara speaking' : 'Hear Clara speak this out loud'}
                    aria-label={isSpeaking || isPreparingVoice ? 'Stop speaking' : isAudioBlocked ? 'Tap to hear Clara' : 'Replay concierge reply'}
                    onClick={() => {
                      unlockConciergeAudio();
                      if (isSpeaking || isPreparingVoice) stopSpeaking();
                      else speakConcierge(conciergeLine, { force: true });
                    }}
                  >
                    {isSpeaking ? '■' : isPreparingVoice ? '…' : isAudioBlocked ? '▸ Tap to hear' : '▸'}
                  </button>
                )}
              </p>

              {(showFlexibleDateCta || showHotelOnlyCta || quickPicks.length > 0) && (
                <div className="concierge__picks" role="group" aria-label="Quick replies">
                  {showHotelOnlyCta && hotelOnlyUrl && (
                    <a className="concierge__flex-btn" href={hotelOnlyUrl}>
                      <span>Plan hotel-only stay (no flights)</span>
                      <span className="concierge__arrow" aria-hidden="true">→</span>
                    </a>
                  )}
                  {showFlexibleDateCta && (
                    <button
                      type="button"
                      className="concierge__flex-btn"
                      onClick={() => {
                        unlockConciergeAudio();
                        stopSpeaking();
                        onOpenFlexibleDates?.();
                      }}
                    >
                      <span>Show flexible date prices</span>
                      <span className="concierge__arrow" aria-hidden="true">→</span>
                    </button>
                  )}
                  {quickPicks.map((pick, idx) => (
                    <button
                      key={`${pick.field ?? pick.action}-${pick.label}`}
                      type="button"
                      className="concierge__pick"
                      style={{ '--stagger-idx': idx }}
                      onClick={() => handleQuickPick(pick)}
                    >
                      {pick.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Inline Ambiguity Candidate Picker (never guess silently) */}
          {candidateIssues.length > 0 && (
            <div className="talk-fill__choices" role="group" aria-label="Choose a value">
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
                          unlockConciergeAudio();
                          const mapped = issue.field === 'departure'
                            ? (departures.find((d) => d.city.toLowerCase() === String(cand).toLowerCase())?.airport ?? String(cand))
                            : String(cand);
                          onPickCandidate?.(issue.field, mapped);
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

          {/* Seamless Hairline Input Rail */}
          {!isListening && (
            <div className={`concierge__input-rail${isTranscribing ? ' is-busy' : ''}`}>
              <input
                ref={inputRef}
                type="text"
                className="talk-fill__input concierge__input"
                aria-label="Speak or type trip details to fill form"
                value={input}
                maxLength={2000}
                disabled={disabled || isTranscribing}
                placeholder={
                  isTranscribing
                    ? 'Transcribing speech…'
                    : hasAnyFilled
                      ? `Reply to Clara, for example ${exampleAnswer(askedField) ?? '"make it 5 nights" or "budget 4 lakh"'}`
                      : 'Write naturally: "Japan for 6 nights with my family, under 3.5 lakh, flexible dates"'
                }
                onChange={(e) => { stopSpeaking(); setInput(e.target.value); setError(''); setLastHeard(''); }}
                onKeyDown={handleKeyDown}
              />
              <button
                type="button"
                className="concierge__submit"
                disabled={disabled || parsing || isTranscribing || !input.trim()}
                onClick={() => { unlockConciergeAudio(); void runLiveFill(input); }}
              >
                {parsing ? 'Arranging…' : 'Fill'}
                {!parsing && <span className="concierge__arrow" aria-hidden="true">→</span>}
              </button>
            </div>
          )}

          {/* Voice Transcript Transparency Row */}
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

          {/* Subtle Error / Mic-Notice Line (keeps greeting visible above) */}
          {error && <p className="talk-fill__error concierge__notice" role="alert">{error}</p>}
          {!error && errorIssues.length > 0 && (
            <p className="talk-fill__error concierge__notice" role="alert">{errorIssues[0].message}</p>
          )}
        </div>
      </div>

      {/* Architectural Single-Row Dossier + Prompts Footer with Hairline Completion Meter */}
      <footer className="concierge__footer concierge__footer--inline">
        <div className="concierge__meter" aria-hidden="true">
          <span className="concierge__meter-fill" style={{ width: `${fillPercent}%` }} />
        </div>

        <div className="talk-fill__slots concierge__dossier" aria-label="Form fill progress">
          <span className="talk-fill__progress">{filledCount}/{requiredTotal} filled</span>
          {QUICK_FIELDS.map(([field, label]) => {
            const val = shortDisplay(field, form[field], departures);
            const fresh = recentlyFilled.includes(field);
            if (field === 'child_ages' && !val) return null;
            return (
              <span
                key={field}
                className={`talk-fill__slot${val ? ' is-filled' : ''}${fresh ? ' is-fresh' : ''}`}
              >
                <span className="concierge__slot-mark" aria-hidden="true">{val ? '✓' : '○'}</span>
                <span>{val || label}</span>
              </span>
            );
          })}
          {canUndo && (
            <button type="button" className="link-button talk-fill__undo" onClick={onUndo}>
              Undo
            </button>
          )}
        </div>

        {/* Quiet Editorial Example Prompts */}
        <div className="talk-fill__samples concierge__samples" aria-label="Example phrases">
          <span className="talk-fill__samples-label">Try</span>
          {samples.map((s) => (
            <button
              key={s.label}
              type="button"
              className="talk-fill__sample"
              disabled={disabled || parsing || voiceActive}
              onClick={() => {
                unlockConciergeAudio();
                setInput(s.text);
                void runLiveFill(s.text);
              }}
            >
              {s.label}
            </button>
          ))}
        </div>
      </footer>
    </section>
  );
}
