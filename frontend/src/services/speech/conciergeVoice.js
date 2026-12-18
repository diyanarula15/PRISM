/**
 * Refined British Female Travel Concierge Voice Engine (Clara).
 *
 * 100% offline-first playback engineered for macOS/Chrome/Safari reliability
 * even immediately after `getUserMedia()` microphone recording:
 *
 * Tier 1 (Primary): Persistent gesture-unlocked DOM `<audio>` (`HTMLAudioElement`)
 *         playing local offline Kokoro-82M British neural WAV (`POST /api/speech/speak`).
 *         Uses native OS media routing (immune to macOS CoreAudio Web Audio detachment
 *         after mic capture) and computes real-time syllable RMS directly from the WAV PCM
 *         bytes synced to `audio.currentTime` for the animated Velvet Voice Orb.
 * Tier 2 (Fallback): Fresh post-mic Web Audio `AudioContext` if `<audio>` fails.
 * Tier 3 (Offline Fallback): Browser `window.speechSynthesis` selecting local offline
 *         `en-GB` voices first (avoiding Chrome's cancel-before-speak silence bug).
 *
 * Never pretends to be speaking if playback is blocked; notifies `onBlocked` so the UI
 * can offer a one-tap instant playback button using the already-fetched WAV buffer.
 */
import { useEffect, useState } from 'react';
import { probeLocalSpeech } from './speechRecognizer.js';

const VOICE_ENABLED_KEY = 'wanderline:concierge_voice_enabled';
const VOICE_STYLE_KEY = 'wanderline:concierge_voice_style';
const RESUME_TIMEOUT_MS = 450;
const PLAY_START_TIMEOUT_MS = 2500;
const SPEECH_SYNTH_TIMEOUT_MS = 18_000;
const TTS_FETCH_TIMEOUT_MS = 1200;
const TTS_CACHE_MAX_ENTRIES = 32;
const ttsAudioCache = new Map();

// Valid 44-byte 1-sample silent PCM WAV data URI used to unlock the persistent <audio>
// element synchronously inside the user's first click/tap gesture.
const SILENT_WAV_DATA_URI =
  'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

export const BRITISH_VOICE_PRESETS = [
  { id: 'velvet_british', label: 'Velvet UK' },
  { id: 'bf_isabella', label: 'Isabella UK' },
  { id: 'bf_lily', label: 'Lily UK' },
];

let voiceEnabled = true;
let voicePreset = 'velvet_british';
let sharedAudioEl = null;
let audioUnlocked = false;
let activeVoiceSpeakers = 0;

export function isConciergeSpeaking() {
  return activeVoiceSpeakers > 0;
}

try {
  const savedOn = window?.localStorage?.getItem(VOICE_ENABLED_KEY);
  if (savedOn === '0') voiceEnabled = false;
  const savedStyle = window?.localStorage?.getItem(VOICE_STYLE_KEY);
  if (savedStyle && BRITISH_VOICE_PRESETS.some((p) => p.id === savedStyle)) {
    voicePreset = savedStyle;
  }
} catch {
  // Ignore storage restrictions.
}

const listeners = new Set();
function notify() {
  for (const fn of listeners) fn();
}

export function isConciergeVoiceEnabled() {
  return voiceEnabled;
}

export function setConciergeVoiceEnabled(next) {
  voiceEnabled = Boolean(next);
  try { window?.localStorage?.setItem(VOICE_ENABLED_KEY, voiceEnabled ? '1' : '0'); } catch { /* ignore */ }
  notify();
}

export function getConciergeVoicePreset() {
  return voicePreset;
}

export function setConciergeVoicePreset(next) {
  if (!BRITISH_VOICE_PRESETS.some((p) => p.id === next)) return;
  voicePreset = next;
  try { window?.localStorage?.setItem(VOICE_STYLE_KEY, voicePreset); } catch { /* ignore */ }
  notify();
}

export function useConciergeVoiceSettings() {
  const [, bump] = useState(0);
  useEffect(() => {
    const fn = () => bump((n) => n + 1);
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  }, []);
  return {
    enabled: voiceEnabled,
    preset: voicePreset,
    presetLabel: BRITISH_VOICE_PRESETS.find((p) => p.id === voicePreset)?.label ?? 'Velvet UK',
    setEnabled: setConciergeVoiceEnabled,
    setPreset: setConciergeVoicePreset,
  };
}

function getSharedAudioEl() {
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent || '')) return null;
  if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
    return typeof Audio === 'function' ? new Audio() : null;
  }
  if (!sharedAudioEl) {
    const el = document.createElement('audio');
    el.setAttribute('aria-hidden', 'true');
    el.preload = 'auto';
    el.playsInline = true;
    el.muted = false;
    el.volume = 1.0;
    el.style.display = 'none';
    try { document.body?.appendChild(el); } catch { /* ignore */ }
    sharedAudioEl = el;
  }
  return sharedAudioEl;
}

/**
 * Synchronously unlock the persistent DOM `<audio>` element inside any user click/keydown.
 * Ensures Clara's offline Kokoro WAV plays audibly through the OS media pipeline even
 * 10-60s later after microphone capture (`getUserMedia`) + Whisper STT + Kokoro TTS.
 */
export function unlockConciergeAudio() {
  try {
    const el = getSharedAudioEl();
    if (el && !audioUnlocked && typeof el.play === 'function') {
      // Only prime when not currently speaking real audio
      if (el.paused || !el.currentSrc) {
        el.src = SILENT_WAV_DATA_URI;
        el.muted = false;
        el.volume = 1.0;
        const p = el.play();
        if (p && typeof p.then === 'function') {
          void p.then(() => {
            audioUnlocked = true;
          }).catch(() => undefined);
        }
      }
    }
  } catch {
    // Best-effort unlock only; fallbacks remain active.
  }
  try {
    if (typeof window !== 'undefined' && typeof window.speechSynthesis?.getVoices === 'function') {
      window.speechSynthesis.getVoices();
    }
  } catch {
    // Ignore browser synthesis restrictions.
  }
}

/**
 * Pre-compute a lightweight 20fps RMS amplitude envelope directly from a 16-bit PCM WAV
 * ArrayBuffer so the Velvet Voice Orb pulses accurately with Clara's voice without
 * routing `<audio>` through Web Audio (avoiding macOS CoreAudio mic-switch silence).
 */
function buildWavEnvelope(arrayBuffer, fps = 20) {
  try {
    if (!arrayBuffer || arrayBuffer.byteLength < 44) return null;
    const view = new DataView(arrayBuffer);
    // Check "RIFF" ... "WAVE"
    if (view.getUint32(0, false) !== 0x52494646 || view.getUint32(8, false) !== 0x57415645) {
      return null;
    }
    const sampleRate = view.getUint32(24, true) || 24000;
    const bitsPerSample = view.getUint16(34, true) || 16;
    if (bitsPerSample !== 16) return null;
    // Locate "data" chunk
    let offset = 12;
    let dataOffset = 44;
    let dataSize = arrayBuffer.byteLength - 44;
    while (offset + 8 <= arrayBuffer.byteLength) {
      const id = view.getUint32(offset, false);
      const sz = view.getUint32(offset + 4, true);
      if (id === 0x64617461) {
        dataOffset = offset + 8;
        dataSize = Math.min(sz, arrayBuffer.byteLength - dataOffset);
        break;
      }
      offset += 8 + sz;
    }
    const totalSamples = Math.floor(dataSize / 2);
    if (totalSamples <= 0) return null;
    const pcm = new Int16Array(arrayBuffer, dataOffset, totalSamples);
    const step = Math.max(1, Math.floor(sampleRate / fps));
    const bins = Math.ceil(totalSamples / step);
    const env = new Float32Array(bins);
    for (let b = 0; b < bins; b += 1) {
      const start = b * step;
      const end = Math.min(totalSamples, start + step);
      let sumSq = 0;
      let count = 0;
      for (let i = start; i < end; i += 4) {
        const norm = pcm[i] / 32768;
        sumSq += norm * norm;
        count += 1;
      }
      const rms = count > 0 ? Math.sqrt(sumSq / count) : 0;
      env[b] = Number(Math.min(1, Math.max(0.12, rms / 0.14)).toFixed(2));
    }
    return { env, fps, durationSec: totalSamples / sampleRate };
  } catch {
    return null;
  }
}

function pickBrowserBritishVoice() {
  if (typeof window === 'undefined' || !window.speechSynthesis?.getVoices) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  // Strictly prefer LOCAL offline voices first, as remote Google voices often fail silently offline.
  const localVoices = voices.filter((v) => v.localService !== false);
  const pools = [localVoices, voices];
  const preferredNames = ['serena', 'martha', 'kate', 'stephanie', 'shelley', 'flo', 'sonia', 'libby', 'moira', 'karen', 'samantha'];
  for (const pool of pools) {
    const gb = pool.filter((v) => String(v.lang || '').toLowerCase().startsWith('en-gb'));
    for (const name of preferredNames) {
      const hit = gb.find((v) => v.name.toLowerCase().includes(name));
      if (hit) return hit;
    }
    if (gb[0]) return gb[0];
    const en = pool.filter((v) => String(v.lang || '').toLowerCase().startsWith('en'));
    for (const name of preferredNames) {
      const hit = en.find((v) => v.name.toLowerCase().includes(name));
      if (hit) return hit;
    }
    if (en[0]) return en[0];
  }
  return null;
}



function revealSegmentWords(prefix, segmentText, currentTime, duration) {
  const words = String(segmentText || '').trim().split(/\s+/).filter(Boolean);
  if (!words.length) return prefix;
  const dur = Number.isFinite(duration) && duration > 0.15 ? duration : Math.max(0.8, words.length * 0.32);
  // Slight +0.16s visual lead feels naturally locked to the syllable you are hearing.
  const frac = Math.min(1, Math.max(0.06, ((currentTime || 0) + 0.16) / dur));
  const count = Math.max(1, Math.min(words.length, Math.ceil(words.length * frac)));
  const segSlice = words.slice(0, count).join(' ');
  return prefix ? `${prefix} ${segSlice}` : segSlice;
}

function splitSentences(text) {
  const clean = String(text || '').trim();
  if (!clean) return [];
  const parts = clean.split(/(?<=[.!?])\s+(?=[A-Z₹])/).map((s) => s.trim()).filter(Boolean);
  if (parts.length <= 1) return [clean];
  // Merge tiny trailing fragments (< 18 chars) with previous sentence for natural cadence
  const merged = [];
  for (const p of parts) {
    if (merged.length > 0 && p.length < 18) {
      merged[merged.length - 1] = `${merged[merged.length - 1]} ${p}`;
    } else {
      merged.push(p);
    }
  }
  return merged;
}

function withTimeout(promise, ms) {
  let timer = null;
  return Promise.race([
    Promise.resolve(promise).finally(() => { if (timer) clearTimeout(timer); }),
    new Promise((resolve) => { timer = setTimeout(() => resolve('__timeout__'), ms); }),
  ]);
}

/**
 * Create an interruptible concierge speaker with real-time speaking amplitude for orb animation.
 *
 * @param {{
 *   onStateChange?: (state: 'idle' | 'loading' | 'speaking' | 'blocked') => void,
 *   onLevelChange?: (level: number) => void,
 *   onFinished?: (meta: { interrupted: boolean }) => void,
 *   onBlocked?: () => void,
 * }} callbacks
 */
export function createConciergeVoice(callbacks = {}) {
  let seq = 0;
  let localActive = false;
  function emitState(st) {
    const busy = st === 'loading' || st === 'speaking';
    if (busy && !localActive) { localActive = true; activeVoiceSpeakers += 1; }
    else if (!busy && localActive) { localActive = false; activeVoiceSpeakers = Math.max(0, activeVoiceSpeakers - 1); }
    callbacks.onStateChange?.(st);
  }
  let activeAbort = null;
  let activeAudioCtx = null;
  let activeSource = null;
  let activeObjectUrl = null;
  let levelTimer = null;
  let watchdogTimer = null;
  let voicesListener = null;
  let lastFetchedAudio = null;
  let activeFullText = ''; // { text, voice, buffer, mime } for instant 0ms replay if autoplay was blocked

  function detachElHandlers(el) {
    if (!el) return;
    el.onplaying = null;
    el.onended = null;
    el.onerror = null;
  }

  function clearAudio({ keepCache = true } = {}) {
    if (levelTimer) clearInterval(levelTimer);
    levelTimer = null;
    if (watchdogTimer) clearTimeout(watchdogTimer);
    watchdogTimer = null;
    if (voicesListener && typeof window !== 'undefined' && window.speechSynthesis?.removeEventListener) {
      try { window.speechSynthesis.removeEventListener('voiceschanged', voicesListener); } catch { /* ignore */ }
    }
    voicesListener = null;
    activeAbort?.abort();
    activeAbort = null;
    if (activeSource) {
      activeSource.onended = null;
      try { activeSource.stop(); } catch { /* ignore */ }
      try { activeSource.disconnect(); } catch { /* ignore */ }
      activeSource = null;
    }
    if (activeAudioCtx) {
      void activeAudioCtx.close().catch(() => undefined);
      activeAudioCtx = null;
    }
    if (sharedAudioEl) {
      detachElHandlers(sharedAudioEl);
      try { sharedAudioEl.pause(); } catch { /* ignore */ }
    }
    if (activeObjectUrl) {
      try { URL.revokeObjectURL(activeObjectUrl); } catch { /* ignore */ }
      activeObjectUrl = null;
    }
    if (typeof window !== 'undefined' && (window.speechSynthesis?.speaking || window.speechSynthesis?.pending)) {
      try { window.speechSynthesis.cancel(); } catch { /* ignore */ }
    }
    if (!keepCache) lastFetchedAudio = null;
  }

  function stop() {
    seq += 1;
    const full = activeFullText;
    activeFullText = '';
    clearAudio();
    callbacks.onLevelChange?.(0);
    if (full) callbacks.onSubtitleUpdate?.(full);
    emitState('idle');
  }

  function finishNatural(mine) {
    if (mine !== seq) return;
    const full = activeFullText;
    activeFullText = '';
    clearAudio();
    callbacks.onLevelChange?.(0);
    if (full) callbacks.onSubtitleUpdate?.(full);
    emitState('idle');
    callbacks.onFinished?.({ interrupted: false });
  }

  async function playViaHtmlAudio(buffer, mime, mine) {
    const el = getSharedAudioEl();
    if (!el || typeof el.play !== 'function' || typeof URL?.createObjectURL !== 'function') {
      return 'unavailable';
    }
    const envInfo = buildWavEnvelope(buffer);
    const blob = new Blob([buffer], { type: mime || 'audio/wav' });
    const url = URL.createObjectURL(blob);
    activeObjectUrl = url;
    detachElHandlers(el);
    el.muted = false;
    el.volume = 1.0;
    el.src = url;
    try { el.currentTime = 0; } catch { /* ignore */ }

    let started = false;
    const onStarted = () => {
      if (started || mine !== seq) return;
      started = true;
      audioUnlocked = true;
      emitState('speaking');
      const segDur = envInfo?.durationSec || el.duration || 0;
      if (activeFullText) {
        callbacks.onSubtitleUpdate?.(revealSegmentWords('', activeFullText, 0, segDur));
      }
      let phase = 0;
      levelTimer = setInterval(() => {
        if (mine !== seq) return;
        const ct = el.currentTime || 0;
        const dur = (Number.isFinite(el.duration) && el.duration > 0) ? el.duration : segDur;
        if (activeFullText) {
          callbacks.onSubtitleUpdate?.(revealSegmentWords('', activeFullText, ct, dur));
        }
        if (envInfo) {
          const idx = Math.min(envInfo.env.length - 1, Math.max(0, Math.floor(ct * envInfo.fps)));
          callbacks.onLevelChange?.(envInfo.env[idx] ?? 0.25);
        } else {
          phase += 0.6;
          callbacks.onLevelChange?.(Number((0.35 + Math.abs(Math.sin(phase)) * 0.55).toFixed(2)));
        }
      }, 60);
      const expectedMs = envInfo ? Math.ceil(envInfo.durationSec * 1000) : 12_000;
      watchdogTimer = setTimeout(() => finishNatural(mine), Math.max(3000, expectedMs + 3000));
    };

    el.onplaying = onStarted;
    el.onended = () => finishNatural(mine);
    el.onerror = () => finishNatural(mine);

    try {
      const outcome = await withTimeout(
        el.play().then(() => 'ok').catch((err) => (err?.name === 'NotAllowedError' ? 'blocked' : 'error')),
        PLAY_START_TIMEOUT_MS,
      );
      if (mine !== seq) return 'cancelled';
      if (outcome === 'ok') {
        onStarted();
        return 'ok';
      }
      detachElHandlers(el);
      try { el.pause(); } catch { /* ignore */ }
      return outcome === 'blocked' ? 'blocked' : 'error';
    } catch {
      detachElHandlers(el);
      return 'error';
    }
  }

  async function playViaFreshAudioContext(buffer, mine) {
    const AudioCtor = typeof window !== 'undefined' ? (window.AudioContext || window.webkitAudioContext) : null;
    if (typeof AudioCtor !== 'function') return 'unavailable';
    try {
      // Always create a FRESH post-mic AudioContext so macOS CoreAudio never hands us a dead pre-mic stream.
      const ctx = new AudioCtor();
      activeAudioCtx = ctx;
      if (ctx.state === 'suspended' && typeof ctx.resume === 'function') {
        await withTimeout(ctx.resume().catch(() => undefined), RESUME_TIMEOUT_MS);
      }
      if (mine !== seq) return 'cancelled';
      if (ctx.state !== 'running' && ctx.state !== undefined) {
        void ctx.close().catch(() => undefined);
        activeAudioCtx = null;
        return 'blocked';
      }
      const decoded = await ctx.decodeAudioData(buffer.slice(0));
      if (mine !== seq) return 'cancelled';
      const src = ctx.createBufferSource();
      src.buffer = decoded;
      const analyser = typeof ctx.createAnalyser === 'function' ? ctx.createAnalyser() : null;
      if (analyser) {
        analyser.fftSize = 256;
        src.connect(analyser);
        analyser.connect(ctx.destination);
      } else {
        src.connect(ctx.destination);
      }
      activeSource = src;

      emitState('speaking');
      if (activeFullText) callbacks.onSubtitleUpdate?.(activeFullText);
      if (analyser) {
        const samples = new Float32Array(analyser.fftSize);
        levelTimer = setInterval(() => {
          if (mine !== seq) return;
          analyser.getFloatTimeDomainData(samples);
          let sumSq = 0;
          for (let i = 0; i < samples.length; i += 1) sumSq += samples[i] * samples[i];
          const rms = Math.sqrt(sumSq / samples.length);
          const lvl = Math.min(1, Math.max(0.14, rms / 0.11));
          callbacks.onLevelChange?.(Number(lvl.toFixed(2)));
        }, 70);
      }
      const durationMs = Number.isFinite(decoded?.duration) ? Math.ceil(decoded.duration * 1000) : 12_000;
      watchdogTimer = setTimeout(() => finishNatural(mine), Math.max(3000, durationMs + 2500));
      src.onended = () => finishNatural(mine);
      src.start(0);
      return 'ok';
    } catch {
      if (activeAudioCtx) {
        void activeAudioCtx.close().catch(() => undefined);
        activeAudioCtx = null;
      }
      return 'error';
    }
  }

  async function playArrayBuffer(buffer, mime, mine) {
    // Tier 1 (Primary): Native DOM <audio> element (rock-solid across macOS mic switches)
    const htmlStatus = await playViaHtmlAudio(buffer, mime, mine);
    if (htmlStatus === 'ok' || htmlStatus === 'cancelled') return htmlStatus;

    // Tier 2: Fresh post-mic Web Audio AudioContext fallback
    const ctxStatus = await playViaFreshAudioContext(buffer, mine);
    if (ctxStatus === 'ok' || ctxStatus === 'cancelled') return ctxStatus;

    return htmlStatus === 'blocked' || ctxStatus === 'blocked' ? 'blocked' : 'error';
  }

  function speakBrowserFallback(text, mine) {
    if (typeof window === 'undefined' || typeof window.SpeechSynthesisUtterance !== 'function' || !window.speechSynthesis?.speak) {
      finishNatural(mine);
      return;
    }
    let started = false;
    const launch = () => {
      if (started || mine !== seq) return;
      started = true;
      if (voicesListener && window.speechSynthesis?.removeEventListener) {
        try { window.speechSynthesis.removeEventListener('voiceschanged', voicesListener); } catch { /* ignore */ }
      }
      voicesListener = null;
      try {
        const utter = new window.SpeechSynthesisUtterance(text);
        utter.lang = 'en-GB';
        utter.rate = 0.93;
        utter.pitch = 0.96;
        const chosen = pickBrowserBritishVoice();
        if (chosen) utter.voice = chosen;
        let phase = 0;
        utter.onstart = () => {
          if (mine !== seq) return;
          emitState('speaking');
          if (activeFullText) callbacks.onSubtitleUpdate?.(activeFullText);
          levelTimer = setInterval(() => {
            if (mine !== seq) return;
            phase += 0.55;
            callbacks.onLevelChange?.(Number((0.3 + Math.abs(Math.sin(phase)) * 0.55).toFixed(2)));
          }, 100);
        };
        utter.onend = () => finishNatural(mine);
        utter.onerror = () => finishNatural(mine);
        watchdogTimer = setTimeout(() => finishNatural(mine), SPEECH_SYNTH_TIMEOUT_MS);
        window.speechSynthesis.speak(utter);
        // Chrome macOS workaround: nudge synthesis queue if paused
        try { window.speechSynthesis.resume?.(); } catch { /* ignore */ }
      } catch {
        finishNatural(mine);
      }
    };

    const existing = window.speechSynthesis.getVoices?.() || [];
    if (existing.length > 0 || !window.speechSynthesis.addEventListener) {
      // Brief 60ms delay prevents Chrome macOS silent drop after a preceding cancel()
      setTimeout(() => launch(), 60);
      return;
    }
    voicesListener = () => launch();
    try { window.speechSynthesis.addEventListener('voiceschanged', voicesListener); } catch { /* ignore */ }
    setTimeout(() => launch(), 250);
  }

  async function fetchSentenceAudio(sentence, voice, speed, signal) {
    const cacheKey = `${voice}|${speed}|${sentence}`;
    const cached = ttsAudioCache.get(cacheKey);
    if (cached) {
      // Refresh LRU recency
      ttsAudioCache.delete(cacheKey);
      ttsAudioCache.set(cacheKey, cached);
      return { buffer: cached.buffer, mime: cached.mime };
    }
    // Race backend TTS against a fast timeout so slow synthesis falls back instantly to local speechSynthesis.
    const fetchAbort = new AbortController();
    const onParentAbort = () => fetchAbort.abort();
    if (signal) {
      if (signal.aborted) return null;
      signal.addEventListener('abort', onParentAbort, { once: true });
    }
    const timer = setTimeout(() => fetchAbort.abort(), TTS_FETCH_TIMEOUT_MS);
    try {
      const resp = await fetch('/api/speech/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: sentence, voice, speed }),
        signal: fetchAbort.signal,
      });
      if (!resp.ok) return null;
      const mime = resp.headers.get('content-type') || 'audio/wav';
      const buffer = await resp.arrayBuffer();
      if (ttsAudioCache.size >= TTS_CACHE_MAX_ENTRIES) {
        const oldestKey = ttsAudioCache.keys().next().value;
        if (oldestKey !== undefined) ttsAudioCache.delete(oldestKey);
      }
      ttsAudioCache.set(cacheKey, { buffer, mime });
      lastFetchedAudio = { key: cacheKey, buffer, mime };
      return { buffer, mime };
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', onParentAbort);
    }
  }

  function waitAudioDone(buffer, mime, mine, subtitlePrefix = '', segmentText = '') {
    return new Promise((resolve) => {
      const origFinish = finishNatural;
      void (async () => {
        // Play single segment without triggering callbacks.onFinished yet when more segments follow
        const el = getSharedAudioEl();
        if (el && typeof el.play === 'function' && typeof URL?.createObjectURL === 'function') {
          const envInfo = buildWavEnvelope(buffer);
          const blob = new Blob([buffer], { type: mime || 'audio/wav' });
          const url = URL.createObjectURL(blob);
          if (activeObjectUrl) { try { URL.revokeObjectURL(activeObjectUrl); } catch { /* ignore */ } }
          activeObjectUrl = url;
          detachElHandlers(el);
          el.muted = false;
          el.volume = 1.0;
          el.src = url;
          try { el.currentTime = 0; } catch { /* ignore */ }
          let settled = false;
          const done = (outcome) => {
            if (settled) return;
            settled = true;
            if (levelTimer) clearInterval(levelTimer);
            levelTimer = null;
            if (watchdogTimer) clearTimeout(watchdogTimer);
            watchdogTimer = null;
            detachElHandlers(el);
            resolve(outcome);
          };
          let started = false;
          const onStarted = () => {
            if (started || mine !== seq) return;
            started = true;
            audioUnlocked = true;
            emitState('speaking');
            const segDur = envInfo?.durationSec || el.duration || 0;
            if (segmentText) {
              callbacks.onSubtitleUpdate?.(revealSegmentWords(subtitlePrefix, segmentText, 0, segDur));
            }
            let phase = 0;
            levelTimer = setInterval(() => {
              if (mine !== seq) return;
              const ct = el.currentTime || 0;
              const dur = (Number.isFinite(el.duration) && el.duration > 0) ? el.duration : segDur;
              if (segmentText) {
                callbacks.onSubtitleUpdate?.(revealSegmentWords(subtitlePrefix, segmentText, ct, dur));
              }
              if (envInfo) {
                const idx = Math.min(envInfo.env.length - 1, Math.max(0, Math.floor(ct * envInfo.fps)));
                callbacks.onLevelChange?.(envInfo.env[idx] ?? 0.25);
              } else {
                phase += 0.6;
                callbacks.onLevelChange?.(Number((0.35 + Math.abs(Math.sin(phase)) * 0.55).toFixed(2)));
              }
            }, 60);
            const expectedMs = envInfo ? Math.ceil(envInfo.durationSec * 1000) : 12_000;
            watchdogTimer = setTimeout(() => done('ok'), Math.max(3000, expectedMs + 3000));
          };
          el.onplaying = onStarted;
          el.onended = () => done('ok');
          el.onerror = () => done('error');
          try {
            const outcome = await withTimeout(
              el.play().then(() => 'ok').catch((err) => (err?.name === 'NotAllowedError' ? 'blocked' : 'error')),
              PLAY_START_TIMEOUT_MS,
            );
            if (mine !== seq) { done('cancelled'); return; }
            if (outcome === 'ok') { onStarted(); return; }
            try { el.pause(); } catch { /* ignore */ }
            done(outcome === 'blocked' ? 'blocked' : 'error');
            return;
          } catch {
            done('error');
            return;
          }
        }
        // Fallback path
        const res = await playArrayBuffer(buffer, mime, mine);
        resolve(res);
      })();
      void origFinish;
    });
  }

  async function speak(text, { voice = voicePreset, speed = 0.93, force = false } = {}) {
    const clean = String(text || '').trim();
    if (!clean || (!voiceEnabled && !force)) {
      callbacks.onFinished?.({ interrupted: false });
      return false;
    }
    clearAudio({ keepCache: true });
    const mine = ++seq;
    activeFullText = clean;
    callbacks.onSubtitleUpdate?.('');
    emitState('loading');

    const sentences = splitSentences(clean);

    try {
      let status = await probeLocalSpeech();
      if (mine !== seq) return false;
      if (!status?.tts?.available) {
        status = await probeLocalSpeech({ force: true });
        if (mine !== seq) return false;
      }
      if (status?.tts?.available && typeof fetch === 'function') {
        const abort = new AbortController();
        activeAbort = abort;

        if (sentences.length <= 1) {
          const item = await fetchSentenceAudio(clean, voice, speed, abort.signal);
          if (mine !== seq) return false;
          if (item) {
            const res = await playArrayBuffer(item.buffer, item.mime, mine);
            if (res === 'ok') return true;
            if (res === 'cancelled') return false;
            if (res === 'blocked') {
              callbacks.onLevelChange?.(0);
              if (activeFullText) callbacks.onSubtitleUpdate?.(activeFullText);
              emitState('blocked');
              callbacks.onBlocked?.();
              return false;
            }
          }
        } else {
          // Sentence-pipelined playback: start speaking sentence 1 immediately while
          // pre-fetching sentence 2 in parallel so there is 0ms gap between sentences!
          let nextPromise = fetchSentenceAudio(sentences[0], voice, speed, abort.signal);
          let completedAll = true;
          let revealedPrefix = '';
          for (let i = 0; i < sentences.length; i += 1) {
            const item = await nextPromise;
            if (mine !== seq) return false;
            if (!item) { completedAll = false; break; }
            if (i + 1 < sentences.length) {
              nextPromise = fetchSentenceAudio(sentences[i + 1], voice, speed, abort.signal).catch(() => null);
            }
            let res = await waitAudioDone(item.buffer, item.mime, mine, revealedPrefix, sentences[i]);
            if (res === 'ok') {
              revealedPrefix = revealedPrefix ? `${revealedPrefix} ${sentences[i]}` : sentences[i];
              callbacks.onSubtitleUpdate?.(revealedPrefix);
            }
            if (res === 'error' && mine === seq) {
              // Fall back to fresh post-mic AudioContext for this segment
              res = await playViaFreshAudioContext(item.buffer, mine);
            }
            if (mine !== seq || res === 'cancelled') return false;
            if (res === 'blocked') {
              callbacks.onLevelChange?.(0);
              if (activeFullText) callbacks.onSubtitleUpdate?.(activeFullText);
              emitState('blocked');
              callbacks.onBlocked?.();
              return false;
            }
            if (res !== 'ok') { completedAll = false; break; }
          }
          if (completedAll && mine === seq) {
            finishNatural(mine);
            return true;
          }
          if (mine !== seq) return false;
        }
      }
    } catch {
      if (mine !== seq) return false;
    }

    if (mine !== seq) return false;
    speakBrowserFallback(clean, mine);
    return true;
  }

  return { speak, stop };
}
