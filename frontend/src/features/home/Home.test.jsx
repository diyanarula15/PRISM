import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { HomeSearch, HomeSections } from './Home.jsx';

vi.mock('../../services/prismApi.js', () => ({
  getPrismDestinations: () => Promise.resolve({
    destinations: [
      { name: 'Bali', city_or_region: 'Bali, Indonesia', counts: { canonical_experiences: 30, canonical_hotels: 26 } },
      { name: 'Dubai', city_or_region: 'Dubai, UAE', counts: { canonical_experiences: 30, canonical_hotels: 25 } },
      { name: 'World Heritage', city_or_region: '', counts: { canonical_experiences: 1247, canonical_hotels: 0 } },
    ],
  }),
}));

afterEach(cleanup);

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

it('lists the city catalogues, keeps World Heritage as its own collection and links each onward', async () => {
  render(<HomeSections />);
  const link = await screen.findByRole('link', { name: /26 stays/ });
  expect(link.getAttribute('href')).toBe('/?demo=prism&destination=Bali');
  expect(screen.getByRole('link', { name: /Browse 1,247 World Heritage sites/ }).getAttribute('href')).toBe('/?view=heritage');
  expect(screen.queryByRole('heading', { name: 'World Heritage', level: 3 })).toBeNull();
  expect(screen.getAllByRole('listitem').map((row) => row.querySelector('strong').textContent)).toEqual(['Sightseeing', 'Hotels & stays', 'Build my holiday', 'World Heritage']);
});
