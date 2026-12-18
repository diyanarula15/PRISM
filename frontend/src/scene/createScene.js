/**
 * scene/createScene.js - the 3D world: renderer, camera, lights, loop.
 *
 * Framework-agnostic (plain Three.js). React only mounts it through
 * `SceneCanvas.jsx`; you can equally call `createScene(canvas)` from vanilla
 * JS, Vue, Svelte…
 *
 * Responsibilities
 *   1. Build the world from the actor modules in `./actors`
 *      (PlaneWindow, WorldMap, HotelLandmark, Transfers, Attraction,
 *      Itinerary, Airplanes, island plinth, clouds).
 *   2. Each frame, ask `choreography.js` where the scroll sequence is and
 *      apply its state to the camera, fog and actors.
 *   3. Keep the Rule-of-Thirds hero framing at every viewport size (`layout`).
 *   4. Damped cursor parallax: tilts the cabin view, orbits the hotel.
 *   5. Hover labels: pointing at an airliner, the hotel, the shuttle or the
 *      monument reveals a small DOM label ("Flights", "Stays", …) above it.
 *   6. `scene:flyby` window event (sent by the "Plan trip" button) → one
 *      airliner banks past.
 *
 * To add a new 3D element: write `actors/yourThing.js` exporting
 * `createYourThing(ctx) → { object, update?(elapsed, delta, state) }`, then
 * register it in the "Actors" block below. Nothing else needs to change.
 */

import * as THREE from 'three';
import { buildScenePalette, readTheme } from '../theme/theme.js';
import { CAMERA, CAMERA_KEYFRAMES, COMPOSITION, FOG, PARALLAX, PLINTH } from './config.js';
import { createChoreography } from './choreography.js';
import { createIsland } from './actors/island.js';
import { createHotelLandmark } from './actors/hotelLandmark.js';
import { createAirplanes } from './actors/airplanes.js';
import { createClouds } from './actors/clouds.js';
import { createPlaneWindow } from './actors/planeWindow.js';
import { createWorldMap } from './actors/worldMap.js';
import { createTransfers } from './actors/transfers.js';
import { createAttraction } from './actors/attraction.js';
import { createItinerary } from './actors/itinerary.js';

function release(cleanup) {
  try {
    cleanup();
  } catch (error) {
    console.warn('[scene] Could not release a 3D resource.', error);
  }
}

function disposeSceneResources(scene) {
  const resources = new Set();
  scene.traverse((node) => {
    if (node.geometry) resources.add(node.geometry);
    const materials = Array.isArray(node.material) ? node.material : [node.material];
    for (const material of materials) {
      if (!material || resources.has(material)) continue;
      resources.add(material);
      for (const value of Object.values(material)) if (value?.isTexture) resources.add(value);
    }
  });
  resources.forEach((resource) => release(() => resource.dispose()));
}

/**
 * Create and start the animated scene on a canvas.
 *
 * @param {HTMLCanvasElement} canvas  Canvas to render into (sized by CSS).
 * @param {{ reducedMotion?: boolean, label?: HTMLElement | null, onError?: (error: Error) => void }} [options]
 *   reducedMotion - skip the scroll sequence; render one static hero frame.
 *   label - element moved over the hovered actor (see SceneCanvas.jsx); its
 *   `[data-label-text]` child receives the text, `data-on` toggles visibility.
 *   onError - optional callback for failures after startup.
 * @returns {{ dispose: () => void }} Call `dispose()` on unmount.
 */
export function createScene(canvas, options = {}) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
  const scene = new THREE.Scene();
  const cleanup = [() => renderer.dispose(), () => disposeSceneResources(scene)];
  const lifecycle = {
    disposed: false,
    addCleanup: (callback) => cleanup.push(callback),
    dispose() {
      if (lifecycle.disposed) return;
      lifecycle.disposed = true;
      cleanup.reverse().forEach(release);
      cleanup.length = 0;
    },
  };

  try {
    startScene(canvas, renderer, scene, lifecycle, options);
  } catch (error) {
    lifecycle.dispose();
    throw error;
  }

  return { dispose: lifecycle.dispose };
}

function startScene(canvas, renderer, scene, lifecycle, { reducedMotion = false, startAtHero = false, label = null, onError } = {}) {
  const palette = buildScenePalette(readTheme());
  const choreography = createChoreography({ reducedMotion, startAtHero });
  lifecycle.addCleanup(choreography.dispose);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;

  scene.background = palette.canvas; // identical to the CSS canvas colour
  const fog = new THREE.Fog(palette.canvas, FOG.cabin.near, FOG.cabin.far);
  scene.fog = fog;

  // ── Camera ─────────────────────────────────────────────────────────────
  const camera = new THREE.PerspectiveCamera(CAMERA.fov, 1, CAMERA.near, CAMERA.far);
  const layoutCamera = camera.clone();
  const heroKeyframe = CAMERA_KEYFRAMES[CAMERA_KEYFRAMES.length - 1];

  // ── Studio lighting ────────────────────────────────────────────────────
  // Dome + overhead-left shadow-casting key + cool fill (so ink facets never
  // go flat black) + crisp rim (separates silhouettes from the sky).
  scene.add(new THREE.HemisphereLight(0xffffff, palette.shade, 1.7));
  const sun = new THREE.DirectionalLight(0xffffff, 2.4);
  lifecycle.addCleanup(() => sun.shadow.dispose());
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  sun.shadow.camera.left = sun.shadow.camera.bottom = -6;
  sun.shadow.camera.right = sun.shadow.camera.top = 6;
  sun.shadow.camera.near = 1;
  sun.shadow.camera.far = 30;
  sun.shadow.bias = -0.0015;
  sun.shadow.radius = 4;
  const fill = new THREE.DirectionalLight(palette.canvas, 0.7);
  const rim = new THREE.DirectionalLight(0xffffff, 1.5);
  scene.add(sun, sun.target, fill, fill.target, rim, rim.target);

  // ── Actors ─────────────────────────────────────────────────────────────
  const ctx = { palette, camera };
  const island = createIsland(ctx); // sculpted floating plinth
  const hotel = createHotelLandmark(ctx);
  const airplanes = createAirplanes(ctx);
  const clouds = createClouds(ctx);
  const planeWindow = createPlaneWindow(ctx);
  const worldMap = createWorldMap(ctx); // line-art backdrop
  const transfers = createTransfers(ctx); // ring road + shuttle
  const attraction = createAttraction(ctx); // monument arch
  const itinerary = createItinerary(ctx, { attractionTop: attraction.top });

  // ── Hover labels ───────────────────────────────────────────────────────
  // Each target keeps a bounding box in its object's local space (measured
  // now, while the objects are still un-mounted and un-animated).
  /** @param {THREE.Object3D} object */
  const localBounds = (object) => {
    object.updateMatrixWorld(true);
    return new THREE.Box3().setFromObject(object).applyMatrix4(object.matrixWorld.clone().invert());
  };
  const stayBounds = localBounds(hotel.object);
  stayBounds.min.x = stayBounds.min.z = -1.75; // the buildings, not the rim trees
  stayBounds.max.x = stayBounds.max.z = 1.75;
  const hoverTargets = [
    ...airplanes.planes.map((plane) => ({ text: 'Flights', object: plane, bounds: localBounds(plane) })),
    { text: 'Stays', object: hotel.object, bounds: stayBounds },
    { text: 'Transfers', object: transfers.shuttle, bounds: localBounds(transfers.shuttle) },
    { text: 'Attractions', object: attraction.object, bounds: localBounds(attraction.object) },
  ];

  // The whole holiday package rides (and spins with) the plinth:
  // hotel + transfers + attraction, tied together by the itinerary line.
  island.mount.add(hotel.object, transfers.object, attraction.object, itinerary.object);

  // `stage` is the right-third focal anchor; the plinth floats inside it.
  const stage = new THREE.Group();
  stage.rotation.x = PLINTH.tilt; // lean the plinth's top toward the camera
  stage.add(island.object);
  scene.add(worldMap.object, stage, airplanes.object, clouds.object, planeWindow.object);

  /** Actors with per-frame behaviour. Add yours here. */
  const animated = [island, airplanes, clouds, planeWindow, worldMap, transfers, itinerary];

  // ── Rule-of-Thirds layout ──────────────────────────────────────────────
  const ray = new THREE.Vector3();
  const offset = new THREE.Vector3();
  let previousWidth = 0;
  let previousHeight = 0;
  let previousPixelRatio = 0;
  const scrollTrack = document.querySelector('[data-scroll-track]');
  let sceneBottom = Infinity;

  /**
   * Resize the renderer and re-anchor the hero focal point so it projects
   * onto the configured NDC point (see COMPOSITION) at ANY aspect ratio.
   * Uses the settled hero camera (last keyframe), not the live one.
   */
  function layout() {
    const width = canvas.clientWidth || window.innerWidth;
    const height = canvas.clientHeight || window.innerHeight;
    sceneBottom = scrollTrack ? scrollTrack.getBoundingClientRect().bottom + window.scrollY : Infinity;
    if (!width || !height) return;
    const aspect = width / height;
    choreography.setAspect(aspect);
    // A Retina screen previously rendered four times the viewport pixels.
    // Bound GPU work without changing the composition or CSS dimensions.
    const pixelRatio = Math.min(window.devicePixelRatio || 1, 1.5, Math.sqrt(2_000_000 / (width * height)));
    const resized = width !== previousWidth || height !== previousHeight;
    if (!resized && pixelRatio === previousPixelRatio) return;
    if (pixelRatio !== previousPixelRatio) renderer.setPixelRatio(pixelRatio);
    if (resized) renderer.setSize(width, height, false);
    previousWidth = width;
    previousHeight = height;
    previousPixelRatio = pixelRatio;

    camera.aspect = aspect;
    camera.updateProjectionMatrix();
    layoutCamera.aspect = camera.aspect;
    layoutCamera.position.fromArray(heroKeyframe.position);
    layoutCamera.lookAt(offset.fromArray(heroKeyframe.target));
    layoutCamera.updateProjectionMatrix();
    layoutCamera.updateMatrixWorld();

    const wideWeight = THREE.MathUtils.smoothstep(camera.aspect, 0.9, 1.1);
    const anchor = {
      x: THREE.MathUtils.lerp(COMPOSITION.tall.x, COMPOSITION.wide.x, wideWeight),
      y: THREE.MathUtils.lerp(COMPOSITION.tall.y, COMPOSITION.wide.y, wideWeight),
      scale: THREE.MathUtils.lerp(COMPOSITION.tall.scale, COMPOSITION.wide.scale, wideWeight),
    };
    // Un-project the NDC anchor and intersect the ray with the z = 0 plane.
    ray.set(anchor.x, anchor.y, 0.5).unproject(layoutCamera).sub(layoutCamera.position).normalize();
    stage.position.copy(layoutCamera.position).addScaledVector(ray, -layoutCamera.position.z / ray.z);
    stage.scale.setScalar(anchor.scale);

    worldMap.layout(layoutCamera);
    airplanes.object.position.copy(stage.position);
    sun.position.copy(stage.position).add(offset.set(-5, 9, 7));
    sun.target.position.copy(stage.position);
    fill.position.copy(stage.position).add(offset.set(-5, -7, 6));
    fill.target.position.copy(stage.position);
    rim.position.copy(stage.position).add(offset.set(9, 1.5, -4));
    rim.target.position.copy(stage.position);

    if (reducedMotion) renderFrame(8, 0);
  }

  // ── Cursor parallax ────────────────────────────────────────────────────
  const pointer = new THREE.Vector2(); // -1…1, target
  const eased = new THREE.Vector2(); // damped value actually applied

  const cursor = { x: 0, y: 0, overScene: false }; // px; false while over interactive UI

  /** @param {PointerEvent} event */
  function onPointerMove(event) {
    if (event.pointerType === 'touch') return;
    pointer.set((event.clientX / window.innerWidth) * 2 - 1, (event.clientY / window.innerHeight) * 2 - 1);
    cursor.x = event.clientX;
    cursor.y = event.clientY;
    cursor.overScene = !event.target.closest?.('a, button, input, select, textarea, form, .slot--modifier');
  }

  function onPointerOut() {
    cursor.overScene = false;
    pointer.set(0, 0);
    if (label) delete label.dataset.on;
  }

  const labelText = label?.querySelector('[data-label-text]');
  const corner = new THREE.Vector3();
  let labelled = null;

  /**
   * Find the hover target under the cursor (smallest on-screen box wins, so
   * the shuttle and the arch beat the hotel behind them) and move the label
   * to the top-centre of its box. Boxes are projected fresh every frame, so
   * the label follows moving actors.
   */
  function updateHoverLabel(stage) {
    if (!labelText) return;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    let best = null;
    let bestArea = Infinity;

    if (stage === 'hero' && cursor.overScene) {
      for (const target of hoverTargets) {
        if (!target.object.visible) continue;
        const { min, max } = target.bounds;
        let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity, behind = false;
        for (let i = 0; i < 8; i++) {
          corner.set(i & 1 ? max.x : min.x, i & 2 ? max.y : min.y, i & 4 ? max.z : min.z);
          corner.applyMatrix4(target.object.matrixWorld).project(camera);
          if (corner.z > 1) behind = true;
          const x = (corner.x * 0.5 + 0.5) * width;
          const y = (-corner.y * 0.5 + 0.5) * height;
          left = Math.min(left, x); right = Math.max(right, x);
          top = Math.min(top, y); bottom = Math.max(bottom, y);
        }
        if (behind || right - left < 8) continue; // behind the camera, or still fading in
        const pad = 10;
        if (cursor.x < left - pad || cursor.x > right + pad || cursor.y < top - pad || cursor.y > bottom + pad) continue;
        const area = (right - left) * (bottom - top);
        if (area < bestArea) {
          bestArea = area;
          best = { target, x: (left + right) / 2, y: top };
        }
      }
    }

    if (best) {
      if (labelled !== best.target) labelText.textContent = best.target.text;
      label.style.transform = `translate3d(${best.x.toFixed(1)}px, ${best.y.toFixed(1)}px, 0)`;
      label.dataset.on = '';
    } else if (labelled) {
      delete label.dataset.on;
    }
    labelled = best?.target ?? null;
  }

  const onFlyby = () => airplanes.flyby();

  /**
   * Apply the scroll choreography + parallax, update actors, draw one frame.
   * @param {number} elapsed  Seconds since start.
   * @param {number} delta    Seconds since previous frame.
   */
  function renderFrame(elapsed, delta) {
    const state = choreography.update(delta);
    const t = state.flight; // 0 = cabin … 1 = hero

    // Fog opens up as we leave the cabin and the destination emerges.
    fog.near = THREE.MathUtils.lerp(FOG.cabin.near, FOG.hero.near, t);
    fog.far = THREE.MathUtils.lerp(FOG.cabin.far, FOG.hero.far, t);

    // Exponential damping → frame-rate independent inertia. In the cabin the
    // offset reads as a head-tilt; in the hero it slides the camera while the
    // sculpture counter-rotates, which reads as orbiting it. The look-at
    // target never moves, so the Rule-of-Thirds framing is preserved.
    eased.lerp(pointer, 1 - Math.exp(-delta * PARALLAX.damping));
    const ampX = THREE.MathUtils.lerp(PARALLAX.cabin.x, PARALLAX.hero.x, t);
    const ampY = THREE.MathUtils.lerp(PARALLAX.cabin.y, PARALLAX.hero.y, t);
    camera.position.set(state.position.x + eased.x * ampX, state.position.y - eased.y * ampY, state.position.z);
    camera.lookAt(state.target);
    stage.rotation.y = eased.x * PARALLAX.orbit * t;

    for (const actor of animated) actor.update(elapsed, delta, state);
    renderer.render(scene, camera);
    updateHoverLabel(state.stage); // after render → world matrices are current
  }

  // ── Animation loop ─────────────────────────────────────────────────────
  // DEBUG: `?time=12` starts the animation clock 12 s in (to inspect a flight moment).
  const pinnedTime = Number(new URLSearchParams(window.location.search).get('time'));
  let elapsed = Number.isFinite(pinnedTime) ? pinnedTime : 0;
  let frameId = null;
  let previousFrame = null;

  const canAnimate = () => !reducedMotion && !document.hidden && window.scrollY < sceneBottom;

  function stopAnimation() {
    if (frameId !== null) cancelAnimationFrame(frameId);
    frameId = null;
    previousFrame = null;
    onPointerOut();
  }

  function syncAnimation() {
    if (lifecycle.disposed || reducedMotion) return;
    if (canAnimate()) {
      if (frameId === null) frameId = requestAnimationFrame(tick);
    } else {
      stopAnimation();
      // A jump past the scene still needs to reveal the planner HUD.
      if (!document.hidden) choreography.settle();
    }
  }

  function fail(error) {
    lifecycle.dispose();
    if (onError) onError(error);
    else console.warn('[scene] 3D rendering stopped.', error);
  }

  /** rAF tick. Delta is clamped so a background tab never causes a jump. */
  function tick(timestamp) {
    frameId = null;
    if (lifecycle.disposed) return;
    try {
      if (canAnimate()) {
        const delta = previousFrame === null ? 0 : Math.min((timestamp - previousFrame) / 1000, 0.05);
        previousFrame = timestamp;
        elapsed += delta;
        renderFrame(elapsed, delta);
      }
      syncAnimation();
    } catch (error) {
      fail(error);
    }
  }

  function onResize() {
    if (lifecycle.disposed) return;
    try {
      layout();
      syncAnimation();
    } catch (error) {
      fail(error);
    }
  }

  lifecycle.addCleanup(stopAnimation);
  layout();
  if (typeof ResizeObserver === 'function') {
    const resizeObserver = new ResizeObserver(onResize);
    lifecycle.addCleanup(() => resizeObserver.disconnect());
    resizeObserver.observe(canvas);
    if (scrollTrack) resizeObserver.observe(scrollTrack);
  }
  window.addEventListener('resize', onResize);
  lifecycle.addCleanup(() => window.removeEventListener('resize', onResize));

  if (!reducedMotion) {
    camera.position.copy(choreography.state.position);
    camera.lookAt(choreography.state.target);
    renderer.compile(scene, camera);
    window.addEventListener('pointermove', onPointerMove, { passive: true });
    document.documentElement.addEventListener('pointerleave', onPointerOut);
    window.addEventListener('scene:flyby', onFlyby);
    window.addEventListener('scroll', syncAnimation, { passive: true });
    document.addEventListener('visibilitychange', syncAnimation);
    lifecycle.addCleanup(() => {
      window.removeEventListener('pointermove', onPointerMove);
      document.documentElement.removeEventListener('pointerleave', onPointerOut);
      window.removeEventListener('scene:flyby', onFlyby);
      window.removeEventListener('scroll', syncAnimation);
      document.removeEventListener('visibilitychange', syncAnimation);
    });
    if (canAnimate()) renderFrame(elapsed, 0);
    syncAnimation();
  }
}
