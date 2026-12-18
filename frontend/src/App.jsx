import { lazy, Suspense, useEffect, useState, useSyncExternalStore } from 'react';
import Hud from './hud/Hud.jsx';
import NavActions from './features/NavActions.jsx';
import { bookingStore, loadMeta, startUrlSync } from './state/bookingStore.js';
import './features/features.css';

// Wave 2 O2: Route-gated lazy chunks so `/` never downloads PRISM/Operator code,
// `/?demo=prism` never downloads legacy or operator panels, and `/?demo=prism&view=operator`
// renders directly at y=0 with 0 KB of Three.js loaded.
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
  const prismDemo = params.get('demo') === 'prism' && !params.get('package');
  const operatorView = prismDemo && params.get('view') === 'operator';
  const [prismScene] = useState(decorativeSceneAllowed);
  const staticStage = operatorView || (prismDemo && !prismScene);

  // The 3D scene starts false on PRISM (its first paint is the HUD) and mounts once the browser is idle.
  // Legacy `/` mounts it immediately, exactly as before.
  const [sceneReady, setSceneReady] = useState(() => !prismDemo);

  useEffect(() => {
    if (!prismDemo) {
      loadMeta(); // departure cities + countries for the legacy form only
    }
    return startUrlSync(); // reopen ?package=<id> on load, refresh and back/forward
  }, [operatorView, prismDemo]);

  useEffect(() => {
    if (!prismDemo) {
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
  }, [prismDemo, prismScene, sceneReady]);

  useEffect(() => {
    if (staticStage) {
      document.documentElement.dataset.stage = 'static';
    } else if (prismDemo) {
      document.documentElement.dataset.stage = 'hero';
    }
  }, [staticStage, prismDemo]);

  return (
    <>
      {!staticStage && sceneReady && (
        <Suspense fallback={null}>
          <SceneCanvas startAtHero={prismDemo} />
        </Suspense>
      )}
      <Hud
        mode={operatorView ? 'operator' : prismDemo ? 'prism' : 'legacy'}
        preferences={
          operatorView ? (
            <Suspense fallback={null}><OperatorHeader /></Suspense>
          ) : prismDemo ? (
            <Suspense fallback={<p className="results__muted" role="status">Loading PRISM planner…</p>}><PrismSearch /></Suspense>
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
        navActions={
          <NavActions modeToggle={
            prismDemo ? (
              <span className="prism-nav-modes">
                <a className="btn btn--small" href={operatorView ? '/?demo=prism' : '/?demo=prism&view=operator'}>
                  {operatorView ? 'Traveler planner' : 'Operator console'}
                </a>
                <a className="btn btn--small" href="/">
                  Full packages
                </a>
              </span>
            ) : null
          } />
        }
      />
    </>
  );
}
