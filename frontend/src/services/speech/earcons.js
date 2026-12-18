/**
 * Subtle zero-asset synthesized Web Audio cues (earcons) for voice & form-fill milestones.
 * Inspired by ASHA_Sathi's acoustic feedback layer; safe no-op in jsdom/SSR or when muted.
 */
import { useSyncExternalStore } from 'react';

const STORAGE_KEY = 'wanderline_sound_cues_v1';
const listeners = new Set();

function readInitialEnabled() {
  try {
    return typeof window !== 'undefined' && window.localStorage?.getItem(STORAGE_KEY) !== 'off';
  } catch {
    return true;
  }
}

let enabled = readInitialEnabled();
let sharedCtx = null;

function notify() {
  listeners.forEach((fn) => fn());
}

export function isSoundCuesEnabled() {
  return enabled;
}

export function setSoundCuesEnabled(next) {
  enabled = Boolean(next);
  try {
    window.localStorage?.setItem(STORAGE_KEY, enabled ? 'on' : 'off');
  } catch {
    // Private browsing or test environments may disallow storage.
  }
  notify();
}

export function subscribeSoundCues(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useSoundCues() {
  return useSyncExternalStore(subscribeSoundCues, isSoundCuesEnabled, () => true);
}

function getAudioContext() {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return null;
  if (/jsdom/i.test(navigator.userAgent)) return null;
  const Ctor = window.AudioContext || window.webkitAudioContext;
  if (typeof Ctor !== 'function') return null;
  if (!sharedCtx || sharedCtx.state === 'closed') {
    sharedCtx = new Ctor();
  }
  return sharedCtx;
}

function scheduleTone(ctx, freq, offsetSec, durationSec, peakGain, type = 'sine') {
  const now = ctx.currentTime + offsetSec;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, now);
  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.linearRampToValueAtTime(peakGain, now + 0.006);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + durationSec);
  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(now);
  osc.stop(now + durationSec + 0.015);
}

/** @param {'start' | 'stop' | 'filled' | 'complete' | 'error'} kind */
export function playEarcon(kind) {
  if (!enabled) return;
  try {
    const ctx = getAudioContext();
    if (!ctx) return;
    if (ctx.state === 'suspended') void ctx.resume().catch(() => undefined);
    switch (kind) {
      case 'start':
        scheduleTone(ctx, 587.33, 0, 0.075, 0.055);     // D5
        scheduleTone(ctx, 880.0, 0.055, 0.095, 0.06);   // A5
        break;
      case 'stop':
        scheduleTone(ctx, 783.99, 0, 0.07, 0.045);      // G5
        scheduleTone(ctx, 587.33, 0.055, 0.085, 0.045); // D5
        break;
      case 'filled':
        scheduleTone(ctx, 880.0, 0, 0.11, 0.05);        // A5 crisp chime
        break;
      case 'complete':
        scheduleTone(ctx, 523.25, 0, 0.12, 0.045);      // C5
        scheduleTone(ctx, 659.25, 0.05, 0.13, 0.05);    // E5
        scheduleTone(ctx, 783.99, 0.10, 0.16, 0.055);   // G5
        break;
      case 'error':
        scheduleTone(ctx, 311.13, 0, 0.08, 0.045, 'triangle');
        scheduleTone(ctx, 277.18, 0.085, 0.10, 0.04, 'triangle');
        break;
      default:
        break;
    }
  } catch {
    // Acoustic cues are optional; never disrupt voice capture.
  }
}
