import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import { Toaster } from '@/components/ui/sonner';
import { AppRoutes } from '@/routes';

type Reply = { status: number; body: unknown };
let routes: Record<string, Reply[]>;
let fetchMock: ReturnType<typeof vi.fn>;
const key = (url: string, method = 'GET') => `${method} ${url.split('?')[0]}`;
const reply = (k: string, ...r: Reply[]) => (routes[k] = r);
const calls = (k: string) => fetchMock.mock.calls.filter(([u, o]) => key(u, o?.method) === k);

beforeEach(() => {
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  routes = {};
  reply('GET /api/settings/attendance-rules', { status: 200, body: { usual_shift_enabled: false } });
  reply('GET /api/settings', {
    status: 200,
    body: {
      profile: { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' },
      company: { id: 'c1', name: 'Demo', active: 1 },
      locations: [],
      access: [],
    },
  });
  reply('GET /api/employees', { status: 200, body: [] });
  fetchMock = vi.fn(async (url: string, opts: RequestInit = {}) => {
    const list = routes[key(url, opts.method)];
    if (!list) throw new Error('No mock for ' + key(url, opts.method));
    const r = list.length > 1 ? list.shift()! : list[0];
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

function show(path = '/settings/attendance-rules') {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
        <Toaster />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
const toggle = () => screen.findByRole('switch', { name: /Usual shift for guards/ });

describe('Attendance rules', () => {
  test('Settings home has the row; it opens the screen', async () => {
    show('/settings');
    const row = await screen.findByRole('link', { name: /Attendance rules/ });
    expect(row).toHaveAttribute('href', '/settings/attendance-rules');
    await userEvent.click(row);
    expect(await screen.findByRole('heading', { name: 'Attendance rules' })).toBeInTheDocument();
  });

  test('an admin turns the usual shift on: one request, the toast "Saved"', async () => {
    reply('PATCH /api/settings/attendance-rules', { status: 200, body: { usual_shift_enabled: true } });
    show();
    const sw = await toggle();
    expect(sw).not.toBeChecked();
    expect(
      screen.getByText('Show each guard under the usual shift. Guards can still check in to any shift.'),
    ).toBeInTheDocument();
    await userEvent.click(sw);
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(sw).toBeChecked();
    expect(calls('PATCH /api/settings/attendance-rules')).toHaveLength(1);
    expect(JSON.parse(calls('PATCH /api/settings/attendance-rules')[0][1].body)).toEqual({ usual_shift_enabled: true });
  });

  test('a failed save shows the server text and keeps the old value', async () => {
    reply('PATCH /api/settings/attendance-rules', { status: 403, body: { detail: 'Only an admin can change this.' } });
    show();
    await userEvent.click(await toggle());
    expect(await screen.findByRole('alert')).toHaveTextContent('Only an admin can change this.');
    expect(await toggle()).not.toBeChecked();
  });

  test('a supervisor sees the value and cannot change it', async () => {
    startSession('t', { id: 'supervisor.demo', name: 'Sup', role: 'supervisor', company_id: 'c1' });
    reply('GET /api/settings/attendance-rules', { status: 200, body: { usual_shift_enabled: true } });
    show();
    const sw = await toggle();
    expect(sw).toBeChecked();
    expect(sw).toBeDisabled();
    expect(screen.getByText(/Only an admin can change these\./)).toBeInTheDocument();
  });

  test('a load error has "Try again"', async () => {
    reply(
      'GET /api/settings/attendance-rules',
      { status: 500, body: { detail: 'x' } },
      { status: 200, body: { usual_shift_enabled: true } },
    );
    show();
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByRole('heading')).toHaveTextContent('Something went wrong');
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    await waitFor(async () => expect(await toggle()).toBeChecked());
  });
});
