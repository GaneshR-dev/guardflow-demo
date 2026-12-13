import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import { SiteRules } from './SiteRules';

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  fetchMock = vi.fn(async (_url: string, opts: RequestInit = {}) => {
    if (!opts.method)
      return new Response(
        JSON.stringify({
          reset_defaults: false,
          auto_checkout: false,
          buffer_minutes: null,
          shifts: [{ id: 's1', default_buffer_minutes: 300 }],
        }),
      );
    return new Response(JSON.stringify({ ok: true }));
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const renderRules = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SiteRules siteId="loc-1" />
    </QueryClientProvider>,
  );
const put = () => fetchMock.mock.calls.filter(([, o]) => o?.method === 'PUT').map(([, o]) => JSON.parse(o.body));

describe('Site check-in rules', () => {
  test('shows the three rules with the default buffer', async () => {
    renderRules();
    expect(await screen.findByText('Buffer time to check in')).toBeInTheDocument();
    expect(screen.getByLabelText('Buffer time to check in')).toHaveAttribute('placeholder', '300');
    expect(screen.getByRole('switch', { name: /Reset to shift defaults/ })).not.toBeChecked();
    expect(screen.getByRole('switch', { name: /Auto check-out/ })).not.toBeChecked();
  });

  test('each switch saves at once with the other values', async () => {
    renderRules();
    await userEvent.click(await screen.findByRole('switch', { name: /Reset to shift defaults/ }));
    await waitFor(() => expect(put()).toHaveLength(1));
    expect(put()[0]).toEqual({ reset_defaults: true, auto_checkout: false, buffer_minutes: null });
    await userEvent.click(screen.getByRole('switch', { name: /Auto check-out/ }));
    await waitFor(() => expect(put()).toHaveLength(2));
    expect(put()[1].auto_checkout).toBe(true);
  });

  test('the buffer saves with its button', async () => {
    renderRules();
    await userEvent.type(await screen.findByLabelText('Buffer time to check in'), '120');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(put()).toHaveLength(1));
    expect(put()[0].buffer_minutes).toBe(120);
  });
});
