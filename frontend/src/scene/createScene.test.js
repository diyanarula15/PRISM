import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createScene } from './createScene.js';

const renderer = vi.hoisted(() => ({
  compile: vi.fn(), dispose: vi.fn(), render: vi.fn(), setPixelRatio: vi.fn(), setSize: vi.fn(), shadowMap: {},
}));

vi.mock('three', async (importOriginal) => ({
  ...await importOriginal(),
  WebGLRenderer: function WebGLRenderer() { return renderer; },
}));

let frames;
let observer;
let canvas;
let track;
let hidden;
let scenes;

beforeEach(() => {
  vi.resetAllMocks();
  frames = new Map();
  scenes = [];
  let id = 0;
  vi.stubGlobal('requestAnimationFrame', (callback) => { frames.set(++id, callback); return id; });
  vi.stubGlobal('cancelAnimationFrame', (key) => frames.delete(key));
  vi.stubGlobal('innerWidth', 1000);
  vi.stubGlobal('innerHeight', 800);
  vi.stubGlobal('scrollY', 0);
  vi.stubGlobal('devicePixelRatio', 1);
  hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  const paint = () => {};
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    arc: paint, beginPath: paint, clearRect: paint, clip: paint, closePath: paint, fill: paint,
    createRadialGradient: () => ({ addColorStop: paint }),
    fillRect: paint, fillText: paint, lineTo: paint, moveTo: paint, restore: paint, roundRect: paint,
    save: paint, stroke: paint,
  });
  vi.stubGlobal('ResizeObserver', function ResizeObserver(callback) {
    observer = { notify: callback, observe: vi.fn(), disconnect: vi.fn() };
    return observer;
  });

  canvas = document.createElement('canvas');
  track = document.createElement('div');
  track.dataset.scrollTrack = '';
  Object.defineProperty(track, 'offsetHeight', { value: 2200 });
  track.getBoundingClientRect = () => ({ top: -window.scrollY, bottom: 2200 - window.scrollY, height: 2200 });
  document.body.append(canvas, track);
});

afterEach(() => {
  scenes.forEach((scene) => scene.dispose());
  canvas.remove();
  track.remove();
  delete document.documentElement.dataset.stage;
  vi.unstubAllGlobals();
});

function start(options) {
  const scene = createScene(canvas, options);
  scenes.push(scene);
  return scene;
}

function frame(timestamp) {
  const pending = [...frames.values()];
  frames.clear();
  pending.forEach((callback) => callback(timestamp));
}

it('releases the renderer, track listener and resize observer if startup fails after layout', () => {
  const viewport = vi.spyOn(window, 'removeEventListener');
  const failure = new Error('Shader setup failed');
  renderer.compile.mockImplementationOnce(() => { throw failure; });
  expect(() => start()).toThrow(failure);
  expect(renderer.dispose).toHaveBeenCalledTimes(1);
  expect(observer.disconnect).toHaveBeenCalledTimes(1);
  expect(viewport).toHaveBeenCalledWith('scroll', expect.any(Function));
  expect(frames.size).toBe(0);
});

it('reports a frame failure and stops scheduling new frames', () => {
  const onError = vi.fn();
  start({ onError });
  const failure = new Error('Render failed');
  renderer.render.mockImplementationOnce(() => { throw failure; });
  expect(() => frame(16)).not.toThrow();
  expect(onError).toHaveBeenCalledWith(failure);
  expect(renderer.dispose).toHaveBeenCalledTimes(1);
  expect(observer.disconnect).toHaveBeenCalledTimes(1);
  expect(frames.size).toBe(0);
});

it('releases remaining resources when a resource disposer throws', () => {
  const warning = vi.spyOn(console, 'warn').mockImplementation(() => {});
  const scene = start();
  const [world] = renderer.render.mock.lastCall;
  let mesh;
  world.traverse((object) => { if (!mesh && object.isMesh && !Array.isArray(object.material)) mesh = object; });
  const failure = new Error('Disposal failed');
  vi.spyOn(mesh.geometry, 'dispose').mockImplementationOnce(() => { throw failure; });
  const disposeMaterial = vi.spyOn(mesh.material, 'dispose');
  scene.dispose();
  scene.dispose();
  expect(warning).toHaveBeenCalledWith(expect.any(String), failure);
  expect(disposeMaterial).toHaveBeenCalledTimes(1);
  expect(renderer.dispose).toHaveBeenCalledTimes(1);
  expect(frames.size).toBe(0);
});

it('pauses the animation loop offscreen and in hidden tabs, and wakes when visible', () => {
  start();
  frame(16);
  expect(frames.size).toBe(1);

  window.scrollY = 2300;
  window.dispatchEvent(new Event('scroll'));
  expect(frames.size).toBe(0);
  expect(document.documentElement.dataset.stage).toBe('hero');

  hidden.mockReturnValue(true);
  document.dispatchEvent(new Event('visibilitychange'));
  window.scrollY = 0;
  window.dispatchEvent(new Event('scroll'));
  expect(frames.size).toBe(0);

  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event('visibilitychange'));
  expect(frames.size).toBe(1);
  const renders = renderer.render.mock.calls.length;
  frame(120_000);
  expect(renderer.render).toHaveBeenCalledTimes(renders + 1);
  expect(document.documentElement.dataset.stage).toBe('hero');
});

it('refreshes track geometry and pixel density independently of canvas dimension changes', () => {
  start();
  expect(observer.observe).toHaveBeenCalledWith(track);
  renderer.setPixelRatio.mockClear();
  observer.notify();
  expect(renderer.setPixelRatio).not.toHaveBeenCalled();

  window.devicePixelRatio = 1.25;
  window.dispatchEvent(new Event('resize'));
  expect(renderer.setPixelRatio).toHaveBeenCalledWith(1.25);
});

it('wakes after returning to the intro or when a layout change brings the intro into view', () => {
  start();
  window.scrollY = 2300;
  window.dispatchEvent(new Event('scroll'));
  expect(frames.size).toBe(0);

  track.getBoundingClientRect = () => ({ top: -window.scrollY, bottom: 3000 - window.scrollY, height: 3000 });
  observer.notify();
  expect(frames.size).toBe(1);
  window.scrollY = 3100;
  window.dispatchEvent(new Event('scroll'));
  expect(frames.size).toBe(0);
  window.scrollY = 0;
  window.dispatchEvent(new Event('scroll'));
  expect(frames.size).toBe(1);
});

it('draws a static hero on startup and on resize with reduced motion', () => {
  start({ reducedMotion: true });
  expect(document.documentElement.dataset.stage).toBe('hero');
  expect(renderer.render).toHaveBeenCalledTimes(1);
  expect(renderer.render.mock.lastCall[1].position.toArray()).toEqual([0, 1.2, 17]);
  expect(frames.size).toBe(0);

  window.innerWidth = 600;
  observer.notify();
  expect(renderer.render).toHaveBeenCalledTimes(2);
  expect(frames.size).toBe(0);
});
