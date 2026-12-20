import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { bookingStore, commitClaraPackageResponse, startNewSearch } from '../state/bookingStore.js';
import { useStore } from '../state/store.js';
import DayTimeline from './DayTimeline.jsx';
import ItineraryRipple from './ItineraryRipple.jsx';

const visit = (id) => ({ kind: 'ATTRACTION', type: 'ATTRACTION', item_id: id, catalog_id: id, name: id, start: '2027-04-02T10:00', end: '2027-04-02T11:00', price_inr: 100 });
const pkg = (...ids) => ({
  id: 'p', status: 'PLANNED', version: ids.length, total_inr: ids.length * 100,
  days: [{ date: '2027-04-02', day_number: 2, day_type: 'FULL_DAY', city: 'Tokyo', overnight: null, events: ids.map(visit) }],
});
const row = (id) => document.querySelector(`[data-item-id="${id}"]`);

function Page() {
  const { days } = useStore(bookingStore, (state) => state.result.response.package);
  return <div id="holiday"><DayTimeline days={days} /><ItineraryRipple /></div>;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame', 'performance'] });
  globalThis.CSS ??= {};
  CSS.escape ??= (value) => value;
  const response = { status: 'FOUND', package: pkg('a') };
  bookingStore.setState({ result: { status: 'FOUND', packageId: 'p', response, error: null, focus: 0 } });
});

afterEach(() => {
  cleanup();
  startNewSearch();
  vi.useRealTimers();
});

describe('ItineraryRipple', () => {
  it('sends a wave from an added attraction, lights only that row, then clears', () => {
    render(<Page />);
    act(() => commitClaraPackageResponse({ status: 'FOUND', package: pkg('a', 'b') }, 'Added b'));
    act(() => vi.advanceTimersByTime(1500));

    expect(document.querySelector('.prism-ripple-wave')).toBeTruthy();
    expect(row('b').className).toContain('is-rippling');
    expect(row('a').className).not.toContain('is-rippling');

    act(() => vi.advanceTimersByTime(5000));
    expect(document.querySelector('.prism-ripple-wave')).toBeNull();
    expect(row('b').className).not.toContain('is-rippling');
  });

  it('starts the wave at the changed row even when another scroll leaves it off screen', () => {
    render(<Page />);
    let top = -900;
    const rect = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(() => ({ left: 0, top, width: 400, height: 100 }));
    Element.prototype.scrollIntoView = vi.fn(({ behavior }) => { if (behavior === 'instant') top = 200; });
    act(() => commitClaraPackageResponse({ status: 'FOUND', package: pkg('a', 'b') }, 'Added b'));
    act(() => vi.advanceTimersByTime(500));
    expect(document.querySelector('.prism-ripple-wave')).toBeNull(); // still waiting for the row

    act(() => vi.advanceTimersByTime(2500));
    expect(document.querySelector('.prism-ripple-wave__origin').style.top).toBe('250px');
    rect.mockRestore();
    delete Element.prototype.scrollIntoView;
  });

  it('stays still when a trip is only opened', () => {
    render(<Page />);
    act(() => vi.advanceTimersByTime(2000));
    expect(document.querySelector('.prism-ripple-wave')).toBeNull();
    expect(screen.getByText('a')).toBeTruthy();
  });
});
