import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import DateField from './DateField.jsx';

afterEach(cleanup);

function renderDate(onChange = vi.fn()) {
  return render(
    <div className="planner">
      <div className="field">
        <label htmlFor="first-day">First day</label>
        <DateField id="first-day" name="first-day" className="field__control"
          value="2027-04-10" onChange={onChange} min="2027-04-01" max="2027-04-30" />
      </div>
    </div>,
  );
}

it('keeps the date picker usable when Edit trip scrolling continues after opening it', async () => {
  const onChange = vi.fn();
  const user = userEvent.setup();
  renderDate(onChange);
  const trigger = screen.getByRole('button', { name: 'First day' });
  await user.click(trigger);
  fireEvent.scroll(window);
  expect(screen.getByRole('dialog', { name: 'Choose the first day' })).toBeTruthy();
  await user.click(screen.getByRole('button', { name: '14 April 2027' }));
  expect(onChange).toHaveBeenCalledWith('2027-04-14');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(document.activeElement).toBe(trigger);
});

it('keeps a portal calendar anchored when its scrollable form moves the field', async () => {
  const user = userEvent.setup();
  const { container } = renderDate();
  const field = container.querySelector('.field');
  let bounds = { left: 60, top: 100, bottom: 160, right: 260, width: 200, height: 60 };
  vi.spyOn(field, 'getBoundingClientRect').mockImplementation(() => bounds);
  await user.click(screen.getByRole('button', { name: 'First day' }));
  const calendar = screen.getByRole('dialog');
  expect(calendar.style.left).toBe('60px');
  expect(calendar.style.top).toBe('168px');
  bounds = { ...bounds, left: 90, top: 200, bottom: 260 };
  fireEvent.scroll(container.querySelector('.planner'));
  await waitFor(() => {
    expect(calendar.style.left).toBe('90px');
    expect(calendar.style.top).toBe('268px');
  });
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'First day' }));
});

it('recovers from an invalid restored value and clamps an outdated selection to the allowed months', async () => {
  const user = userEvent.setup();
  const { rerender } = render(<DateField value="2027-13-10" onChange={vi.fn()} min="2027-04-01" max="2027-04-30" />);
  await user.click(screen.getByRole('button', { name: 'Select date' }));
  expect(screen.getByText('April 2027')).toBeTruthy();
  await user.keyboard('{Escape}');
  rerender(<DateField value="2026-01-10" onChange={vi.fn()} min="2027-04-01" max="2027-05-31" />);
  await user.click(screen.getByRole('button', { name: '10 Jan 2026' }));
  expect(screen.getByText('April 2027')).toBeTruthy();
  expect(screen.getByRole('button', { name: '1 April 2027' }).disabled).toBe(false);
});

it('rejects impossible month days instead of presenting them as valid dates', () => {
  render(<DateField value="2027-02-31" onChange={vi.fn()} />);
  expect(screen.getByRole('button', { name: 'Select date' })).toBeTruthy();
});

it('moves keyboard focus directly to the selected date when opened', async () => {
  const user = userEvent.setup();
  renderDate();
  await user.tab();
  await user.keyboard('{Enter}');
  expect(document.activeElement).toBe(screen.getByRole('button', { name: '10 April 2027' }));
  await user.keyboard('{Escape}');
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'First day' }));
});
