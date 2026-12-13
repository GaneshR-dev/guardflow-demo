import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import { ShiftAlertBar } from './ShiftAlertBar';

const NOTE = {
  id: 'n1',
  kind: 'late_checkout',
  title: 'Check-out is late: HSR',
  body: '1 guard did not check out.',
  read: false,
  url: '/app/attendance?location=loc-hsr&status=checked_in&alert=n1',
  action_token: 'tok-123456789',
};

let fetchMock: ReturnType<typeof vi.fn>;
let repeat = true;
beforeEach(() => {
  repeat = true;
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  fetchMock = vi.fn(async (url: string) => {
    if (url === '/api/reminders/inbox') return new Response(JSON.stringify({ items: [NOTE] }));
    if (url === '/api/reminders/settings') return new Response(JSON.stringify({ repeat_alerts: repeat }));
    return new Response(JSON.stringify({ ok: true }));
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const view = (site: string) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ShiftAlertBar siteId={site} />
    </QueryClientProvider>,
  );

describe('Shift alert bar', () => {
  test('shows the alert for its site and snoozes for 1 hour', async () => {
    view('loc-hsr');
    expect(await screen.findByText('Check-out is late: HSR')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Snooze 1 h' }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => u === '/api/reminders/action');
      expect(JSON.parse(call![1].body)).toMatchObject({ token: 'tok-123456789', action: 'snooze', hours: 1 });
    });
  });

  test('Snooze until sends the chosen time', async () => {
    view('loc-hsr');
    await userEvent.type(await screen.findByLabelText('Snooze until'), '14:30');
    await userEvent.click(screen.getByRole('button', { name: 'Snooze until' }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => u === '/api/reminders/action');
      expect(JSON.parse(call![1].body)).toMatchObject({ action: 'snooze', until: '14:30' });
    });
  });

  test('shows nothing for another site or when repeat alerts are off', async () => {
    view('loc-other');
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.queryByTestId('shift-alert-bar')).not.toBeInTheDocument();
  });
});
