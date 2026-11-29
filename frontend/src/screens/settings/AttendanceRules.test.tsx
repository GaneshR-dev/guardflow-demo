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

  describe('Buffer time (#46)', () => {
    const group = (name: string) => screen.findByRole('radiogroup', { name });
    const RULES = { usual_shift_enabled: false, checkin_buffer_minutes: 60, checkout_buffer_minutes: 0 };

    test('two groups of 5 choices with the texts; the values from the server are checked', async () => {
      reply('GET /api/settings/attendance-rules', { status: 200, body: RULES });
      show();
      const inGroup = await group('Check-in buffer');
      expect(
        within(inGroup)
          .getAllByRole('radio')
          .map((b) => b.textContent),
      ).toEqual(['Off', '15', '30', '45', '60']);
      expect(within(inGroup).getByRole('radio', { name: '60 minutes' })).toHaveAttribute('aria-checked', 'true');
      expect(inGroup).toHaveAccessibleDescription('A late check-in up to this time is on time. Minutes. Most is 60.');
      const outGroup = await group('Check-out buffer');
      expect(within(outGroup).getByRole('radio', { name: 'Off' })).toHaveAttribute('aria-checked', 'true');
      expect(outGroup).toHaveAccessibleDescription(
        'A check-out up to this time after the shift end is allowed. Minutes. Off: no check-out after the shift end.',
      );
      // One Tab stop in each group: the checked choice.
      expect(within(outGroup).getByRole('radio', { name: 'Off' })).toHaveAttribute('tabindex', '0');
      expect(within(outGroup).getByRole('radio', { name: '15 minutes' })).toHaveAttribute('tabindex', '-1');
    });

    test('an older server with no buffer fields shows 60 and Off', async () => {
      show();
      const inGroup = await group('Check-in buffer');
      expect(within(inGroup).getByRole('radio', { name: '60 minutes' })).toHaveAttribute('aria-checked', 'true');
      expect(within(await group('Check-out buffer')).getByRole('radio', { name: 'Off' })).toHaveAttribute(
        'aria-checked',
        'true',
      );
    });

    test('an admin chooses 30: one request with only that rule, the toast "Saved"', async () => {
      reply('GET /api/settings/attendance-rules', { status: 200, body: RULES });
      reply('PATCH /api/settings/attendance-rules', {
        status: 200,
        body: { ...RULES, checkin_buffer_minutes: 30 },
      });
      show();
      const inGroup = await group('Check-in buffer');
      await userEvent.click(within(inGroup).getByRole('radio', { name: '30 minutes' }));
      // Sonner keeps the toasts of the tests before, so there can be more than one.
      expect((await screen.findAllByText('Saved')).length).toBeGreaterThan(0);
      expect(within(inGroup).getByRole('radio', { name: '30 minutes' })).toHaveAttribute('aria-checked', 'true');
      expect(within(inGroup).getByRole('radio', { name: '60 minutes' })).toHaveAttribute('aria-checked', 'false');
      expect(calls('PATCH /api/settings/attendance-rules')).toHaveLength(1);
      expect(JSON.parse(calls('PATCH /api/settings/attendance-rules')[0][1].body)).toEqual({
        checkin_buffer_minutes: 30,
      });
      // The other rules stay.
      expect(within(await group('Check-out buffer')).getByRole('radio', { name: 'Off' })).toHaveAttribute(
        'aria-checked',
        'true',
      );
      expect(await toggle()).not.toBeChecked();
    });

    test('the arrow keys move the focus and do not save; Space saves', async () => {
      reply('GET /api/settings/attendance-rules', { status: 200, body: RULES });
      reply('PATCH /api/settings/attendance-rules', {
        status: 200,
        body: { ...RULES, checkout_buffer_minutes: 15 },
      });
      show();
      const outGroup = await group('Check-out buffer');
      within(outGroup).getByRole('radio', { name: 'Off' }).focus();
      await userEvent.keyboard('{ArrowRight}');
      expect(within(outGroup).getByRole('radio', { name: '15 minutes' })).toHaveFocus();
      expect(calls('PATCH /api/settings/attendance-rules')).toHaveLength(0);
      await userEvent.keyboard(' ');
      // Sonner keeps the toasts of the tests before, so there can be more than one.
      expect((await screen.findAllByText('Saved')).length).toBeGreaterThan(0);
      expect(JSON.parse(calls('PATCH /api/settings/attendance-rules')[0][1].body)).toEqual({
        checkout_buffer_minutes: 15,
      });
    });

    test('a 422 shows the server text and keeps the old value', async () => {
      reply('GET /api/settings/attendance-rules', { status: 200, body: RULES });
      reply('PATCH /api/settings/attendance-rules', { status: 422, body: { detail: 'Choose 0, 15, 30, 45 or 60.' } });
      show();
      const inGroup = await group('Check-in buffer');
      await userEvent.click(within(inGroup).getByRole('radio', { name: '15 minutes' }));
      expect(await screen.findByRole('alert')).toHaveTextContent('Choose 0, 15, 30, 45 or 60.');
      expect(within(inGroup).getByRole('radio', { name: '60 minutes' })).toHaveAttribute('aria-checked', 'true');
      // The error shows under the check-in group, before the check-out group.
      const outGroup = await group('Check-out buffer');
      expect(
        screen.getByRole('alert').compareDocumentPosition(outGroup) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(
        screen.getByRole('alert').compareDocumentPosition(inGroup) & Node.DOCUMENT_POSITION_PRECEDING,
      ).toBeTruthy();
    });

    test('an unknown value checks no choice; the first choice is the Tab stop', async () => {
      reply('GET /api/settings/attendance-rules', { status: 200, body: { ...RULES, checkin_buffer_minutes: 20 } });
      show();
      const inGroup = await group('Check-in buffer');
      for (const r of within(inGroup).getAllByRole('radio')) expect(r).toHaveAttribute('aria-checked', 'false');
      expect(within(inGroup).getByRole('radio', { name: 'Off' })).toHaveAttribute('tabindex', '0');
      expect(within(inGroup).getByRole('radio', { name: '15 minutes' })).toHaveAttribute('tabindex', '-1');
    });

    test('a supervisor sees the values and cannot change them', async () => {
      startSession('t', { id: 'supervisor.demo', name: 'Sup', role: 'supervisor', company_id: 'c1' });
      reply('GET /api/settings/attendance-rules', {
        status: 200,
        body: { ...RULES, checkin_buffer_minutes: 45 },
      });
      show();
      const inGroup = await group('Check-in buffer');
      expect(within(inGroup).getByRole('radio', { name: '45 minutes' })).toHaveAttribute('aria-checked', 'true');
      for (const r of within(inGroup).getAllByRole('radio')) expect(r).toBeDisabled();
      await userEvent.click(within(inGroup).getByRole('radio', { name: '15 minutes' }));
      expect(calls('PATCH /api/settings/attendance-rules')).toHaveLength(0);
    });
  });
});
