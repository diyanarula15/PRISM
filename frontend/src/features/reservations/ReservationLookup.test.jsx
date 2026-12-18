import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { exportReservation, getReservation } from '../../services/reservationsApi.js';
import ReservationLookup from './ReservationLookup.jsx';

vi.mock('../../services/reservationsApi.js', () => ({ exportReservation: vi.fn(), getReservation: vi.fn() }));

afterEach(cleanup);

it('keeps export errors with the lookup that started the download', async () => {
  let failExport;
  exportReservation.mockImplementationOnce(() => new Promise((_resolve, reject) => { failExport = reject; }));
  getReservation.mockImplementation(async (reference) => ({
    reference, status: 'BOOKED', trip: { country: reference === '1234567890' ? 'Japan' : 'France' },
  }));
  const user = userEvent.setup();
  render(<ReservationLookup initialReference="1234567890" onClose={() => {}} />);

  await user.click(screen.getByRole('button', { name: 'Find booking' }));
  await screen.findByRole('heading', { name: 'Trip to Japan' });
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));
  expect(exportReservation).toHaveBeenCalledWith('1234567890');

  const input = screen.getByRole('textbox', { name: 'Reservation reference' });
  await user.clear(input);
  await user.type(input, '0123456789');
  await user.click(screen.getByRole('button', { name: 'Find booking' }));
  await screen.findByRole('heading', { name: 'Trip to France' });
  await act(async () => failExport(new Error('First trip export failed.')));

  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('button', { name: 'Download JSON' }).disabled).toBe(false);
});
