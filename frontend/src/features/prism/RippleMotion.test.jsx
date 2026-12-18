// @vitest-environment jsdom

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AnimatedMetric, RippleImpact, RippleWave } from './RippleMotion.jsx';

const origin = { x: 75, y: 186 };
const string = (value) => String(value);

function setUpFrames() {
  vi.spyOn(window.performance, 'now').mockReturnValue(0);
  let nextId = 0;
  const pending = new Map();
  const request = vi.fn((callback) => {
    const id = ++nextId;
    pending.set(id, callback);
    return id;
  });
  const cancel = vi.fn((id) => pending.delete(id));
  vi.stubGlobal('requestAnimationFrame', request);
  vi.stubGlobal('cancelAnimationFrame', cancel);

  function tick(time) {
    const callbacks = [...pending.values()];
    pending.clear();
    act(() => callbacks.forEach((callback) => callback(time)));
  }

  return { request, cancel, pending, tick };
}

function setUpMotionPreference(matches) {
  const target = new EventTarget();
  target.matches = matches;
  vi.stubGlobal('matchMedia', () => target);
  return (reduced) => act(() => {
    target.matches = reduced;
    target.dispatchEvent(new Event('change'));
  });
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('AnimatedMetric', () => {
  it('honors the delay, interpolates, and sends the exact backend value to the formatter', () => {
    const { tick, pending } = setUpFrames();
    const format = vi.fn(string);
    render(<AnimatedMetric from={89.23} to={94.137} format={format} runId={1} delay={120} />);
    expect(screen.getByText('89.23').tagName).toBe('SPAN');

    tick(10);
    tick(120);
    expect(screen.getByText('89.23')).toBeTruthy();
    tick(350);
    expect(format.mock.lastCall[0]).toBeGreaterThan(89.23);
    expect(format.mock.lastCall[0]).toBeLessThan(94.137);
    tick(1000);
    expect(screen.getByText('94.137')).toBeTruthy();
    expect(format.mock.lastCall).toEqual([94.137]);
    expect(pending.size).toBe(0);
  });

  it('cancels superseded frames and starts the new run from its own baseline', () => {
    const { tick, pending, cancel } = setUpFrames();
    const { rerender, unmount } = render(<AnimatedMetric from={10} to={20} format={string} runId={1} />);
    tick(0);
    tick(200);
    const [[oldId, stale]] = pending;

    rerender(<AnimatedMetric from={40} to={30} format={string} runId={2} />);
    expect(cancel).toHaveBeenCalledWith(oldId);
    expect(screen.getByText('40')).toBeTruthy();
    act(() => stale(1000));
    expect(screen.queryByText('20')).toBeNull();
    expect(pending.size).toBe(1);
    unmount();
    expect(pending.size).toBe(0);
  });

  it('settles on the first frame if the animation deadline passed in the background', () => {
    const { tick, pending } = setUpFrames();
    render(<AnimatedMetric from={10} to={20} format={string} runId={1} delay={120} />);
    tick(2000);
    expect(screen.getByText('20')).toBeTruthy();
    expect(pending.size).toBe(0);
  });

  it('uses actual availability and skips frames for static values', () => {
    const { request } = setUpFrames();
    const { rerender } = render(<AnimatedMetric from={null} to={0} format={string} runId={1} />);
    expect(screen.getByText('0')).toBeTruthy();
    rerender(<AnimatedMetric from={20} to={null} format={string} runId={2} />);
    expect(screen.getByText('Not provided')).toBeTruthy();
    rerender(<AnimatedMetric from={10} to={20} format={string} runId={3} animate={false} />);
    expect(screen.getByText('20')).toBeTruthy();
    expect(request).not.toHaveBeenCalled();
  });
});

describe('RippleWave', () => {
  it('places a noninteractive overlay at the actual origin and removes it on completion', () => {
    vi.useFakeTimers();
    const { container } = render(<RippleWave origin={origin} runId={1} />);
    const overlay = document.body.querySelector('.prism-ripple-wave');
    const center = overlay.firstElementChild;
    expect(container.contains(overlay)).toBe(false);
    expect(overlay.getAttribute('aria-hidden')).toBe('true');
    expect(overlay.style.pointerEvents).toBe('none');
    expect(overlay.querySelector('button, a, input, [tabindex]')).toBeNull();
    expect(center.style.left).toBe('75px');
    expect(center.style.top).toBe('186px');
    expect(center.children).toHaveLength(3);
    act(() => vi.advanceTimersByTime(1200));
    expect(document.body.querySelector('.prism-ripple-wave')).toBeNull();
  });

  it('removes running motion when reduced motion is enabled', () => {
    const changePreference = setUpMotionPreference(false);
    const { pending, request } = setUpFrames();
    const { rerender } = render(<>
      <RippleWave origin={origin} runId={1} />
      <AnimatedMetric from={10} to={20} format={string} runId={1} />
    </>);
    expect(document.body.querySelector('.prism-ripple-wave')).toBeTruthy();
    expect(pending.size).toBe(1);

    changePreference(true);
    expect(document.body.querySelector('.prism-ripple-wave')).toBeNull();
    expect(screen.getByText('20')).toBeTruthy();
    expect(pending.size).toBe(0);
    request.mockClear();
    rerender(<>
      <RippleWave origin={origin} runId={2} />
      <AnimatedMetric from={20} to={30} format={string} runId={2} />
    </>);
    expect(document.body.querySelector('.prism-ripple-wave')).toBeNull();
    expect(screen.getByText('30')).toBeTruthy();
    expect(request).not.toHaveBeenCalled();
  });

  it('keeps an interrupted run settled if the preference changes again', () => {
    const changePreference = setUpMotionPreference(false);
    const { pending, tick } = setUpFrames();
    const motion = (runId) => <>
      <RippleWave origin={origin} runId={runId} />
      <AnimatedMetric from={10} to={20} format={string} runId={runId} />
    </>;
    const { rerender } = render(motion(1));
    tick(0);
    tick(100);

    changePreference(true);
    changePreference(false);
    expect(screen.getByText('20')).toBeTruthy();
    expect(document.body.querySelector('.prism-ripple-wave')).toBeNull();
    expect(pending.size).toBe(0);

    rerender(motion(2));
    expect(screen.getByText('10')).toBeTruthy();
    expect(document.body.querySelector('.prism-ripple-wave')).toBeTruthy();
    expect(pending.size).toBe(1);
  });
});

describe('RippleImpact', () => {
  it('starts a feasible impact from the selected origin and settles on the verified totals', () => {
    const { tick, pending } = setUpFrames();
    const changes = {
      affectedCount: 1,
      summary: 'Trip total drops by ₹1,080.',
      metrics: {
        total: { previousValue: 14900, nextValue: 13820, delta: -1080, direction: 'decrease', severity: 'positive' },
      },
    };
    render(<RippleImpact before={{ feasible: true }} after={{ feasible: true }} changes={changes} origin={origin} runId={1} />);

    const impact = within(screen.getByRole('region', { name: 'Trip impact' }));
    expect(impact.getByText('1 part affected')).toBeTruthy();
    expect(impact.getAllByText('₹14,900')).toHaveLength(2);
    expect(document.body.querySelector('.prism-ripple-wave__origin').style.left).toBe('75px');
    tick(0);
    tick(1200);
    expect(impact.getByText('₹14,900')).toBeTruthy();
    expect(impact.getByText('₹13,820')).toBeTruthy();
    expect(impact.getByText('-₹1,080')).toBeTruthy();
    expect(impact.getByText('Lower cost')).toBeTruthy();
    expect(pending.size).toBe(0);
  });

  it('shows only changed tiles, explains direction in context, and preserves backend conflicts', () => {
    const { request } = setUpFrames();
    const changes = {
      affectedCount: 3,
      summary: 'The updated plan has conflicts · Travel falls by 5m.',
      metrics: {
        travel_minutes: { previousValue: 30, nextValue: 25, delta: -5, direction: 'decrease', severity: 'positive' },
        total: { previousValue: 15000, nextValue: null, direction: 'changed', severity: 'warning' },
      },
    };
    render(<RippleImpact
      before={{ feasible: true }}
      after={{ feasible: false, violations: ['The requested tour conflicts with the schedule.'] }}
      changes={changes}
      origin={origin}
      runId={1}
    />);

    const impact = within(screen.getByRole('region', { name: 'Trip impact' }));
    expect(impact.getByRole('status').textContent).toContain('3 parts affected');
    expect(impact.getByText(changes.summary)).toBeTruthy();
    expect(impact.getByText('Shorter travel')).toBeTruthy();
    expect(impact.getByText('30m')).toBeTruthy();
    expect(impact.getByText('25m')).toBeTruthy();
    expect(impact.getByText('−5m')).toBeTruthy();
    expect(impact.getAllByText('Not provided')).toHaveLength(2);
    expect(impact.queryByText('Accommodation')).toBeNull();
    expect(impact.getByText('The proposed trip is infeasible.')).toBeTruthy();
    expect(impact.getByText('The requested tour conflicts with the schedule.')).toBeTruthy();
    expect(document.body.querySelector('.prism-ripple-wave')).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it('shows the no-change summary without counters, rings, or metric tiles', () => {
    const { request } = setUpFrames();
    render(<RippleImpact
      before={{ feasible: true }}
      after={{ feasible: true }}
      changes={{ affectedCount: 0, summary: 'No itinerary changes.', metrics: {} }}
      origin={origin}
      runId={1}
    />);
    expect(screen.getByText('No itinerary changes.')).toBeTruthy();
    expect(screen.queryByRole('list')).toBeNull();
    expect(document.body.querySelector('.prism-ripple-wave')).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });
});
