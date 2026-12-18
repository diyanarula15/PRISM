import { afterEach, expect, it, vi } from 'vitest';
import { ApiError, download, request } from './apiClient.js';

afterEach(() => vi.unstubAllGlobals());

it('normalizes a successful response whose connection fails while reading JSON', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200,
    json: () => Promise.reject(new TypeError('terminated')) }));
  await expect(request('/api/meta')).rejects.toMatchObject({ name: 'ApiError', status: 0 });
});

it('gives a retryable message for malformed success JSON', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200,
    json: () => Promise.reject(new SyntaxError('Unexpected token <')) }));
  await expect(request('/api/meta')).rejects.toThrow(ApiError);
});

it('preserves cancellation during response body consumption', async () => {
  const aborted = new DOMException('Aborted', 'AbortError');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200,
    json: () => Promise.reject(aborted) }));
  await expect(request('/api/meta')).rejects.toBe(aborted);
});

it('never exposes a non-text server message as an unusable error', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 422, statusText: 'Unprocessable Entity',
    json: async () => ({ message: { detail: 'bad input' } }) }));
  await expect(request('/api/meta')).rejects.toMatchObject({ status: 422, message: 'Request failed (422 Unprocessable Entity).' });
});

it('preserves cancellation while reading an error response', async () => {
  const aborted = new DOMException('Aborted', 'AbortError');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 500,
    json: () => Promise.reject(aborted) }));
  await expect(request('/api/meta')).rejects.toBe(aborted);
});

it('reports a disconnected export before creating a download link', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true,
    blob: () => Promise.reject(new TypeError('terminated')) }));
  await expect(download('/api/packages/id/export')).rejects.toMatchObject({ name: 'ApiError', status: 0 });
});

it('forwards caller-supplied custom headers alongside JSON headers', async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ ok: true }) });
  vi.stubGlobal('fetch', fetchMock);
  await request('/api/prism/operator/merge', {
    method: 'POST',
    body: { entity_type: 'hotel' },
    headers: { 'X-PRISM-Operator-Role': 'inventory_operator', 'X-PRISM-Operator-Actor': 'qa-op' },
  });
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [, init] = fetchMock.mock.calls[0];
  expect(init.headers['Content-Type']).toBe('application/json');
  expect(init.headers['X-PRISM-Operator-Role']).toBe('inventory_operator');
  expect(init.headers['X-PRISM-Operator-Actor']).toBe('qa-op');
});
