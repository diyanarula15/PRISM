import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createChoreography } from './choreography.js';
import { CAMERA_KEYFRAMES, STAGES } from './config.js';

let track;
let trackTop;
let trackHeight;
const controllers = [];

function create(options) {
  const controller = createChoreography(options);
  controllers.push(controller);
  return controller;
}

function scrollTo(progress) {
  window.scrollY = trackTop + progress * (trackHeight - window.innerHeight);
  window.dispatchEvent(new Event('scroll'));
}

function settle(controller) {
  for (let frame = 0; frame < 80; frame++) controller.update(0.05);
}

function pinnedAt(progress) {
  window.history.replaceState(null, '', `/?progress=${progress}`);
  return create();
}

beforeEach(() => {
  vi.stubGlobal('innerHeight', 1000);
  vi.stubGlobal('innerWidth', 1500);
  vi.stubGlobal('scrollY', 0);
  trackTop = 0;
  trackHeight = 2800;
  window.history.replaceState(null, '', '/');
  track = document.createElement('div');
  track.dataset.scrollTrack = '';
  document.body.append(track);
  vi.spyOn(track, 'getBoundingClientRect').mockImplementation(() => ({
    top: trackTop - window.scrollY,
    height: trackHeight,
  }));
});

afterEach(() => {
  controllers.splice(0).forEach((controller) => controller.dispose());
  delete document.documentElement.dataset.stage;
  track.remove();
  vi.unstubAllGlobals();
});

describe('opening choreography', () => {
  it('initializes the camera and replaces a stale HUD stage before the first update', () => {
    document.documentElement.dataset.stage = 'hero';
    const { state } = create();

    expect(state.progress).toBe(0);
    expect(state.position.toArray()).toEqual(CAMERA_KEYFRAMES[0].position);
    expect(state.stage).toBe('cabin');
    expect(document.documentElement.dataset.stage).toBe('cabin');
  });

  it('starts at restored scroll progress and clears stale fallback styling before measurement', () => {
    scrollTo(0.4);
    document.documentElement.dataset.stage = 'static';
    track.getBoundingClientRect.mockImplementation(() => ({
      top: -window.scrollY,
      height: document.documentElement.dataset.stage === 'static' ? window.innerHeight : trackHeight,
    }));

    const controller = create();
    expect(controller.state.progress).toBeCloseTo(0.4);
    expect(controller.state.stage).toBe('flight');
    expect(document.documentElement.dataset.stage).toBe('flight');
  });

  it('reads track geometry during layout and uses scroll events between layouts', () => {
    trackTop = 120;
    scrollTo(0.5);
    const controller = create();
    expect(controller.state.progress).toBe(0.5);

    scrollTo(1);
    settle(controller);
    expect(controller.state.progress).toBe(1);
    expect(track.getBoundingClientRect).toHaveBeenCalledTimes(1);

    trackHeight = 4600;
    controller.setAspect(window.innerWidth / window.innerHeight);
    expect(controller.state.progress).toBe(1);
    settle(controller);
    expect(controller.state.progress).toBe(0.5);
    expect(track.getBoundingClientRect).toHaveBeenCalledTimes(2);

    controller.dispose();
    scrollTo(0);
    settle(controller);
    expect(controller.state.progress).toBe(0.5);
  });

  it.each([
    [STAGES.cabin.end, 'cabin', 'flight'],
    [STAGES.hero.start, 'flight', 'hero'],
  ])('keeps the HUD steady near progress %s and updates on a deliberate reversal', (boundary, before, after) => {
    scrollTo(boundary - 0.01);
    const controller = create();
    expect(controller.state.stage).toBe(before);

    scrollTo(boundary + 0.001);
    settle(controller);
    expect(controller.state.stage).toBe(after);
    scrollTo(boundary - 0.001);
    settle(controller);
    expect(controller.state.progress).toBeCloseTo(boundary - 0.001, 6);
    expect(document.documentElement.dataset.stage).toBe(after);

    scrollTo(boundary - 0.01);
    settle(controller);
    expect(document.documentElement.dataset.stage).toBe(before);
  });

  it('limits motion after long frame gaps and can ease back to the start', () => {
    const controller = create();
    scrollTo(1);
    const afterGap = controller.update(10).progress;
    expect(afterGap).toBeGreaterThan(0);
    expect(afterGap).toBeLessThan(STAGES.hero.start);
    expect(controller.update(-1).progress).toBe(afterGap);
    expect(controller.update(NaN).progress).toBe(afterGap);

    scrollTo(0);
    expect(controller.update(1 / 60).progress).toBeLessThan(afterGap);
    settle(controller);
    expect(controller.state.progress).toBe(0);
    expect(controller.state.stage).toBe('cabin');
  });

  it('keeps exact keyframes and continuous camera velocity across their different timings', () => {
    const step = 0.000001;
    for (const keyframe of CAMERA_KEYFRAMES.slice(1, -1)) {
      const before = pinnedAt(keyframe.at - step).state;
      const center = pinnedAt(keyframe.at).state;
      const after = pinnedAt(keyframe.at + step).state;
      for (const property of ['position', 'target']) {
        expect(center[property].toArray()).toEqual(keyframe[property]);
        const incoming = center[property].clone().sub(before[property]).divideScalar(step);
        const outgoing = after[property].clone().sub(center[property]).divideScalar(step);
        expect(incoming.distanceTo(outgoing)).toBeLessThan(0.01);
      }
    }

    const heroTarget = pinnedAt(1).state.target;
    for (const progress of [0.65, 0.75, 0.85, 0.95]) {
      expect(pinnedAt(progress).state.target.distanceTo(heroTarget)).toBeLessThan(0.000001);
    }
  });

  it('blends cabin framing across square viewports', () => {
    const controller = pinnedAt(0.05);
    controller.setAspect(0.99999);
    const before = controller.update(0).position.clone();
    controller.setAspect(1.00001);
    expect(controller.update(0).position.distanceTo(before)).toBeLessThan(0.001);
  });

  it('shows the static hero with reduced motion without measuring the track', () => {
    const controller = create({ reducedMotion: true });
    scrollTo(0.1);
    expect(controller.update(1).progress).toBe(1);
    expect(controller.state.position.toArray()).toEqual(CAMERA_KEYFRAMES.at(-1).position);
    expect(document.documentElement.dataset.stage).toBe('hero');
    expect(track.getBoundingClientRect).not.toHaveBeenCalled();
  });
});
