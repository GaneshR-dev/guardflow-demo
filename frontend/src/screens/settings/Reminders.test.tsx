import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import { AppRoutes } from '@/routes';

const SETTINGS = {
  enabled: true,
  repeat_alerts: true,
  quiet_start: '22:30',
  quiet_end: '06:00',
  first_late_minutes: 10,
  checkin_cap: 4,
  checkout_cap: 6,
  roles: [
    { role: 'admin', kind: 'start', enabled: true, all_sites: true },
    { role: 'supervisor', kind: 'late_checkin', enabled: true, all_sites: false },
  ],
  shifts: [
    {
      id: 's1',
      site: 'HSR',
      name: 'Morning shift',
      shift_start: '06:00',
      shift_end: '14:00',
      lead_minutes: 30,
    },
  ],
  devices: 0,
  can_edit: true,
};
const INBOX = {
  items: [
    {
      id: 'n1',
      kind: 'late_checkin',
      title: 'Check-in is late: HSR',
      body: 'No guard has checked in.',
      created_at: '2026-12-09T04:00:00Z',
      read: false,
      action_token: 'tok-123456789',
    },
  ],
};

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  fetchMock = vi.fn(async (url: string, opts: RequestInit = {}) => {
    const path = url.split('?')[0];
    if (path === '/api/reminders/settings' && !opts.method) return new Response(JSON.stringify(SETTINGS));
    if (path === '/api/reminders/inbox') return new Response(JSON.stringify(INBOX));
    return new Response(JSON.stringify({ ok: true }));
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

function renderScreen() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/settings/reminders']}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Shift alerts screen', () => {
  test('shows the rules and the shift, with no alert history', async () => {
    renderScreen();
    expect(await screen.findByText('Alert rules')).toBeInTheDocument();
    expect(screen.getByLabelText('Quiet hours start')).toHaveValue('22:30');
    expect(screen.queryByText(/Guards needed/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Repeat alerts')).toBeChecked();
    expect(screen.queryByText('Recent alerts')).not.toBeInTheDocument();
    expect(screen.queryByText('Check-in is late: HSR')).not.toBeInTheDocument();
  });

  test('saving sends the alert rules', async () => {
    renderScreen();
    await userEvent.click(await screen.findByRole('button', { name: 'Save alert rules' }));
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/reminders/settings' && o?.method === 'PUT')).toBe(true);
    });
  });
});
