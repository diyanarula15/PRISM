import { lazy, Suspense, useEffect, useState, useSyncExternalStore } from 'react';
import Hud from './hud/Hud.jsx';
import NavActions from './features/NavActions.jsx';
import { bookingStore, loadMeta, startUrlSync } from './state/bookingStore.js';
import './features/features.css';

// Load the selected workspace only. Sightseeing and operator tools need no 3D scene.
const Home = lazy(() => import('./features/home/Home.jsx'));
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

// The PRISM traveler page uses the 3D scene only as a decorative backdrop, so it skips the Three.js download
// entirely (static stage, as in the operator view) when the visitor asked for less data or less motion, or is
// on a slow connection. Everyone else gets it once the browser is idle.
function decorativeSceneAllowed() {
  if (typeof window === 'undefined') return false;
  const connection = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
  if (connection?.saveData) return false;
  if (['slow-2g', '2g', '3g'].includes(connection?.effectiveType)) return false;
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches) return false;
  return true;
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
  const staticStage = home || sightseeing || operatorView || (prismDemo && !prismScene);

  // The 3D scene starts false on PRISM (its first paint is the HUD) and mounts once the browser is idle.
  // Full trips mounts it immediately, exactly as before.
  const [sceneReady, setSceneReady] = useState(fullTrips);

  useEffect(() => {
    if (fullTrips) {
      loadMeta(); // departure cities + countries for the legacy form only
    }
    return startUrlSync(); // reopen ?package=<id> on load, refresh and back/forward
  }, [fullTrips]);

  useEffect(() => {
    if (staticStage) return undefined;
    if (fullTrips) {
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
  }, [staticStage, fullTrips, prismScene, sceneReady]);

  useEffect(() => {
    if (staticStage) {
      document.documentElement.dataset.stage = 'static';
    } else {
      document.documentElement.dataset.stage = 'hero';
    }
  }, [staticStage, prismDemo]);

  const mode = home ? 'home' : sightseeing ? (view === 'heritage' ? 'heritage' : 'sightseeing') : operatorView ? 'operator' : prismDemo ? 'prism' : 'legacy';
  useEffect(() => {
    const titles = {
      home: 'Sightseeing, stays and holiday packages', sightseeing: 'Sightseeing', heritage: 'World Heritage',
      operator: 'Partner console', prism: 'Hotels & stays', legacy: 'Holiday packages',
    };
    document.title = `BuildMyHoliday · ${titles[mode]}`;
  }, [mode]);

  if (home || sightseeing) {
    return (
      <Hud mode={mode} navActions={<NavActions compact showPackageId={false} />}>
        <Suspense fallback={<p className="site__loading" role="status">Loading…</p>}>
          {home ? <Home /> : <Sightseeing key={mode} />}
        </Suspense>
      </Hud>
    );
  }

  return (
    <>
      {!staticStage && sceneReady && (
        <Suspense fallback={null}>
          <SceneCanvas startAtHero />
        </Suspense>
      )}
      <Hud
        mode={mode}
        preferences={
          operatorView ? (
            <Suspense fallback={null}><OperatorHeader /></Suspense>
          ) : prismDemo ? (
            <Suspense fallback={<p className="results__muted" role="status">Loading hotels &amp; stays…</p>}><PrismSearch /></Suspense>
          ) : (
            <Suspense fallback={null}><RequestForm /></Suspense>
          )
        }
        packageModifier={
          operatorView ? (
            <Suspense fallback={<p className="results__muted" role="status">Loading operator console…</p>}><OperatorWorkspace /></Suspense>
          ) : prismDemo ? (
            <Suspense fallback={null}><PrismResults /></Suspense>
          ) : (
            <Suspense fallback={null}><PackagePanel /></Suspense>
          )
        }
        navActions={<NavActions compact showPackageId={fullTrips} />}
      />
    </>
  );
}
