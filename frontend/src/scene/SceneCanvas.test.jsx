import { StrictMode } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import SceneCanvas from './SceneCanvas.jsx';
import { createScene } from './createScene.js';

vi.mock('./createScene.js', () => ({ createScene: vi.fn() }));
let frames;
let sequence;
let dispose;
beforeEach(() => {
  frames = new Map(); sequence = 0; dispose = vi.fn();
  createScene.mockReset().mockReturnValue({ dispose });
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })));
  vi.stubGlobal('requestAnimationFrame', vi.fn((callback) => { frames.set(++sequence, callback); return sequence; }));
  vi.stubGlobal('cancelAnimationFrame', vi.fn((id) => frames.delete(id)));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); delete document.documentElement.dataset.stage; });
function flush() { act(() => { const pending = [...frames.values()]; frames.clear(); pending.forEach((callback) => callback(0)); }); }

it('starts in cabin before painting and avoids constructing the scene twice under Strict Mode', () => {
  const mounted = render(<StrictMode><SceneCanvas /></StrictMode>);
  expect(document.documentElement.dataset.stage).toBe('cabin');
  expect(createScene).not.toHaveBeenCalled();
  flush();
  expect(createScene).toHaveBeenCalledTimes(1);
  mounted.unmount();
  expect(dispose).toHaveBeenCalledTimes(1);
});

it('reveals the normal planner when the GPU context is lost instead of leaving a broken intro', () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  const mounted = render(<SceneCanvas />);
  flush();
  const event = new Event('webglcontextlost', { cancelable: true });
  act(() => mounted.container.querySelector('canvas').dispatchEvent(event));
  expect(event.defaultPrevented).toBe(true);
  expect(document.documentElement.dataset.stage).toBe('static');
  expect(mounted.container.querySelector('canvas')).toBeNull();
  expect(dispose).toHaveBeenCalledTimes(1);
});

it('cancels deferred initialization on navigation and shows the hero immediately for reduced motion', () => {
  matchMedia.mockReturnValue({ matches: true });
  const mounted = render(<SceneCanvas />);
  expect(document.documentElement.dataset.stage).toBe('hero');
  mounted.unmount(); flush();
  expect(createScene).not.toHaveBeenCalled();
});

it('does not flash the cabin when the browser restores a scrolled page', () => {
  const track = document.createElement('div');
  track.setAttribute('data-scroll-track', '');
  track.getBoundingClientRect = () => ({ top: -1500, height: 2200 });
  document.body.append(track);
  render(<SceneCanvas />);
  expect(document.documentElement.dataset.stage).toBe('hero');
  track.remove();
});

it('cancels startup if the context is lost before its first frame', () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  const mounted = render(<SceneCanvas />);
  act(() => mounted.container.querySelector('canvas').dispatchEvent(new Event('webglcontextlost', { cancelable: true })));
  flush();
  expect(document.documentElement.dataset.stage).toBe('static');
  expect(createScene).not.toHaveBeenCalled();
});

it('updates the scene and HUD if the motion preference changes while mounted', () => {
  const preference = new EventTarget();
  preference.matches = false;
  matchMedia.mockReturnValue(preference);
  const track = document.createElement('div');
  track.dataset.scrollTrack = '';
  track.getBoundingClientRect = () => ({ top: -500, height: 2200 });
  document.body.append(track);
  render(<SceneCanvas />);
  expect(document.documentElement.dataset.stage).toBe('flight');
  flush();
  expect(createScene.mock.lastCall[1].reducedMotion).toBe(false);

  act(() => {
    preference.matches = true;
    preference.dispatchEvent(new Event('change'));
  });
  expect(document.documentElement.dataset.stage).toBe('hero');
  expect(dispose).toHaveBeenCalledTimes(1);
  flush();
  expect(createScene.mock.lastCall[1].reducedMotion).toBe(true);

  act(() => {
    preference.matches = false;
    preference.dispatchEvent(new Event('change'));
  });
  expect(document.documentElement.dataset.stage).toBe('flight');
  flush();
  expect(createScene.mock.lastCall[1].reducedMotion).toBe(false);
  track.remove();
});

it('keeps the static HUD available if disposal throws during context loss', () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  const preference = new EventTarget();
  preference.matches = false;
  matchMedia.mockReturnValue(preference);
  const { container } = render(<SceneCanvas />);
  flush();
  dispose.mockImplementationOnce(() => { throw new Error('Resource disposal failed'); });
  act(() => container.querySelector('canvas').dispatchEvent(new Event('webglcontextlost', { cancelable: true })));
  act(() => {
    preference.matches = true;
    preference.dispatchEvent(new Event('change'));
  });
  flush();
  expect(container.querySelector('canvas')).toBeNull();
  expect(document.documentElement.dataset.stage).toBe('static');
  expect(createScene).toHaveBeenCalledTimes(1);
  expect(dispose).toHaveBeenCalledTimes(1);
});

it('opens directly in hero stage above the fold when startAtHero is enabled for PRISM (Wave 3 B7)', () => {
  render(<SceneCanvas startAtHero />);
  expect(document.documentElement.dataset.stage).toBe('hero');
  flush();
  expect(createScene).toHaveBeenCalledTimes(1);
  expect(createScene.mock.lastCall[1].startAtHero).toBe(true);
  expect(createScene.mock.lastCall[1].reducedMotion).toBe(false);
});
