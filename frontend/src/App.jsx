import { lazy, Suspense, useEffect, useState, useSyncExternalStore } from 'react';
import Hud from './hud/Hud.jsx';
import NavActions from './features/NavActions.jsx';
import { bookingStore, loadMeta, startUrlSync } from './state/bookingStore.js';
import './features/features.css';

// Load only the selected workspace. Traveler views share a lazy 3D backdrop.
let homeModulePromise;
const loadHome = () => (homeModulePromise ??= import('./features/home/Home.jsx'));
const HomeSearch = lazy(() => loadHome().then((m) => ({ default: m.HomeSearch })));
const HomeSections = lazy(() => loadHome().then((m) => ({ default: m.HomeSections })));
const Sightseeing = lazy(() => import('./features/sightseeing/Sightseeing.jsx'));
const SceneCanvas = lazy(() => import('./scene/SceneCanvas.jsx'));
const RequestForm = lazy(() => import('./features/RequestForm.jsx'));
const PackagePanel = lazy(() => import('./features/PackagePanel.jsx'));
let prismModulePromise;
const loadPrismDemo = () => (prismModulePromise ??= import('./features/prism/PrismDemo.jsx'));
const PrismSearch = lazy(() => loadPrismDemo().then((m) => ({ default: m.PrismSearch })));
const PrismResults = lazy(() => loadPrismDemo().then((m) => ({ default: m.PrismResults })));

let operatorModulePromise;
const loadOperatorConsole = () => (operatorModulePromise ??= import('./features/prism/OperatorConsole.jsx'));
const OperatorHeader = lazy(() => loadOperatorConsole().then((m) => ({ default: m.OperatorHeader })));
const OperatorWorkspace = lazy(() => loadOperatorConsole().then((m) => ({ default: m.OperatorWorkspace })));

// Skip decorative Three.js downloads on slower connections or when the visitor
// has requested reduced data or motion.
function decorativeSceneAllowed() {
  if (typeof window === 'undefined') return false;
  const connection = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
  if (connection?.saveData) return false;
  if (['slow-2g', '2g', '3g'].includes(connection?.effectiveType)) return false;
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches) return false;
  return true;
}

// The flight-window entry plays when someone arrives at PRISM (or reloads). Moving between PRISM's own
// pages lands on the settled view, so the sequence is an arrival, not a toll on every click.
function arrivedFromPrism() {
  if (typeof window === 'undefined') return false;
  try {
    const [entry] = performance.getEntriesByType?.('navigation') ?? [];
    if (entry && entry.type !== 'navigate') return false;
    return Boolean(document.referrer) && new URL(document.referrer).origin === window.location.origin;
  } catch {
    return false;
  }
}

/** @returns {JSX.Element} */
function subscribeNavigation(listener) {
  // Package actions write history before updating the store; Back/Forward emits popstate.
  const unsubscribe = bookingStore.subscribe(listener);
  window.addEventListener('popstate', listener);
  return () => {
    unsubscribe();
    window.removeEventListener('popstate', listener);
  };
}

export default function App() {
  const search = useSyncExternalStore(subscribeNavigation, () => window.location.search);
  const params = new URLSearchParams(search);
  const prismDemo = (params.get('demo') === 'prism' || !!params.get('prism_itinerary')) && !params.get('package');
  const fullTrips = !prismDemo && (!!params.get('package') || params.get('view') === 'trips' || params.has('progress'));
  const view = params.get('view');
  const sightseeing = !fullTrips && !prismDemo && (view === 'sightseeing' || view === 'heritage');
  const home = !fullTrips && !prismDemo && !sightseeing;
  const operatorView = prismDemo && params.get('view') === 'operator';
  const [prismScene] = useState(decorativeSceneAllowed);
  // A saved trip or a request handed over by Clara opens straight at its content, without the flight intro.
  const [settled] = useState(() => arrivedFromPrism() || params.has('package') || params.has('ask'));
  const intro = (home || fullTrips) && !settled;
  const staticStage = operatorView || ((sightseeing || prismDemo || (home && settled)) && !prismScene);

  // Hotels and sightseeing paint the HUD first and mount the scene when idle.
  // Home and full trips mount it immediately for the flight-window sequence.
  const [sceneReady, setSceneReady] = useState(fullTrips || home);

  useEffect(() => {
    if (fullTrips) {
      loadMeta(); // departure cities + countries for the legacy form only
    }
    return startUrlSync(); // reopen ?package=<id> on load, refresh and back/forward
  }, [fullTrips]);

  useEffect(() => {
    if (staticStage) return undefined;
    if (fullTrips || home) {
      setSceneReady(true);
      return undefined;
    }
    if (sceneReady || !prismScene) return undefined;
    const markReady = () => setSceneReady(true);
    if (typeof window.requestIdleCallback === 'function') {
      const idleId = window.requestIdleCallback(markReady, { timeout: 1200 });
      return () => window.cancelIdleCallback?.(idleId);
    }
    const timerId = setTimeout(markReady, 1200);
    return () => clearTimeout(timerId);
  }, [staticStage, fullTrips, home, prismScene, sceneReady]);

  useEffect(() => {
    if (staticStage) {
      document.documentElement.dataset.stage = 'static';
    } else if (!intro) {
      document.documentElement.dataset.stage = 'hero';
    }
  }, [staticStage, intro]);

  const mode = home ? 'home' : sightseeing ? (view === 'heritage' ? 'heritage' : 'sightseeing') : operatorView ? 'operator' : prismDemo ? 'prism' : 'legacy';
  useEffect(() => {
    const titles = {
      home: 'Sightseeing, stays and holidays', sightseeing: 'Sightseeing', heritage: 'World Heritage',
      operator: 'Operator console', prism: 'Hotels & stays', legacy: 'Build my holiday',
    };
    document.title = `PRISM · ${titles[mode]}`;
  }, [mode]);

  return (
    <>
      {!staticStage && sceneReady && (
        <Suspense fallback={null}>
          <SceneCanvas startAtHero={!intro} />
        </Suspense>
      )}
      <Hud
        mode={mode}
        intro={intro}
        preferences={
          home ? (
            <Suspense fallback={null}><HomeSearch /></Suspense>
          ) : operatorView ? (
            <Suspense fallback={null}><OperatorHeader /></Suspense>
          ) : prismDemo ? (
            <Suspense fallback={<p className="results__muted" role="status">Loading hotels &amp; stays…</p>}><PrismSearch /></Suspense>
          ) : fullTrips ? (
            <Suspense fallback={null}><RequestForm /></Suspense>
          ) : null
        }
        packageModifier={
          home ? (
            <Suspense fallback={null}><HomeSections /></Suspense>
          ) : operatorView ? (
            <Suspense fallback={<p className="results__muted" role="status">Loading operator console…</p>}><OperatorWorkspace /></Suspense>
          ) : prismDemo ? (
            <Suspense fallback={null}><PrismResults /></Suspense>
          ) : fullTrips ? (
            <Suspense fallback={null}><PackagePanel /></Suspense>
          ) : null
        }
        navActions={<NavActions />}
      >
        {sightseeing && (
          <Suspense fallback={<p role="status">Loading attractions…</p>}><Sightseeing key={mode} /></Suspense>
        )}
      </Hud>
    </>
  );
}
