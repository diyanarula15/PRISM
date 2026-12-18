/**
 * scene/choreography.js - scroll-choreography controller.
 *
 * Turns raw page scroll into a damped 0–1 `progress` and from it derives
 * everything the opening sequence needs each frame:
 *
 *   Stage 1 "cabin"  (0.00–0.10)  camera seated inside the plane
 *   Stage 2 "flight" (0.10–0.55)  camera dollies through the window; cabin
 *                                 fades/scales out; wing banks away
 *   Stage 3 "hero"   (0.60–1.00)  camera settles on the Rule-of-Thirds hero
 *
 * It owns NO Three.js objects - it only outputs a plain `state` that
 * `createScene.js` applies to the camera, fog and actors. The current stage
 * is mirrored to `<html data-stage="…">` so the HUD can react in pure CSS.
 *
 * All timing lives in `config.js` (SCROLL, STAGES, TRANSITIONS,
 * CAMERA_KEYFRAMES). No scroll library needed: progress is measured from the
 * `[data-scroll-track]` element and eased with an exponential damper.
 *
 * DEBUG: open the page with `?progress=0.3` to pin the sequence at a fixed
 * progress (ignores scrolling) - handy for tuning keyframes and screenshots.
 */

import * as THREE from 'three';
import { CABIN, CAMERA_KEYFRAMES, SCROLL, STAGES, TRANSITIONS } from './config.js';

const clamp01 = (x) => Math.min(1, Math.max(0, x));
/** Smooth 0→1 ramp of `x` across [a, b]. */
const ramp = (a, b, x) => {
  const t = clamp01((x - a) / (b - a));
  return t * t * (3 - 2 * t);
};

const keyframeSpans = CAMERA_KEYFRAMES.slice(1).map((keyframe, index) => keyframe.at - CAMERA_KEYFRAMES[index].at);

/** A shape-preserving tangent for one coordinate, in units of scroll progress. */
function sharedSlope(before, after, leftSpan, rightSpan) {
  if (before * after <= 0) return 0;
  const leftWeight = 2 * rightSpan + leftSpan;
  const rightWeight = rightSpan + 2 * leftSpan;
  return (leftWeight + rightWeight) / (leftWeight / before + rightWeight / after);
}

function buildCameraPath(property, portrait) {
  const points = CAMERA_KEYFRAMES.map(({ [property]: [x, y, z] }) => {
    const inCabin = z > CABIN.position[2] + 1;
    const center = portrait && (inCabin || property === 'target');
    return new THREE.Vector3(center ? x * 0.2 : x, y, portrait && inCabin ? z + CABIN.tallPullback : z);
  });
  const slopes = keyframeSpans.map((span, index) => points[index + 1].clone().sub(points[index]).divideScalar(span));
  const tangents = points.map((_, index) => {
    if (index === 0 || index === points.length - 1) return new THREE.Vector3();
    const before = slopes[index - 1];
    const after = slopes[index];
    const leftSpan = keyframeSpans[index - 1];
    const rightSpan = keyframeSpans[index];
    return new THREE.Vector3(
      sharedSlope(before.x, after.x, leftSpan, rightSpan),
      sharedSlope(before.y, after.y, leftSpan, rightSpan),
      sharedSlope(before.z, after.z, leftSpan, rightSpan),
    );
  });

  // Use the same velocity on either side of each keyframe, even when their
  // scroll intervals differ. A held coordinate stays flat without overshoot.
  return keyframeSpans.map((span, index) => new THREE.CubicBezierCurve3(
    points[index],
    points[index].clone().addScaledVector(tangents[index], span / 3),
    points[index + 1].clone().addScaledVector(tangents[index + 1], -span / 3),
    points[index + 1],
  ));
}

const widePosition = buildCameraPath('position', false);
const wideTarget = buildCameraPath('target', false);
const portraitPosition = buildCameraPath('position', true);
const portraitTarget = buildCameraPath('target', true);

// Leave a small margin when scrolling back across a stage boundary so a few
// pixels of touchpad or mobile scroll jitter don't restart the HUD transition.
const stageMargin = 0.005;
const maxFrameDelta = 0.05;

/**
 * @typedef {Object} ChoreographyState
 * @property {number} progress      Damped scroll progress, 0–1.
 * @property {'cabin'|'flight'|'hero'} stage  Current stage name.
 * @property {number} flight        0 in the cabin → 1 once the hero is reached (eased).
 * @property {number} cabinOpacity  1 → 0 as the window frame passes the camera.
 * @property {number} cabinScale    1 → 1.5 "scale out" paired with the fade.
 * @property {number} wingBank      0 → 1 as the wing rolls off-screen.
 * @property {THREE.Vector3} position  Camera position for this frame.
 * @property {THREE.Vector3} target    Camera look-at point for this frame.
 */

/**
 * Create the controller.
 *
 * @param {{ reducedMotion?: boolean }} [options]
 *   reducedMotion - skip the sequence: progress is pinned to 1 (hero).
 * @returns {{
 *   state: ChoreographyState,
 *   setAspect: (aspect: number) => void,
 *   update: (delta: number) => ChoreographyState,
 *   settle: () => ChoreographyState,
 *   dispose: () => void,
 * }}
 */
export function createChoreography({ reducedMotion = false, startAtHero = false } = {}) {
  const track = document.querySelector('[data-scroll-track]');
  const pinned = new URLSearchParams(window.location.search).get('progress');
  const isPinned = pinned !== null && !Number.isNaN(Number(pinned));
  const tracksScroll = Boolean(track) && !reducedMotion && !isPinned && !startAtHero;
  const dataset = document.documentElement.dataset;
  let target = 1;
  let progress;
  let trackTop = 0;
  let trackDistance = 0;
  let portraitBlend = 0;
  let renderedBlend;
  const portraitPoint = new THREE.Vector3();

  /** @type {ChoreographyState} */
  const state = {
    progress: 0,
    stage: 'cabin',
    flight: 0,
    cabinOpacity: 1,
    cabinScale: 1,
    wingBank: 0,
    position: new THREE.Vector3(),
    target: new THREE.Vector3(),
  };

  function readScroll() {
    target = trackDistance > 0 ? clamp01((window.scrollY - trackTop) / trackDistance) : 1;
  }

  /** Refresh viewport-dependent framing and scroll bounds during layout. */
  function setAspect(aspect) {
    if (Number.isFinite(aspect) && aspect > 0) portraitBlend = 1 - ramp(0.9, 1.1, aspect);
    if (tracksScroll) {
      const rect = track.getBoundingClientRect();
      trackTop = rect.top + window.scrollY;
      trackDistance = rect.height - window.innerHeight;
      readScroll();
    }
  }

  function applyFrame() {
    if (state.progress !== progress || renderedBlend !== portraitBlend) {
      const cabinEnd = STAGES.cabin.end - (state.stage === 'cabin' ? 0 : stageMargin);
      const heroStart = STAGES.hero.start - (state.stage === 'hero' ? stageMargin : 0);
      state.stage = progress < cabinEnd ? 'cabin' : progress < heroStart ? 'flight' : 'hero';
      state.progress = progress;
      state.flight = ramp(STAGES.flight.start, STAGES.hero.start, progress);
      const fade = ramp(TRANSITIONS.cabinFade[0], TRANSITIONS.cabinFade[1], progress);
      state.cabinOpacity = 1 - fade;
      state.cabinScale = 1 + fade * 0.5;
      state.wingBank = ramp(TRANSITIONS.wingBank[0], TRANSITIONS.wingBank[1], progress);

      let segment = 0;
      while (segment < keyframeSpans.length - 1 && progress > CAMERA_KEYFRAMES[segment + 1].at) segment++;
      const fraction = clamp01((progress - CAMERA_KEYFRAMES[segment].at) / keyframeSpans[segment]);
      widePosition[segment].getPoint(fraction, state.position);
      wideTarget[segment].getPoint(fraction, state.target);
      if (portraitBlend > 0) {
        state.position.lerp(portraitPosition[segment].getPoint(fraction, portraitPoint), portraitBlend);
        state.target.lerp(portraitTarget[segment].getPoint(fraction, portraitPoint), portraitBlend);
      }
      renderedBlend = portraitBlend;
    }
    if (dataset.stage !== state.stage) dataset.stage = state.stage;
    return state;
  }

  /**
   * Advance the damped progress and recompute the frame state.
   * @param {number} delta  Seconds since the previous frame.
   * @returns {ChoreographyState}
   */
  function update(delta) {
    if (tracksScroll && progress !== target && Number.isFinite(delta) && delta > 0) {
      const step = Math.min(delta, maxFrameDelta);
      progress += (target - progress) * (1 - Math.exp(-step * SCROLL.damping));
      if (Math.abs(target - progress) < 0.0002) progress = target;
    }
    return applyFrame();
  }

  function dispose() {
    if (tracksScroll) window.removeEventListener('scroll', readScroll);
  }

  function settle() {
    if (tracksScroll) progress = target;
    return applyFrame();
  }

  // A previous WebGL fallback may have collapsed the track in CSS.
  if (tracksScroll && dataset.stage === 'static') dataset.stage = 'cabin';
  setAspect(window.innerWidth / window.innerHeight || 1);
  progress = isPinned && !reducedMotion ? clamp01(Number(pinned)) : target;
  applyFrame();

  if (tracksScroll) window.addEventListener('scroll', readScroll, { passive: true });
  return { state, setAspect, update, settle, dispose };
}
