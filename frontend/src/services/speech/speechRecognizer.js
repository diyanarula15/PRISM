/**
 * Dual-engine speech recognizer for Wanderline & PRISM Talk-to-Fill.
 *
 * Adapted from ASHA_Sathi's resilient speech pipeline:
 * 1. Local faster-whisper backend (`POST /api/speech/transcribe`) when available:
 *    bounded RAM-only MediaRecorder + Web Audio RMS level meter + adaptive silence auto-stop.
 * 2. Browser Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`):
 *    instant live interim streaming with `en-IN` / `hi-IN` / `en-US` support and silence auto-finalize.
 *
 * Probes `/api/speech/status` lazily ONLY on user mic activation (never on component mount).
 */

const MAX_BYTES = 8 * 1024 * 1024;
const MAX_RECORD_MS = 45_000;
const BROWSER_SILENCE_MS = 1_400;
const LOCAL_SILENCE_MS = 1_500;
const MIN_SPEECH_FRAMES = 4;
const STATUS_TTL_MS = 60_000;
const FAILED_STATUS_TTL_MS = 3_000;

let cachedStatus = { checkedAt: 0, available: false, provider: 'browser', model: 'web-speech-api', tts: null };

function getBrowserSpeechCtor() {
  if (typeof window === 'undefined') return null;
  const ctor = window.SpeechRecognition || window.webkitSpeechRecognition;
  return typeof ctor === 'function' ? ctor : null;
}

export function isLocalRecorderSupported() {
  return (
    typeof window !== 'undefined'
    && typeof MediaRecorder === 'function'
    && typeof navigator !== 'undefined'
    && Boolean(navigator.mediaDevices?.getUserMedia)
  );
}

export function isSpeechSupported() {
  return Boolean(getBrowserSpeechCtor() || isLocalRecorderSupported());
}

export function resetSpeechStatusCache() {
  cachedStatus = { checkedAt: 0, available: false, provider: 'browser', model: 'web-speech-api', tts: null };
}

/** Lazily checks whether the backend local faster-whisper engine is ready. */
export async function probeLocalSpeech({ force = false } = {}) {
  const ttl = (cachedStatus.available && cachedStatus.tts?.available) ? STATUS_TTL_MS : FAILED_STATUS_TTL_MS;
  if (!force && Date.now() - cachedStatus.checkedAt < ttl) {
    return cachedStatus;
  }
  if (typeof fetch !== 'function') {
    cachedStatus = { checkedAt: Date.now(), available: false, provider: 'browser', model: 'web-speech-api' };
    return cachedStatus;
  }
  try {
    const controller = new AbortController();
    // A cold local speech model can take several seconds to initialize.
    const timer = setTimeout(() => controller.abort(), 6000);
    const resp = await fetch('/api/speech/status', { signal: controller.signal });
    clearTimeout(timer);
    if (resp.ok) {
      const body = await resp.json();
      cachedStatus = {
        checkedAt: Date.now(),
        available: Boolean(body?.available),
        provider: body?.available ? String(body.provider || 'faster-whisper') : 'browser',
        model: String(body?.model || 'web-speech-api'),
        tts: body?.tts ?? null,
      };
      return cachedStatus;
    }
  } catch {
    // Graceful fallback to Browser Web Speech API.
  }
  cachedStatus = { checkedAt: Date.now(), available: false, provider: 'browser', model: 'web-speech-api' };
  return cachedStatus;
}

const ERROR_MESSAGES = {
  'not-allowed': 'Microphone access was blocked. Allow microphone permission or type below.',
  'audio-capture': 'No microphone was detected. Connect a mic or type your trip below.',
  'no-speech': "Didn't catch any speech. Tap the mic and speak clearly.",
  'service-not-allowed': 'Speech recognition is blocked in this browser context. Type your trip below.',
  'network': 'Speech service was unreachable. Try again or type below.',
  'audio-too-large': 'Recording exceeded the 8 MB limit. Speak a shorter phrase.',
  'recognizer-busy': 'Still finishing the previous recording. Please try again in a second.',
  'unsupported': 'Voice input is unavailable here. Try a browser with speech recognition or type your request.',
  'insecure': 'Microphone access requires HTTPS or localhost. Open the local demo on this device or type your request.',
};

export function friendlySpeechError(code) {
  return ERROR_MESSAGES[code] || 'Could not capture speech. Try again or type below.';
}

function pickRecorderMime() {
  if (typeof MediaRecorder !== 'function' || typeof MediaRecorder.isTypeSupported !== 'function') return undefined;
  return ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm'].find((t) => MediaRecorder.isTypeSupported(t));
}

/**
 * Create a single-active-session voice recognizer controller.
 *
 * @param {{
 *   context?: 'wanderline' | 'prism' | 'sightseeing' | 'slot',
 *   lang?: string,
 *   onUpdate?: (snapshot: {
 *     status: 'idle' | 'connecting' | 'listening' | 'transcribing' | 'completed' | 'error' | 'cancelled',
 *     provider: 'browser' | 'local',
 *     finalText: string,
 *     interimText: string,
 *     audioLevel: number,
 *     errorCode: string | null,
 *     errorMessage: string | null,
 *   }) => void,
 *   onFinal?: (text: string, meta: { provider: string }) => void,
 *   SpeechCtor?: new () => any,
 *   preferLocal?: boolean,
 * }} options
 */
export function createSpeechController(options = {}) {
  let active = null;
  let seq = 0;

  function emit(session, patch) {
    if (active !== session) return;
    session.snapshot = { ...session.snapshot, ...patch };
    options.onUpdate?.(session.snapshot);
  }

  function cleanupSession(session) {
    if (!session) return;
    session.timers.forEach(clearTimeout);
    session.timers.length = 0;
    if (session.meter) clearInterval(session.meter);
    session.meter = null;
    try { session.source?.disconnect(); } catch { /* ignore */ }
    if (session.audioCtx) void session.audioCtx.close().catch(() => undefined);
    session.stream?.getTracks?.().forEach((t) => t.stop());
    if (session.recorder) {
      session.recorder.ondataavailable = null;
      session.recorder.onstop = null;
      session.recorder.onerror = null;
      if (session.recorder.state !== 'inactive') {
        try { session.recorder.stop(); } catch { /* ignore */ }
      }
    }
    if (session.recognition) {
      session.recognition.onresult = null;
      session.recognition.onerror = null;
      session.recognition.onend = null;
      session.recognition.onstart = null;
      try { session.recognition.abort(); } catch { /* ignore */ }
    }
    session.abort?.abort();
  }

  function finish(session, patch, finalTranscript = '') {
    if (active !== session) return;
    active = null;
    cleanupSession(session);
    const snap = { ...session.snapshot, audioLevel: 0, ...patch };
    options.onUpdate?.(snap);
    if (snap.status === 'completed' && finalTranscript) {
      options.onFinal?.(finalTranscript, { provider: snap.provider });
    }
  }

  async function startLocalMode(session, lang, context) {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      const code = err?.name === 'NotAllowedError' || err?.name === 'SecurityError' ? 'not-allowed' : 'audio-capture';
      finish(session, { status: 'error', errorCode: code, errorMessage: friendlySpeechError(code) });
      return;
    }
    if (active !== session) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    session.stream = stream;
    const mimeType = pickRecorderMime();
    let rec;
    try {
      rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    } catch {
      finish(session, { status: 'error', errorCode: 'audio-capture', errorMessage: friendlySpeechError('audio-capture') });
      return;
    }
    session.recorder = rec;
    const chunks = [];
    let bytes = 0;
    let lastSoundAt = null;
    let soundFrames = 0;
    const startedAt = Date.now();

    // Live RMS level meter + adaptive silence auto-stop
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (typeof AudioCtor === 'function') {
      try {
        const audioCtx = new AudioCtor();
        session.audioCtx = audioCtx;
        if (audioCtx.state === 'suspended') {
          void audioCtx.resume().catch(() => undefined);
        }
        const src = audioCtx.createMediaStreamSource(stream);
        session.source = src;
        const analyser = audioCtx.createAnalyser();
        analyser.fftSize = 512;
        src.connect(analyser);
        const samples = new Float32Array(analyser.fftSize);
        let noiseFloor = null;
        session.meter = setInterval(() => {
          if (active !== session || session.snapshot.status !== 'listening') return;
          analyser.getFloatTimeDomainData(samples);
          let sumSq = 0;
          for (let i = 0; i < samples.length; i += 1) sumSq += samples[i] * samples[i];
          const rms = Math.sqrt(sumSq / samples.length);
          if (noiseFloor === null) noiseFloor = Math.min(rms, 0.005);
          else if (rms < noiseFloor) noiseFloor = noiseFloor * 0.8 + rms * 0.2;
          const threshold = Math.min(0.025, Math.max(0.006, noiseFloor * 2.4));
          const level = Math.min(1, Math.max(0, (rms - noiseFloor * 0.5) / 0.045));
          if (rms > threshold) {
            lastSoundAt = Date.now();
            soundFrames += 1;
          }
          emit(session, { audioLevel: Number(level.toFixed(2)) });
          if (lastSoundAt && soundFrames >= MIN_SPEECH_FRAMES && Date.now() - lastSoundAt >= LOCAL_SILENCE_MS) {
            stop();
          } else if (!lastSoundAt && Date.now() - startedAt >= 8_000) {
            finish(session, { status: 'error', errorCode: 'no-speech', errorMessage: friendlySpeechError('no-speech') });
          }
        }, 100);
      } catch {
        // Continue cleanly without audio level meter.
      }
    }

    rec.ondataavailable = (ev) => {
      if (!ev.data || ev.data.size === 0 || active !== session) return;
      bytes += ev.data.size;
      if (bytes > MAX_BYTES) {
        finish(session, { status: 'error', errorCode: 'audio-too-large', errorMessage: friendlySpeechError('audio-too-large') });
        return;
      }
      chunks.push(ev.data);
    };

    rec.onstop = async () => {
      if (active !== session) return;
      if (!bytes) {
        finish(session, { status: 'error', errorCode: 'no-speech', errorMessage: friendlySpeechError('no-speech') });
        return;
      }
      if (session.meter) clearInterval(session.meter);
      session.stream?.getTracks().forEach((t) => t.stop());
      emit(session, { status: 'transcribing', audioLevel: 0 });
      const blob = new Blob(chunks, { type: rec.mimeType || chunks[0]?.type || 'audio/webm' });
      chunks.length = 0;
      const abort = new AbortController();
      session.abort = abort;
      try {
        const resp = await fetch('/api/speech/transcribe', {
          method: 'POST',
          headers: {
            'Content-Type': blob.type || 'audio/webm',
            'X-Speech-Context': context,
            'X-Speech-Language': lang,
          },
          body: blob,
          signal: abort.signal,
        });
        if (active !== session) return;
        if (!resp.ok) {
          if (resp.status === 503) resetSpeechStatusCache();
          const code = resp.status === 413
            ? 'audio-too-large'
            : resp.status === 429
              ? 'recognizer-busy'
              : resp.status === 400
                ? 'no-speech'
                : 'network';
          finish(session, { status: 'error', errorCode: code, errorMessage: friendlySpeechError(code) });
          return;
        }
        const data = await resp.json();
        const text = String(data?.text || '').trim();
        if (!text) {
          finish(session, { status: 'error', errorCode: 'no-speech', errorMessage: friendlySpeechError('no-speech') });
          return;
        }
        finish(session, { status: 'completed', finalText: text, interimText: '' }, text);
      } catch (err) {
        if (active === session && err?.name !== 'AbortError') {
          finish(session, { status: 'error', errorCode: 'network', errorMessage: friendlySpeechError('network') });
        }
      }
    };

    rec.onerror = () => {
      finish(session, { status: 'error', errorCode: 'audio-capture', errorMessage: friendlySpeechError('audio-capture') });
    };

    session.timers.push(setTimeout(() => stop(), MAX_RECORD_MS));
    rec.start(250);
    emit(session, { status: 'listening', provider: 'local' });
  }

  function startBrowserMode(session, Ctor, lang) {
    let rec;
    try {
      rec = new Ctor();
    } catch {
      finish(session, { status: 'error', errorCode: 'unsupported', errorMessage: friendlySpeechError('unsupported') });
      return;
    }
    session.recognition = rec;
    rec.lang = lang;
    rec.interimResults = true;
    rec.continuous = true;
    rec.maxAlternatives = 3;

    let finals = [];
    let latestInterim = '';
    let silenceTimer = null;

    const armSilenceStop = () => {
      if (silenceTimer) clearTimeout(silenceTimer);
      silenceTimer = setTimeout(() => {
        if (active !== session) return;
        const combined = [...finals, latestInterim].join(' ').trim();
        if (combined) {
          try { rec.stop(); } catch { /* ignore */ }
        }
      }, BROWSER_SILENCE_MS);
      session.timers.push(silenceTimer);
    };

    rec.onstart = () => {
      emit(session, { status: 'listening', provider: 'browser', audioLevel: 0.45 });
    };

    rec.onresult = (event) => {
      if (active !== session) return;
      const nextFinals = [];
      let interim = '';
      for (let i = 0; i < event.results.length; i += 1) {
        const res = event.results[i];
        const transcript = res?.[0]?.transcript?.trim() || '';
        if (!transcript) continue;
        if (res.isFinal) nextFinals.push(transcript);
        else interim = interim ? `${interim} ${transcript}` : transcript;
      }
      finals = nextFinals;
      latestInterim = interim;
      emit(session, {
        status: 'listening',
        finalText: finals.join(' '),
        interimText: latestInterim,
        audioLevel: interim ? 0.78 : 0.55,
      });
      if (finals.length || latestInterim) armSilenceStop();
    };

    rec.onerror = (event) => {
      if (active !== session) return;
      const code = String(event?.error || 'network');
      if (code === 'aborted') {
        finish(session, { status: 'cancelled', errorCode: null, errorMessage: null });
        return;
      }
      const combined = [...finals, latestInterim].join(' ').trim();
      if (code === 'no-speech' && combined) {
        finish(session, { status: 'completed', finalText: combined, interimText: '' }, combined);
        return;
      }
      finish(session, { status: 'error', errorCode: code, errorMessage: friendlySpeechError(code) });
    };

    rec.onend = () => {
      if (active !== session) return;
      const combined = [...finals, latestInterim].join(' ').trim();
      if (combined) {
        finish(session, { status: 'completed', finalText: combined, interimText: '' }, combined);
      } else {
        finish(session, { status: 'error', errorCode: 'no-speech', errorMessage: friendlySpeechError('no-speech') });
      }
    };

    session.timers.push(setTimeout(() => {
      if (active === session) {
        try { rec.stop(); } catch { /* ignore */ }
      }
    }, MAX_RECORD_MS));

    try {
      rec.start();
    } catch {
      finish(session, { status: 'error', errorCode: 'audio-capture', errorMessage: friendlySpeechError('audio-capture') });
    }
  }

  async function start({ lang = options.lang || 'en-IN', context = options.context || 'wanderline' } = {}) {
    if (active) return false;
    const id = ++seq;
    const session = {
      id,
      timers: [],
      meter: null,
      stream: null,
      audioCtx: null,
      source: null,
      recorder: null,
      recognition: null,
      abort: null,
      snapshot: {
        status: 'connecting',
        provider: 'browser',
        finalText: '',
        interimText: '',
        audioLevel: 0,
        errorCode: null,
        errorMessage: null,
      },
    };
    active = session;
    emit(session, { status: 'connecting' });

    if (typeof window !== 'undefined' && window.isSecureContext === false && !options.SpeechCtor) {
      finish(session, { status: 'error', errorCode: 'insecure', errorMessage: friendlySpeechError('insecure') });
      return false;
    }
    const BrowserCtor = options.SpeechCtor ?? getBrowserSpeechCtor();
    const canLocal = isLocalRecorderSupported();
    const shouldCheckLocal = canLocal && options.preferLocal !== false && !options.SpeechCtor;

    if (shouldCheckLocal) {
      const status = await probeLocalSpeech();
      if (active !== session) return false;
      if (status.available) {
        await startLocalMode(session, lang, context);
        return true;
      }
    }

    if (BrowserCtor) {
      startBrowserMode(session, BrowserCtor, lang);
      return true;
    }

    if (canLocal) {
      const status = await probeLocalSpeech({ force: true });
      if (active !== session) return false;
      if (status.available) {
        await startLocalMode(session, lang, context);
        return true;
      }
    }

    finish(session, { status: 'error', errorCode: 'unsupported', errorMessage: friendlySpeechError('unsupported') });
    return false;
  }

  function stop() {
    if (!active) return;
    if (active.recorder && active.recorder.state !== 'inactive') {
      try { active.recorder.stop(); } catch { /* ignore */ }
      return;
    }
    if (active.recognition) {
      try { active.recognition.stop(); } catch { /* ignore */ }
      return;
    }
    cancel();
  }

  function cancel() {
    if (!active) return;
    finish(active, { status: 'cancelled', finalText: '', interimText: '', errorCode: null, errorMessage: null });
  }

  return {
    start,
    stop,
    cancel,
    isActive: () => active !== null,
  };
}
