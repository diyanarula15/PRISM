import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { bookingStore } from './state/bookingStore.js';
import App from './App.jsx';

vi.mock('./scene/SceneCanvas.jsx', () => ({
  default: ({ startAtHero }) => <div data-testid="scene-canvas" data-start-at-hero={String(Boolean(startAtHero))} />,
}));
vi.mock('./hud/Hud.jsx', () => ({
  default: ({ mode, preferences, packageModifier, navActions, children }) => (
    <div data-testid="hud" data-mode={mode}>{navActions}{children}{preferences}{packageModifier}</div>
  ),
}));
vi.mock('./features/home/Home.jsx', () => ({ HomeSearch: () => <div>Home search</div>, HomeSections: () => <div>Home sections</div> }));
vi.mock('./features/sightseeing/Sightseeing.jsx', () => ({ default: () => <div>Attraction grid</div> }));
vi.mock('./features/RequestForm.jsx', () => ({ default: () => <div>Original request</div> }));
vi.mock('./features/PackagePanel.jsx', () => ({ default: () => <div>Original package</div> }));
vi.mock('./features/NavActions.jsx', () => ({ default: ({ modeToggle }) => <div data-testid="nav-actions">{modeToggle}</div> }));
vi.mock('./features/prism/PrismDemo.jsx', () => ({ PrismSearch: () => <div>PRISM search</div>, PrismResults: () => null }));
vi.mock('./features/prism/OperatorConsole.jsx', () => ({
  OperatorHeader: () => <div>Operator header</div>,
  OperatorWorkspace: () => <div>Operator workspace</div>,
}));
vi.mock('./state/bookingStore.js', async () => {
  const { createStore } = await import('./state/store.js');
  return { bookingStore: createStore({}), loadMeta: vi.fn(), startUrlSync: () => () => {} };
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
  delete document.documentElement.dataset.stage;
});

it('switches to a reopened legacy package and follows Back to PRISM', async () => {
  window.history.replaceState(null, '', '/?demo=prism');
  render(<App />);
  expect(await screen.findByText('PRISM search')).toBeTruthy();
  expect(await screen.findByTestId('scene-canvas', {}, { timeout: 2000 })).toBeTruthy();
  act(() => {
    window.history.pushState(null, '', '/?package=existing');
    bookingStore.setState({});
  });
  expect(await screen.findByText('Original package')).toBeTruthy();
  act(() => {
    window.history.replaceState(null, '', '/?demo=prism');
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  expect(await screen.findByText('PRISM search')).toBeTruthy();
});

it('shows a linked package even when a shared URL also contains the demo marker', async () => {
  window.history.replaceState(null, '', '/?demo=prism&package=existing');
  render(<App />);
  expect(await screen.findByText('Original package')).toBeTruthy();
});

it('renders Operator Console directly in operator mode without mounting SceneCanvas (Three.js)', async () => {
  window.history.replaceState(null, '', '/?demo=prism&view=operator');
  render(<App />);
  expect(await screen.findByText('Operator header')).toBeTruthy();
  expect(await screen.findByText('Operator workspace')).toBeTruthy();
  expect(screen.queryByTestId('scene-canvas')).toBeNull();
  expect(screen.getByTestId('hud').dataset.mode).toBe('operator');
  expect(document.documentElement.dataset.stage).toBe('static');
});

it('opens PRISM traveler mode immediately in settled hero stage above the fold (Wave 3 B7)', async () => {
  window.history.replaceState(null, '', '/?demo=prism');
  render(<App />);
  expect(await screen.findByText('PRISM search')).toBeTruthy();
  expect(screen.getByTestId('hud').dataset.mode).toBe('prism');
  expect((await screen.findByTestId('scene-canvas', {}, { timeout: 2000 })).dataset.startAtHero).toBe('true');
  expect(document.documentElement.dataset.stage).toBe('hero');
});

it('skips the decorative 3D scene on PRISM for reduced-motion visitors and uses the static stage', async () => {
  const original = window.matchMedia;
  window.matchMedia = (query) => ({ matches: query.includes('reduce'), media: query, addEventListener() {}, removeEventListener() {} });
  try {
    window.history.replaceState(null, '', '/?demo=prism');
    render(<App />);
    expect(await screen.findByText('PRISM search')).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 1400));
    expect(screen.queryByTestId('scene-canvas')).toBeNull();
    expect(document.documentElement.dataset.stage).toBe('static');
  } finally {
    window.matchMedia = original;
  }
});

it('opens on the home page through the flight-window entry, with the search panel and no product loaded', async () => {
  render(<App />);
  expect(await screen.findByText('Home search')).toBeTruthy();
  expect(await screen.findByText('Home sections')).toBeTruthy();
  expect(screen.getByTestId('hud').dataset.mode).toBe('home');
  expect(screen.queryByText('Attraction grid')).toBeNull();
  expect((await screen.findByTestId('scene-canvas')).dataset.startAtHero).toBe('false');
  expect(document.title).toBe('PRISM · Sightseeing, stays and holidays');
});

it.each([['sightseeing', 'sightseeing'], ['heritage', 'heritage']])('opens %s on its own link', async (view, mode) => {
  window.history.replaceState(null, '', `/?view=${view}`);
  render(<App />);
  expect(await screen.findByText('Attraction grid')).toBeTruthy();
  expect(screen.getByTestId('hud').dataset.mode).toBe(mode);
  expect((await screen.findByTestId('scene-canvas', {}, { timeout: 2000 })).dataset.startAtHero).toBe('true');
});

it('keeps the original animated holiday builder on its own link', async () => {
  window.history.replaceState(null, '', '/?view=trips');
  render(<App />);
  expect(await screen.findByText('Original request')).toBeTruthy();
  expect((await screen.findByTestId('scene-canvas')).dataset.startAtHero).toBe('false');
});
