import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('../../services/quickRequestApi.js', () => ({
  parseQuickRequest: vi.fn(),
  parsePrismRequest: vi.fn(),
}));
vi.mock('../../services/packageOptionsApi.js', () => ({
  searchPackageOptions: vi.fn(),
  selectPackageOption: vi.fn(),
}));
vi.mock('../price-landscape/ExploreDatesButton.jsx', () => ({ default: () => null }));
vi.mock('../DateField.jsx', () => ({
  default: ({ onChange, ...props }) => <input {...props} onChange={(e) => onChange(e.target.value)} />,
}));

import { parsePrismRequest, parseQuickRequest } from '../../services/quickRequestApi.js';
import { searchPackageOptions } from '../../services/packageOptionsApi.js';
import { applyLiveFill, bookingStore, EMPTY_FORM, setField, undoLiveFill } from '../../state/bookingStore.js';
import { applyPrismLiveFill, prismStore, setPrismField, undoPrismLiveFill } from '../prism/prismState.js';
import TalkToFillBar from './TalkToFillBar.jsx';
import PrismVoiceFill from '../prism/PrismVoiceFill.jsx';
import { createSpeechController, resetSpeechStatusCache } from '../../services/speech/speechRecognizer.js';
import { playEarcon } from '../../services/speech/earcons.js';

const initialBooking = bookingStore.getState();
const initialPrism = prismStore.getState();

class FakeSpeechRecognition {
  static latest = null;
  constructor() {
    this.lang = 'en-IN';
    this.interimResults = false;
    this.continuous = false;
    this.maxAlternatives = 1;
    FakeSpeechRecognition.latest = this;
  }
  start() {
    this.onstart?.();
  }
  stop() {
    this.onend?.();
  }
  abort() {
    this.onerror?.({ error: 'aborted' });
  }
  emitTranscript(text, isFinal = true) {
    const res = [{ transcript: text }];
    res.isFinal = isFinal;
    this.onresult?.({ results: [res] });
  }
  emitError(code) {
    this.onerror?.({ error: code });
  }
}

beforeEach(() => {
  vi.clearAllMocks();
  resetSpeechStatusCache();
  FakeSpeechRecognition.latest = null;
  bookingStore.setState({
    ...initialBooking,
    form: { ...EMPTY_FORM },
    liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [], lastAction: null },
  });
  prismStore.setState({
    ...initialPrism,
    liveFill: { recentlyFilled: [], previousForm: null, lastApplied: [] },
  });
});

afterEach(() => {
  cleanup();
  bookingStore.setState(initialBooking);
  prismStore.setState(initialPrism);
});

describe('TalkToFillBar (voice + live form filling, not an assistant)', () => {
  it('streams voice dictation into live_fill parse, populates fields directly, and supports Undo', async () => {
    parseQuickRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY',
      status: 'NEEDS_DETAILS',
      action: 'NEW_OR_ADD',
      patch: { departure: 'BLR', country: 'Japan', nights: 6, adults: 2 },
      cleared_fields: [],
      missing_fields: ['start_date', 'budget'],
      remaining_missing: ['start_date', 'budget'],
      issues: [],
      interpretations: {
        departure: { status: 'NORMALIZED' },
        country: { status: 'EXPLICIT' },
        nights: { status: 'EXPLICIT' },
        adults: { status: 'EXPLICIT' },
      },
      next_prompt: 'Still need: First day, Budget. Try "10 April 2027", "budget 3.5 lakh".',
    });

    function Harness() {
      const form = bookingStore.getState().form;
      const liveFill = bookingStore.getState().liveFill;
      return (
        <TalkToFillBar
          open
          form={form}
          departures={[{ city: 'Bengaluru', airport: 'BLR' }]}
          recentlyFilled={liveFill.recentlyFilled}
          canUndo={Boolean(liveFill.previousForm)}
          onLiveFill={(res) => applyLiveFill(res)}
          onUndo={() => undoLiveFill()}
          onPickCandidate={(f, v) => setField(f, v)}
          speechCtor={FakeSpeechRecognition}
        />
      );
    }

    const { rerender } = render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: 'Start voice input' }));

    await act(async () => {
      FakeSpeechRecognition.latest.emitTranscript('6 nights in Japan', false);
    });
    expect(screen.getByText('6 nights in Japan')).toBeTruthy();

    await act(async () => {
      FakeSpeechRecognition.latest.emitTranscript('6 nights in Japan from Bengaluru for 2 adults', true);
      FakeSpeechRecognition.latest.stop();
    });

    await waitFor(() => {
      expect(parseQuickRequest).toHaveBeenCalledWith(
        '6 nights in Japan from Bengaluru for 2 adults',
        expect.objectContaining({ mode: 'live_fill', currentForm: EMPTY_FORM }),
      );
    });

    expect(bookingStore.getState().form).toMatchObject({
      departure: 'BLR',
      country: 'Japan',
      nights: '6',
      adults: '2',
    });
    expect(searchPackageOptions).not.toHaveBeenCalled();

    rerender(<Harness />);
    expect(screen.getByText(/Still need: First day, Budget/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(bookingStore.getState().form).toEqual(EMPTY_FORM);
  });

  it('shows inline candidate picker chips on ambiguity and applies chosen option directly', async () => {
    const user = userEvent.setup();
    const onPick = vi.fn();
    parseQuickRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY',
      status: 'NEEDS_CORRECTION',
      action: 'NEW_OR_ADD',
      patch: { departure: 'DEL' },
      cleared_fields: [],
      missing_fields: ['country'],
      issues: [{ field: 'country', code: 'CONFLICT', severity: 'clarification', message: 'Choose a destination.', candidates: ['Japan', 'Thailand'] }],
      interpretations: { departure: { status: 'EXPLICIT' }, country: { status: 'CONFLICT' } },
      next_prompt: 'Choose a destination.',
    });

    render(
      <TalkToFillBar
        open
        form={EMPTY_FORM}
        departures={[{ city: 'Delhi', airport: 'DEL' }]}
        onLiveFill={applyLiveFill}
        onPickCandidate={onPick}
        speechCtor={FakeSpeechRecognition}
      />,
    );

    const input = screen.getByLabelText(/Speak or type trip details/);
    await user.type(input, 'Japan or Thailand from Delhi{Enter}');
    const japanChoice = await screen.findByRole('button', { name: 'Japan' });
    await user.click(japanChoice);
    expect(onPick).toHaveBeenCalledWith('country', 'Japan');
  });
});

describe('PrismVoiceFill', () => {
  it('fills PRISM controls live from natural language and supports Undo', async () => {
    const user = userEvent.setup();
    parsePrismRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY',
      status: 'READY',
      action: 'NEW_OR_ADD',
      patch: {
        destination: 'Kyoto',
        days: 5,
        budget: 80000,
        pace: 'relaxed',
        interests: ['food', 'culture', 'nature'],
        flexible_cancellation: true,
      },
      issues: [],
      next_prompt: 'Updated destination, days, budget, pace, interests.',
    });

    function PrismHarness() {
      const { form, availableDestinations, supportedDateRange, liveFill } = prismStore.getState();
      return (
        <PrismVoiceFill
          form={form}
          availableDestinations={availableDestinations}
          supportedDateRange={supportedDateRange}
          recentlyFilled={liveFill.recentlyFilled}
          canUndo={Boolean(liveFill.previousForm)}
          onLiveFill={applyPrismLiveFill}
          onUndo={undoPrismLiveFill}
          onPickCandidate={setPrismField}
          speechCtor={FakeSpeechRecognition}
        />
      );
    }

    const { rerender } = render(<PrismHarness />);
    const input = screen.getByLabelText(/Talk or type to fill PRISM form/);
    await user.type(input, '5 days in Kyoto, relaxed pace, food and culture, 80k{Enter}');

    await waitFor(() => {
      expect(prismStore.getState().form.destination).toBe('Kyoto');
    });
    expect(prismStore.getState().form).toMatchObject({
      destination: 'Kyoto',
      days: 5,
      budget: 80000,
      pace: 'relaxed',
      interests: ['food', 'culture', 'nature'],
      flexible_cancellation: true,
    });

    // the next message says these interests are the traveler's own, so the parser adds to them
    expect(parsePrismRequest.mock.calls[0][1].currentForm).not.toHaveProperty('interests_chosen');
    parsePrismRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY', status: 'READY', patch: {}, next_prompt: '',
      issues: [{ field: 'adults', severity: 'warning', message: 'Counted as adults.' }],
      concierge_reply: 'Updated 4 adults. Note: Counted as adults.',
    });
    rerender(<PrismHarness />);
    await user.type(input, 'shopping{Enter}');
    await waitFor(() => expect(parsePrismRequest).toHaveBeenCalledTimes(2));
    expect(parsePrismRequest.mock.calls[1][1].currentForm).toMatchObject({ interests_chosen: true, destination: 'Kyoto' });
    expect(await screen.findAllByText(/Counted as adults\./)).toHaveLength(1); // the reply says it, so it is not listed again

    rerender(<PrismHarness />);
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(prismStore.getState().form.destination).toBe('Bali');
  });
});

describe('speechRecognizer & earcons safety', () => {
  it('reports friendly error messages on mic permission denial and earcons safely no-op in jsdom', async () => {
    const snapshots = [];
    const ctrl = createSpeechController({
      SpeechCtor: FakeSpeechRecognition,
      onUpdate: (snap) => snapshots.push(snap),
    });
    await ctrl.start({ lang: 'en-IN' });
    FakeSpeechRecognition.latest.emitError('not-allowed');
    const last = snapshots[snapshots.length - 1];
    expect(last.status).toBe('error');
    expect(last.errorMessage).toMatch(/Microphone access was blocked/i);
    expect(() => playEarcon('start')).not.toThrow();
    expect(() => playEarcon('complete')).not.toThrow();
  });
});


describe('Audit regressions: Heard chip, voice state sync, dynamic nudge & PRISM date-range hygiene', () => {
  it('shows Heard transcript chip with Edit button and reports live voice state to parent toggle', async () => {
    const states = [];
    parseQuickRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY',
      status: 'READY',
      action: 'NEW_OR_ADD',
      patch: { departure: 'BLR', country: 'Japan', start_date: '2027-04-10', nights: 6, adults: 2, budget: 350000 },
      cleared_fields: [],
      missing_fields: [],
      remaining_missing: [],
      issues: [],
      interpretations: {
        departure: { status: 'NORMALIZED' },
        country: { status: 'EXPLICIT' },
        start_date: { status: 'NORMALIZED' },
        nights: { status: 'EXPLICIT' },
        adults: { status: 'EXPLICIT' },
        budget: { status: 'NORMALIZED' },
      },
      next_prompt: 'All trip details filled. Review and choose Find Holidays.',
    });

    function SyncHarness() {
      const form = bookingStore.getState().form;
      const liveFill = bookingStore.getState().liveFill;
      return (
        <TalkToFillBar
          open
          form={form}
          departures={[{ city: 'Bengaluru', airport: 'BLR' }]}
          recentlyFilled={liveFill.recentlyFilled}
          canUndo={Boolean(liveFill.previousForm)}
          onLiveFill={(res) => applyLiveFill(res)}
          onUndo={() => undoLiveFill()}
          onVoiceStateChange={(s) => states.push(s)}
          speechCtor={FakeSpeechRecognition}
        />
      );
    }

    const { rerender } = render(<SyncHarness />);
    fireEvent.click(screen.getByRole('button', { name: 'Start voice input' }));
    await act(async () => {
      FakeSpeechRecognition.latest.emitTranscript('6 nights in Japan from Bengaluru 10 April 2027 2 adults 3.5 lakh', true);
      FakeSpeechRecognition.latest.stop();
    });

    await waitFor(() => {
      expect(screen.getByText(/Heard: “6 nights in Japan from Bengaluru/i)).toBeTruthy();
    });
    expect(states).toContain('listening');
    expect(states).toContain('completed');

    // Clicking Edit copies the heard phrase back into the input box so the user can tweak a word
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    expect(screen.getByLabelText(/Speak or type trip details/).value).toContain('6 nights in Japan');

    // Dynamic nudge reflects live form updates without staying stale
    rerender(<SyncHarness />);
    expect(screen.getByText(/All trip details filled/i)).toBeTruthy();
  });
});


describe('Clara Concierge: conversational replies, quick picks & flexible-dates heatmap trigger', () => {
  it('shows Show flexible date prices button when dates are missing and auto-opens heatmap on flexible_dates voice/text', async () => {
    const user = userEvent.setup();
    const onOpenFlex = vi.fn();
    parseQuickRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY',
      status: 'NEEDS_DETAILS',
      action: 'NEW_OR_ADD',
      patch: {},
      cleared_fields: [],
      missing_fields: ['start_date'],
      remaining_missing: ['start_date'],
      issues: [],
      interpretations: {},
      flexible_dates: true,
      ui_action: 'OPEN_PRICE_LANDSCAPE',
      concierge_reply: "Say no more, I'm opening the flexible date prices for Japan right now.",
      quick_picks: [{ action: 'OPEN_PRICE_LANDSCAPE', label: 'Open flexible date prices →' }],
      next_prompt: 'Still need: First day.',
    });

    const partialForm = {
      departure: 'BLR',
      country: 'Japan',
      start_date: '',
      nights: '6',
      adults: '4',
      child_ages: '',
      budget: '350000',
    };

    render(
      <TalkToFillBar
        open
        form={partialForm}
        departures={[{ city: 'Bengaluru', airport: 'BLR' }]}
        onLiveFill={applyLiveFill}
        onOpenFlexibleDates={onOpenFlex}
        speechCtor={FakeSpeechRecognition}
      />,
    );

    // Button is already surfaced because start_date is empty while core trip fields are ready
    expect(screen.getByRole('button', { name: /Show flexible date prices/i })).toBeTruthy();

    const input = screen.getByLabelText(/Speak or type trip details/);
    await user.type(input, "I'm flexible with the dates{Enter}");

    await waitFor(() => {
      expect(onOpenFlex).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText(/opening the flexible date prices for Japan/i)).toBeTruthy();
  });

  it('remembers flexible_dates across turns and auto-opens heatmap as soon as departure city is tapped', async () => {
    const user = userEvent.setup();
    const onOpenFlex = vi.fn();
    const onPick = vi.fn();
    parseQuickRequest.mockResolvedValueOnce({
      intent: 'PLAN_HOLIDAY',
      status: 'NEEDS_DETAILS',
      action: 'NEW_OR_ADD',
      patch: { country: 'Japan', nights: 6, adults: 4, child_ages: [], budget: 400000 },
      merged_fields: { departure: null, country: 'Japan', start_date: null, nights: 6, adults: 4, child_ages: [], budget: 400000 },
      cleared_fields: [],
      missing_fields: ['departure', 'start_date'],
      remaining_missing: ['departure', 'start_date'],
      issues: [],
      interpretations: {},
      flexible_dates: true,
      ui_action: 'OFFER_PRICE_LANDSCAPE',
      concierge_reply: "Lovely, I've noted Japan, 6 nights, 4 adults, within ₹4,00,000. Please, could you tell me which city you're planning to leave from?",
      quick_picks: [
        { field: 'departure', label: 'Bengaluru', value: 'BLR' },
        { field: 'departure', label: 'Delhi', value: 'DEL' },
      ],
      next_prompt: 'Still need: Leaving from.',
    });

    function FlexHarness() {
      const form = bookingStore.getState().form;
      return (
        <TalkToFillBar
          open
          form={form}
          departures={[{ city: 'Bengaluru', airport: 'BLR' }, { city: 'Delhi', airport: 'DEL' }]}
          onLiveFill={applyLiveFill}
          onPickCandidate={(f, v) => { onPick(f, v); setField(f, v); }}
          onOpenFlexibleDates={onOpenFlex}
          speechCtor={FakeSpeechRecognition}
        />
      );
    }

    const { rerender } = render(<FlexHarness />);
    const input = screen.getByLabelText(/Speak or type trip details/);
    await user.type(input, "Japan 6 nights 4 adults no date preferences budget 4k sorry 4 lakh{Enter}");

    const blrBtn = await screen.findByRole('button', { name: 'Bengaluru' });
    rerender(<FlexHarness />);
    expect(onOpenFlex).not.toHaveBeenCalled();

    // Tapping Bengaluru completes prerequisites while flexible_dates was remembered -> opens heatmap immediately!
    await user.click(blrBtn);
    expect(onPick).toHaveBeenCalledWith('departure', 'BLR');
    expect(onOpenFlex).toHaveBeenCalledTimes(1);
  });

  it('tells the parser what Clara asked, and never repeats a question the form already answers', async () => {
    const user = userEvent.setup();
    const reply = (patch, asked_field, concierge_reply) => ({
      intent: 'PLAN_HOLIDAY', status: 'NEEDS_DETAILS', action: 'NEW_OR_ADD', patch, merged_fields: patch, cleared_fields: [],
      missing_fields: [], remaining_missing: ['nights', 'adults', 'budget', 'start_date'], issues: [], interpretations: {},
      flexible_dates: false, ui_action: null, quick_picks: [], asked_field, concierge_reply,
    });
    parseQuickRequest
      .mockResolvedValueOnce(reply({ country: 'Japan', departure: 'BLR' }, 'nights', 'How many nights were you hoping to stay?'))
      .mockResolvedValueOnce(reply({ adults: 2 }, 'budget', 'And what total budget?'));

    function Harness() {
      return <TalkToFillBar open form={bookingStore.getState().form} departures={[]} onLiveFill={applyLiveFill} speechCtor={FakeSpeechRecognition} />;
    }
    const { rerender } = render(<Harness />);
    const input = screen.getByLabelText(/Speak or type trip details/);
    await user.type(input, 'Japan from Bengaluru{Enter}');
    rerender(<Harness />);
    expect(await screen.findByText(/How many nights/)).toBeTruthy();

    // the traveler fills that field by hand: Clara moves on
    setField('nights', '5');
    rerender(<Harness />);
    expect(screen.queryByText(/How many nights/)).toBeNull();
    expect(screen.getByText(/how many adults/)).toBeTruthy();

    await user.type(input, '2{Enter}');
    expect(parseQuickRequest.mock.calls[1][1].currentForm).toMatchObject({ nights: '5', country: 'Japan', asked_field: 'adults' });
  });
});
