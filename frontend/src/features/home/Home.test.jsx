import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { HomeSearch, HomeSections } from './Home.jsx';

vi.mock('../../services/prismApi.js', () => ({
  getPrismDestinations: () => Promise.resolve({
    destinations: [
      { name: 'Bali', city_or_region: 'Bali, Indonesia', counts: { canonical_experiences: 30, canonical_hotels: 26 } },
      { name: 'Dubai', city_or_region: 'Dubai, UAE', counts: { canonical_experiences: 30, canonical_hotels: 25 } },
      { name: 'World Heritage', city_or_region: '', counts: { canonical_experiences: 1247, canonical_hotels: 0 } },
    ],
    sightseeing_destinations: [
      ...['Dubai', 'Paris', 'Orlando'].map((name) => ({
        name, snapshot_dates: ['2026-11-06', '2027-01-30'], recordings: 345,
        counts: { canonical_experiences: 88, canonical_hotels: 0 }, image: `https://example.org/${name}.jpg`,
      })),
      { name: 'Bali', city_or_region: 'Bali, Indonesia', counts: { canonical_experiences: 30, canonical_hotels: 26 } },
    ],
  }),
}));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('offers every product from one search panel and changes its fields with the tab', async () => {
  render(<HomeSearch />);
  expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Sightseeing', 'Hotels & stays', 'Build my holiday', 'World Heritage']);
  expect((await screen.findByLabelText('Destination')).value).toBe('Dubai');
  expect(screen.getByLabelText('Attraction or activity')).toBeTruthy();

  fireEvent.click(screen.getByRole('tab', { name: 'Hotels & stays' }));
  expect(screen.queryByLabelText('Attraction or activity')).toBeNull();
  expect(screen.getByRole('button', { name: /Find stays/ })).toBeTruthy();

  fireEvent.click(screen.getByRole('tab', { name: 'Build my holiday' }));
  expect(screen.queryByLabelText('Destination')).toBeNull();
  expect(screen.getByRole('button', { name: /Start planning/ })).toBeTruthy();
});

it('keeps supplier cities separate from stays and passes the chosen city or World Heritage to Clara', async () => {
  const navigate = vi.fn();
  render(<HomeSearch navigate={navigate} />);
  await screen.findByRole('option', { name: 'Paris' });
  fireEvent.change(screen.getByLabelText('Destination'), { target: { value: 'Paris' } });
  expect(screen.getByLabelText('Attraction or activity').placeholder).toMatch(/Louvre/);
  fireEvent.change(screen.getByLabelText('Ask Clara for sightseeing'), { target: { value: 'Louvre' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask Clara' }));
  expect(navigate).toHaveBeenCalledWith('/?view=sightseeing', { destination: 'Paris', ask: 'Louvre' });
  fireEvent.click(screen.getByRole('tab', { name: 'Hotels & stays' }));
  expect(screen.getAllByRole('option').map((opt) => opt.value)).toEqual(['Bali', 'Dubai']);
  fireEvent.click(screen.getByRole('tab', { name: 'World Heritage' }));
  fireEvent.change(screen.getByLabelText('Ask Clara for sightseeing'), { target: { value: 'Taj Mahal' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask Clara' }));
  expect(navigate).toHaveBeenCalledWith('/?view=heritage', { destination: 'World Heritage', ask: 'Taj Mahal' });
});

it('starts recognition on tap, hands off speech once and retains typing on denied access', async () => {
  const navigate = vi.fn();
  let recognition;
  vi.stubGlobal('SpeechRecognition', class {
    start() { recognition = this; this.onstart(); }
    stop() { this.onend(); }
    abort() {}
  });
  render(<HomeSearch navigate={navigate} />);
  await screen.findByRole('option', { name: 'Orlando' });
  fireEvent.change(screen.getByLabelText('Destination'), { target: { value: 'Orlando' } });
  expect(recognition).toBeUndefined();
  fireEvent.click(screen.getByRole('button', { name: 'Ask Clara' }));
  act(() => recognition.onresult({ results: [{ isFinal: true, 0: { transcript: 'Kennedy Space Center' } }] }));
  fireEvent.click(screen.getByRole('button', { name: 'Stop voice input' }));
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(navigate).toHaveBeenCalledWith('/?view=sightseeing', { destination: 'Orlando', ask: 'Kennedy Space Center', voice: '1' });
  fireEvent.click(screen.getByRole('button', { name: 'Speak to Clara' }));
  act(() => recognition.onerror({ error: 'not-allowed' }));
  expect(screen.getByRole('alert').textContent).toMatch(/blocked/);
  expect(document.activeElement).toBe(screen.getByLabelText('Ask Clara for sightseeing'));
  fireEvent.change(document.activeElement, { target: { value: 'ICON Park' } });
  expect(screen.queryByRole('alert')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Ask Clara' }));
  expect(navigate).toHaveBeenLastCalledWith('/?view=sightseeing', { destination: 'Orlando', ask: 'ICON Park' });
});

it('lists the city catalogues, keeps World Heritage as its own collection and links each onward', async () => {
  const { container } = render(<HomeSections />);
  const link = await screen.findByRole('link', { name: /26 stays/ });
  expect(link.getAttribute('href')).toBe('/?demo=prism&destination=Bali');
  expect(screen.getByRole('link', { name: /Browse 1,247 World Heritage sites/ }).getAttribute('href')).toBe('/?view=heritage');
  expect(screen.queryByRole('heading', { name: 'World Heritage', level: 3 })).toBeNull();
  expect(screen.getAllByRole('listitem').map((row) => row.querySelector('strong').textContent)).toEqual(['Sightseeing', 'Hotels & stays', 'Build my holiday', 'World Heritage']);
  expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual(['Dubai', 'Paris', 'Orlando', 'Bali']);
  expect(screen.getByRole('button', { name: /Kennedy Space Center in Orlando/ })).toBeTruthy();
  const image = container.querySelector('img');
  expect(image.getAttribute('loading')).toBe('lazy');
  expect(image.getAttribute('referrerpolicy')).toBe('no-referrer');
  fireEvent.error(image);
  expect(container.querySelector('.home-city__art svg')).toBeTruthy();
});
