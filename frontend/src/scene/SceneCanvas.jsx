/**
 * scene/SceneCanvas.jsx - React mount point for the 3D scene.
 *
 * Renders a fixed, full-viewport <canvas> BEHIND the HUD and hands it to
 * `createScene`. All 3D logic lives in `createScene.js` + `actors/`; this
 * component only manages lifecycle (mount → start, unmount → dispose), and
 * renders the hover label ("Flights", "Stays"…) that createScene positions over
 * the hovered actor. The scene also reacts to the `scene:flyby` window event
 * (sent by the "Plan trip" button).
 */

import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { createScene } from './createScene.js';
import { STAGES } from './config.js';
import './scene.css';

const MOTION_QUERY = '(prefers-reduced-motion: reduce)';

function subscribeToMotionPreference(callback) {
  const preference = window.matchMedia?.(MOTION_QUERY);
  if (preference?.addEventListener) {
    preference.addEventListener('change', callback);
    return () => preference.removeEventListener('change', callback);
  }
  preference?.addListener?.(callback);
  return () => preference?.removeListener?.(callback);
}

const motionIsReduced = () => window.matchMedia?.(MOTION_QUERY)?.matches === true;

/**
 * Full-viewport animated background.
 * Falls back to the plain canvas colour if WebGL is unavailable.
 * @returns {JSX.Element | null}
 */
export default function SceneCanvas({ startAtHero = false } = {}) {
  const canvasRef = useRef(null);
  const labelRef = useRef(null);
  const [failed, setFailed] = useState(false);
  const reducedMotion = useSyncExternalStore(subscribeToMotionPreference, motionIsReduced, () => true);

  // Establish visibility before the first paint, rather than briefly showing the
  // hero on top of the cabin while the renderer is still being constructed.
  useLayoutEffect(() => {
    if (failed) return;
    const pinned = new URLSearchParams(window.location.search).get('progress');
    const track = document.querySelector('[data-scroll-track]')?.getBoundingClientRect();
    const immediateHero = reducedMotion || startAtHero;
    let progress = immediateHero ? 1 : 0;
    if (!reducedMotion && pinned !== null && !Number.isNaN(Number(pinned))) progress = Number(pinned);
    else if (!immediateHero && track && track.height > window.innerHeight) progress = -track.top / (track.height - window.innerHeight);
    document.documentElement.dataset.stage = progress < STAGES.cabin.end ? 'cabin' : progress < STAGES.hero.start ? 'flight' : 'hero';
  }, [failed, reducedMotion, startAtHero]);

  useEffect(() => {
    if (failed) return;
    const canvas = canvasRef.current;
    let scene;
    let startup;
    let cancelled = false;
    function stop() {
      if (cancelled) return;
      cancelled = true;
      cancelAnimationFrame(startup);
      canvas.removeEventListener('webglcontextlost', contextLost);
      try {
        scene?.dispose();
      } catch (error) {
        console.warn('[scene] Could not release the 3D scene.', error);
      }
      scene = null;
    }
    function fallback(error) {
      if (cancelled) return;
      stop();
      console.warn('[scene] WebGL unavailable - rendering HUD only.', error);
      document.documentElement.dataset.stage = 'static';
      setFailed(true);
    }
    function contextLost(event) {
      event.preventDefault();
      fallback(new Error('The graphics context was lost.'));
    }
    canvas.addEventListener('webglcontextlost', contextLost);
    // Strict Mode cancels its first effect before this frame. Avoid building,
    // compiling and immediately destroying the entire GPU scene twice.
    startup = requestAnimationFrame(() => {
      if (cancelled) return;
      try {
        const created = createScene(canvas, { reducedMotion, startAtHero, label: labelRef.current, onError: fallback });
        if (cancelled) created.dispose();
        else scene = created;
      } catch (error) {
        fallback(error);
      }
    });
    return stop;
  }, [failed, reducedMotion, startAtHero]);

  if (failed) return null;
  return (
    <>
      <canvas ref={canvasRef} className="scene-canvas" aria-hidden="true" />
      {/* Frameless hover label; createScene.js positions it over the hovered 3D actor. */}
      <div ref={labelRef} className="scene-label" aria-hidden="true">
        <span className="scene-label__tag">
          <span className="scene-label__dot" />
          <span data-label-text />
        </span>
      </div>
    </>
  );
}
