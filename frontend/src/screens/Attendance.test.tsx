import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import { Toaster } from '@/components/ui/sonner';
import { AppRoutes } from '@/routes';
import type { AttendanceAnswer, AttendanceRecord } from '@/types/api';
import { Attendance } from './Attendance';

const SITES = [
  { id: 'loc-hsr', name: 'Bengaluru - HSR Layout', area: 'A', assigned_count: 3, active: 1 },
  { id: 'loc-wf', name: 'Bengaluru - Whitefield', area: 'B', assigned_count: 2, active: 1 },
  { id: 'loc-old', name: 'Bengaluru - Old', area: 'C', assigned_count: 0, active: 0 },
];

const rec = (
  employee_id: string,
  name: string,
  status: AttendanceRecord['status'],
  extra: Partial<AttendanceRecord> = {},
) => ({
  id: status === 'not_in' ? null : 'r-' + employee_id,
  employee_id,
  name,
  location_id: 'loc-hsr',
  status,
  check_in: status === 'not_in' ? null : '2026-11-17T03:34:00Z',
  check_out: status === 'completed' ? '2026-11-17T12:32:00Z' : null,
  ...extra,
});

const ANSWER: AttendanceAnswer = {
  day: '2026-11-17',
  summary: { checked_in: 1, completed: 1, not_in: 1 },
  rows: [
    rec('EMP1', 'Anil Sharma', 'not_in'),
    rec('EMP2', 'Meena P', 'checked_in'),
    rec('EMP3', 'Suresh K', 'completed'),
  ],
  stale_open: [],
};

type Reply = { status: number; body: unknown } | 'network';
let routes: Record<string, Reply[]>;
let fetchMock: ReturnType<typeof vi.fn>;

const key = (url: string, method = 'GET') => `${method} ${url.split('?')[0]}`;
function reply(k: string, ...r: Reply[]) {
  routes[k] = r;
}

beforeEach(() => {
  // 6:00 pm IST.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-11-17T12:30:00Z'));
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  routes = {};
  reply('GET /api/locations', { status: 200, body: SITES });
  reply('GET /api/attendance', { status: 200, body: ANSWER });
  reply('GET /api/employee-lookup', { status: 404, body: { detail: 'No employee matches' } });
  fetchMock = vi.fn(async (url: string, opts: RequestInit = {}) => {
    const list = routes[key(url, opts.method)];
    if (!list) throw new Error('No mock for ' + key(url, opts.method));
    const r = list.length > 1 ? list.shift()! : list[0];
    if (r === 'network') throw new TypeError('Failed to fetch');
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function Where() {
  const l = useLocation();
  return <output data-testid="url">{l.pathname + l.search}</output>;
}

function show(path = '/attendance?location=loc-hsr') {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/attendance"
            element={
              <>
                <Attendance />
                <Where />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const calls = (k: string) => fetchMock.mock.calls.filter(([u, o]) => key(u, o?.method) === k);
const lastUrl = (k: string) => calls(k).at(-1)?.[0] as string;
const list = () => screen.getByRole('region', { name: 'Guards at this site' });

describe('Attendance', () => {
  test('loads the site, shows the counts one time and an action on each row', async () => {
    show();
    expect(await screen.findByText('Loading attendance at HSR Layout…')).toBeInTheDocument();
    await screen.findByText('Anil Sharma');
    const filters = screen.getByRole('group', { name: 'Filter by status' });
    expect(
      within(filters)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['3 All', '1 Not checked in', '1 Checked in', '1 Checked out']);
    expect(within(list()).getByRole('button', { name: 'Check in Anil Sharma' })).toBeInTheDocument();
    expect(within(list()).getByRole('button', { name: 'Check out Meena P' })).toBeInTheDocument();
    // A guard who checked out can start one more shift.
    expect(within(list()).getByRole('button', { name: 'Check in Suresh K' })).toBeInTheDocument();
    expect(within(list()).getByText('Checked in 9:04 am')).toHaveClass('text-green-text');
    expect(within(list()).getByText('9:04 am – 6:02 pm')).toHaveClass('text-muted-foreground');
    expect(within(list()).getByText('Not checked in')).toHaveClass('text-amber-text');
    expect(lastUrl('GET /api/attendance')).toContain('location_id=loc-hsr');
    // One row for each record, with its shift.
    expect(lastUrl('GET /api/attendance')).toContain('by_shift=1');
  });

  test('a filter works on the phone with no new request; the site sheet loads the new site', async () => {
    show();
    await screen.findByText('Anil Sharma');
    const loads = calls('GET /api/attendance').length;
    await userEvent.click(screen.getByRole('button', { name: '1 Not checked in' }));
    await waitFor(() => expect(screen.getByTestId('url')).toHaveTextContent('status=not_in'));
    expect(
      within(list())
        .getAllByRole('listitem')
        .map((c) => within(c).getByRole('strong').textContent),
    ).toEqual(['Anil Sharma']);
    expect(calls('GET /api/attendance')).toHaveLength(loads);
    // The request never has a filter or a search: the app loads the whole site.
    expect(lastUrl('GET /api/attendance')).not.toMatch(/status=|q=/);
    await userEvent.click(screen.getByRole('button', { name: 'Change site, now HSR Layout' }));
    const sheet = await screen.findByRole('dialog', { name: 'Choose site' });
    // Disabled sites are not offered for attendance.
    expect(within(sheet).queryByText('Old')).not.toBeInTheDocument();
    await userEvent.click(within(sheet).getByRole('radio', { name: /Whitefield/ }));
    await waitFor(() => expect(lastUrl('GET /api/attendance')).toContain('location_id=loc-wf'));
    expect(screen.getByTestId('url')).toHaveTextContent('status=not_in');
  });

  test('check in: the dialog, one request for two taps, a toast and a new load', async () => {
    let finish!: (r: Response) => void;
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Check in Anil Sharma' }));
    const dialog = await screen.findByRole('alertdialog', { name: 'Confirm check-in' });
    expect(dialog).toHaveTextContent('Anil Sharma (EMP1)');
    expect(dialog).toHaveTextContent('6:00 pm IST');
    expect(dialog).toHaveTextContent('HSR Layout');
    fetchMock.mockImplementationOnce(() => new Promise<Response>((r) => (finish = r)));
    const ok = within(dialog).getByRole('button', { name: 'Check in' });
    await userEvent.dblClick(ok);
    expect(ok).toBeDisabled();
    expect(fetchMock.mock.calls.filter(([u]) => u === '/api/attendance/checkin')).toHaveLength(1);
    const before = calls('GET /api/attendance').length;
    finish(new Response(JSON.stringify({ employee_id: 'EMP1', name: 'Anil Sharma' }), { status: 200 }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(calls('GET /api/attendance').length).toBeGreaterThan(before));
  });

  test('second shift: a second dialog, then a request with confirm_second_shift', async () => {
    reply(
      'POST /api/attendance/checkin',
      { status: 200, body: { requires_confirmation: true, prior_shifts: 1, employee_id: 'EMP1', name: 'Anil Sharma' } },
      { status: 200, body: { employee_id: 'EMP1', name: 'Anil Sharma' } },
    );
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Check in Anil Sharma' }));
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Check in' }));
    const second = await screen.findByRole('alertdialog', { name: 'Second shift today' });
    expect(second).toHaveTextContent('Shifts checked out today1');
    // A tap at once (for example the second tap of a double tap) does nothing.
    await userEvent.click(within(second).getByRole('button', { name: 'Check in' }));
    expect(calls('POST /api/attendance/checkin')).toHaveLength(1);
    await new Promise((r) => setTimeout(r, 450));
    await userEvent.click(within(second).getByRole('button', { name: 'Check in' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    const bodies = calls('POST /api/attendance/checkin').map(([, o]) => JSON.parse(o.body).confirm_second_shift);
    expect(bodies).toEqual([false, true]);
  });

  test('409 on check-in: the server message stays in the open dialog', async () => {
    reply('POST /api/attendance/checkin', {
      status: 409,
      body: { detail: 'Employee is already checked in at another site' },
    });
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Check in Anil Sharma' }));
    const dialog = await screen.findByRole('alertdialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Check in' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('already checked in at another site');
    expect(within(dialog).getByRole('button', { name: 'Check in' })).toBeEnabled();
  });

  test('403 on an action: the dialog closes and the screen says no access, without "Try again"', async () => {
    reply('POST /api/attendance/checkin', { status: 403, body: { detail: 'No access' } });
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Check in Anil Sharma' }));
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Check in' }));
    expect(await screen.findByRole('heading', { name: 'No access to this site' })).toBeInTheDocument();
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  test('check out: hours worked from the open record; a check-in left open from an earlier day', async () => {
    reply('GET /api/attendance', {
      status: 200,
      body: {
        ...ANSWER,
        stale_open: [
          {
            day: '2026-11-16',
            employee_id: 'EMP9',
            name: 'Ravi Kumar',
            check_in: '2026-11-16T16:32:00Z',
            location_id: 'loc-hsr',
          },
        ],
      },
    });
    reply('POST /api/attendance/checkout', {
      status: 200,
      body: { employee_id: 'EMP9', name: 'Ravi Kumar', note: 'Closed the check-in left open since 2026-11-16.' },
    });
    show();
    const stale = await screen.findByRole('region', { name: 'Missed check-out' });
    expect(stale).toHaveTextContent('Since Mon 16 Nov, 10:02 pm');
    await userEvent.click(within(stale).getByRole('button', { name: 'Check out Ravi Kumar' }));
    const dialog = await screen.findByRole('alertdialog', { name: 'Confirm check-out' });
    expect(dialog).toHaveTextContent('Checked in onMon 16 Nov');
    expect(dialog).toHaveTextContent('Hours worked19h 58m');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Check out' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(JSON.parse(calls('POST /api/attendance/checkout')[0][1].body)).toEqual({
      employee_id: 'EMP9',
      location_id: 'loc-hsr',
    });
  });

  test('load errors: 500 has "Try again" and keeps the filter; 403 says no access', async () => {
    reply('GET /api/attendance', { status: 500, body: { detail: 'boom' } }, { status: 200, body: ANSWER });
    const { unmount } = show('/attendance?location=loc-hsr&status=checked_in');
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByRole('heading')).toHaveTextContent('Something went wrong');
    expect(alert).toHaveTextContent('Please try again.');
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    // The filter stays: only the checked-in guard shows.
    await screen.findByText('Meena P');
    expect(screen.queryByText('Anil Sharma')).not.toBeInTheDocument();
    expect(screen.getByTestId('url')).toHaveTextContent('status=checked_in');
    unmount();
    reply('GET /api/attendance', { status: 403, body: { detail: 'No access' } });
    show();
    expect(await screen.findByRole('heading', { name: 'No access to this site' })).toBeInTheDocument();
  });

  test('an unknown site in the URL shows "Site not found" with a way to choose a site', async () => {
    show('/attendance?location=loc-gone');
    expect(await screen.findByRole('heading', { name: 'Site not found' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Choose site' })).toBeInTheDocument();
  });

  test('search: other guards from other sites, with ad hoc and disabled rules', async () => {
    reply('GET /api/employee-lookup', {
      status: 200,
      body: {
        matches: [
          { id: 'EMP2', name: 'Meena P', location_id: 'loc-hsr', location_name: 'Bengaluru - HSR Layout', active: 1 },
          { id: 'EMP44', name: 'Meena R', location_id: 'loc-wf', location_name: 'Bengaluru - Whitefield', active: 1 },
          { id: 'EMP45', name: 'Meena S', location_id: 'loc-wf', location_name: 'Bengaluru - Whitefield', active: 0 },
        ],
      },
    });
    show();
    await screen.findByText('Anil Sharma');
    await userEvent.type(screen.getByRole('searchbox'), 'meena');
    const others = await screen.findByRole('region', { name: 'Other guards matching "meena"' });
    expect(within(others).queryByText('Meena P')).not.toBeInTheDocument();
    expect(within(others).getByText('ad hoc')).toBeInTheDocument();
    expect(within(others).getByRole('button', { name: 'Check in Meena R' })).toBeInTheDocument();
    expect(within(others).getByText('Disabled. An admin can enable this guard.')).toBeInTheDocument();
    expect(within(others).queryByRole('button', { name: 'Check in Meena S' })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('url')).toHaveTextContent('q=meena'));
    // The list filters on the phone with no new request.
    expect(within(list()).getAllByRole('listitem')).toHaveLength(1);
    expect(within(list()).getByText('Meena P')).toBeInTheDocument();
    expect(calls('GET /api/attendance')).toHaveLength(1);
  });

  test('admin can edit times and add a guard; a 400 stays in the edit sheet', async () => {
    reply('PATCH /api/attendance/times', {
      status: 400,
      body: { detail: 'Check-out must be after the check-in time' },
    });
    show();
    expect(await screen.findByRole('button', { name: 'Add a guard' })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'Edit times for Suresh K' }));
    const sheet = await screen.findByRole('dialog', { name: 'Edit times · Suresh K' });
    expect(within(sheet).getByLabelText('Check-in time')).toHaveValue('09:04');
    expect(within(sheet).getByLabelText('Check-out time')).toHaveValue('18:02');
    expect(within(sheet).getByLabelText('Reason').tagName).toBe('TEXTAREA');
    await userEvent.type(within(sheet).getByLabelText('Reason'), 'Wrong time');
    expect(within(sheet).getByText('10/200')).toBeInTheDocument();
    await userEvent.click(within(sheet).getByRole('button', { name: 'Save times' }));
    expect(await within(sheet).findByRole('alert')).toHaveTextContent('Check-out must be after the check-in time');
    expect(within(sheet).getByLabelText('Reason')).toHaveValue('Wrong time');
  });

  test('a supervisor sees no edit button and no "Add a guard"', async () => {
    startSession('t', { id: 'supervisor.demo', name: 'Sup', role: 'supervisor', company_id: 'c1' });
    show();
    await screen.findByText('Suresh K');
    expect(screen.queryByRole('button', { name: /Edit times/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add a guard' })).not.toBeInTheDocument();
  });

  test('empty filter: tells why and offers "Show all"', async () => {
    reply('GET /api/attendance', { status: 200, body: { ...ANSWER, rows: [] } });
    show('/attendance?location=loc-hsr&status=checked_in');
    expect(await screen.findByRole('heading', { name: 'No guards are checked in.' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all' }));
    await waitFor(() => expect(screen.getByTestId('url')).not.toHaveTextContent('status='));
  });
});

describe('Attendance cards and page actions', () => {
  test('each guard is a separate card; actions have the same width; edit is at the top of the card', async () => {
    show();
    const cards = await within(await screen.findByRole('region', { name: 'Guards at this site' })).findAllByRole(
      'listitem',
    );
    expect(cards).toHaveLength(3);
    const checkIn = screen.getByRole('button', { name: 'Check in Anil Sharma' });
    const checkOut = screen.getByRole('button', { name: 'Check out Meena P' });
    expect(checkIn).toHaveClass('w-28');
    expect(checkOut).toHaveClass('w-28');
    // Every "Check in" is the same filled button, also on a checked-out card.
    expect(checkIn).toHaveAttribute('data-variant', 'default');
    expect(screen.getByRole('button', { name: 'Check in Suresh K' })).toHaveAttribute('data-variant', 'default');
    expect(checkOut).toHaveAttribute('data-variant', 'outline');
    // The edit button is in the first line of the card (with the name), not next to the action.
    const meena = cards[1];
    const edit = within(meena).getByRole('button', { name: 'Edit times for Meena P' });
    expect(edit.closest('div')).toContainElement(within(meena).getByText('Meena P'));
    expect(edit.closest('div')).not.toContainElement(checkOut);
  });

  test('admin: "Add a guard" at the top; the bottom card shows only when a search finds nobody', async () => {
    show();
    await screen.findByText('Anil Sharma');
    const top = screen.getByRole('button', { name: 'Add a guard' });
    expect(top.closest('div')).toContainElement(screen.getByRole('heading', { name: 'Mark attendance' }));
    expect(screen.queryByText(/Can't find a guard\?/)).not.toBeInTheDocument();
    reply('GET /api/attendance', { status: 200, body: { ...ANSWER, rows: [] } });
    await userEvent.type(screen.getByRole('searchbox'), 'zz');
    expect(await screen.findByText(/Can't find a guard\?/)).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Add a guard' })).toHaveLength(2);
    await userEvent.click(screen.getAllByRole('button', { name: 'Add a guard' })[1]);
    expect(await screen.findByRole('dialog', { name: 'Add a guard' })).toBeInTheDocument();
  });

  test('supervisor: no "Add a guard"; the empty search says to ask an admin', async () => {
    startSession('t', { id: 'supervisor.demo', name: 'Sup', role: 'supervisor', company_id: 'c1' });
    reply('GET /api/attendance', { status: 200, body: { ...ANSWER, rows: [] } });
    show('/attendance?location=loc-hsr&q=zz');
    expect(await screen.findByText(/Ask an admin to add the guard\./)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add a guard' })).not.toBeInTheDocument();
  });
});

describe('Edit times uses the site shift', () => {
  const withShift = (shift_start: string, shift_end: string) =>
    reply('GET /api/locations', {
      status: 200,
      body: SITES.map((l) => (l.id === 'loc-hsr' ? { ...l, shifts: [{ shift_start, shift_end }] } : l)),
    });
  async function openSheet(name = 'Meena P') {
    show();
    await userEvent.click(await screen.findByRole('button', { name: `Edit times for ${name}` }));
    return screen.findByRole('dialog', { name: `Edit times · ${name}` });
  }
  const setTime = (sheet: HTMLElement, label: string, value: string) =>
    fireEvent.change(within(sheet).getByLabelText(label), { target: { value } });

  test('a new check-in fills the check-out with the shift end; the date is worked out', async () => {
    withShift('09:00', '18:00');
    const sheet = await openSheet();
    expect(sheet).toHaveTextContent('Shift 9:00 am – 6:00 pm');
    expect(within(sheet).queryByLabelText('Check-out date')).not.toBeInTheDocument();
    setTime(sheet, 'Check-in time', '09:10');
    expect(within(sheet).getByLabelText('Check-out time')).toHaveValue('18:00');
    expect(sheet).toHaveTextContent('Check-out: Tue 17 Nov');
  });

  test('a check-out after the shift end shows an error and blocks Save', async () => {
    withShift('09:00', '18:00');
    const sheet = await openSheet();
    setTime(sheet, 'Check-out time', '18:30');
    expect(within(sheet).getByRole('alert')).toHaveTextContent(
      'Check-out must be at or before the shift end (6:00 pm).',
    );
    await userEvent.type(within(sheet).getByLabelText('Reason'), 'Late fix');
    expect(within(sheet).getByRole('button', { name: 'Save times' })).toBeDisabled();
    await userEvent.click(within(sheet).getByRole('button', { name: 'Use shift end' }));
    expect(within(sheet).getByLabelText('Check-out time')).toHaveValue('18:00');
    expect(within(sheet).getByRole('button', { name: 'Save times' })).toBeEnabled();
  });

  test('a typed check-out stays when the check-in changes; "Still at work" clears it', async () => {
    withShift('09:00', '18:00');
    const sheet = await openSheet();
    setTime(sheet, 'Check-out time', '17:00');
    setTime(sheet, 'Check-in time', '09:30');
    expect(within(sheet).getByLabelText('Check-out time')).toHaveValue('17:00');
    await userEvent.click(within(sheet).getByRole('button', { name: 'Still at work' }));
    expect(within(sheet).getByLabelText('Check-out time')).toHaveValue('');
    expect(sheet).toHaveTextContent('No check-out: the guard is still at work.');
  });

  test('overnight shift: the check-out is on the next day, and the server works out the date', async () => {
    withShift('22:00', '06:00');
    reply('PATCH /api/attendance/times', { status: 200, body: {} });
    const sheet = await openSheet();
    setTime(sheet, 'Check-in time', '22:05');
    expect(within(sheet).getByLabelText('Check-out time')).toHaveValue('06:00');
    expect(sheet).toHaveTextContent('Check-out: Wed 18 Nov (next day)');
    await userEvent.type(within(sheet).getByLabelText('Reason'), 'Night shift fix');
    await userEvent.click(within(sheet).getByRole('button', { name: 'Save times' }));
    await waitFor(() => expect(calls('PATCH /api/attendance/times')).toHaveLength(1));
    expect(JSON.parse(calls('PATCH /api/attendance/times')[0][1].body)).toMatchObject({
      check_in: '22:05',
      check_out: '06:00',
      check_out_day: null,
    });
  });

  test('the check-out buffer from the rules moves the limit (#46)', async () => {
    withShift('09:00', '18:00');
    reply('GET /api/settings/attendance-rules', {
      status: 200,
      body: { usual_shift_enabled: false, checkin_buffer_minutes: 60, checkout_buffer_minutes: 15 },
    });
    const sheet = await openSheet();
    expect(await within(sheet).findByText(/Check-out by 6:15 pm\./)).toBeInTheDocument();
    await userEvent.type(within(sheet).getByLabelText('Reason'), 'Late fix');
    setTime(sheet, 'Check-out time', '18:15');
    expect(within(sheet).queryByRole('alert')).not.toBeInTheDocument();
    expect(within(sheet).getByRole('button', { name: 'Save times' })).toBeEnabled();
    setTime(sheet, 'Check-out time', '18:16');
    expect(within(sheet).getByRole('alert')).toHaveTextContent('Check-out must be at or before 6:15 pm.');
    expect(within(sheet).getByRole('button', { name: 'Save times' })).toBeDisabled();
  });

  test('while the rule loads: no check-out error and "Save times" is disabled', async () => {
    withShift('09:00', '18:00');
    let release: (r: Response) => void = () => {};
    // The mock from beforeEach answers all other requests.
    const slow = fetchMock.getMockImplementation() as (url: string, opts?: RequestInit) => Promise<Response>;
    fetchMock.mockImplementation((url: string, opts: RequestInit = {}) =>
      key(url, opts.method) === 'GET /api/settings/attendance-rules'
        ? new Promise<Response>((r) => (release = r))
        : slow(url, opts),
    );
    const sheet = await openSheet();
    await userEvent.type(within(sheet).getByLabelText('Reason'), 'Late fix');
    setTime(sheet, 'Check-out time', '18:10');
    expect(within(sheet).queryByRole('alert')).not.toBeInTheDocument();
    expect(within(sheet).getByRole('button', { name: 'Save times' })).toBeDisabled();
    release(new Response(JSON.stringify({ usual_shift_enabled: false, checkout_buffer_minutes: 15 })));
    await waitFor(() => expect(within(sheet).getByRole('button', { name: 'Save times' })).toBeEnabled());
    expect(within(sheet).queryByRole('alert')).not.toBeInTheDocument();
  });

  test('the attendance answer can give the check-out buffer; then the rules do not load', async () => {
    withShift('09:00', '18:00');
    reply('GET /api/attendance', { status: 200, body: { ...ANSWER, checkout_buffer_minutes: 30 } });
    const sheet = await openSheet();
    expect(sheet).toHaveTextContent('Check-out by 6:30 pm.');
    expect(calls('GET /api/settings/attendance-rules')).toHaveLength(0);
  });

  test('a site with no shift says so and has no limit', async () => {
    const sheet = await openSheet();
    expect(sheet).toHaveTextContent('No shift set for this site.');
    setTime(sheet, 'Check-out time', '23:00');
    expect(within(sheet).queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('Late tag (#46)', () => {
  test('a late check-in has an amber "Late" tag; on time and old records have none', async () => {
    reply('GET /api/attendance', {
      status: 200,
      body: {
        ...ANSWER,
        rows: [
          rec('EMP1', 'Anil Sharma', 'checked_in', { arrival: 'late' }),
          rec('EMP2', 'Meena P', 'checked_in', { arrival: 'on_time' }),
          rec('EMP3', 'Suresh K', 'completed'),
        ],
      },
    });
    show();
    await screen.findByText('Anil Sharma');
    const card = (name: string) => screen.getByText(name).closest('li')!;
    expect(within(card('Anil Sharma')).getByText('Checked in 9:04 am')).toBeInTheDocument();
    expect(within(card('Anil Sharma')).getByText('Late')).toHaveClass('bg-amber-soft', 'text-amber-text');
    expect(within(card('Meena P')).queryByText('Late')).not.toBeInTheDocument();
    expect(within(card('Suresh K')).queryByText('Late')).not.toBeInTheDocument();
  });
});

describe('old Attendance routes', () => {
  test.each([
    ['/attendance/add', 'status=not_in'],
    ['/attendance/checkout', 'status=checked_in'],
  ])('%s opens the filter %s', async (path, filter) => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
          <Where />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('url')).toHaveTextContent(`/attendance?${filter}`));
  });
});

describe('Attendance by shift', () => {
  const DAY_SHIFT = { id: 's-day', label: 'Day shift', shift_start: '08:00', shift_end: '20:00' };
  const NIGHT = { id: 's-night', label: 'Night shift', shift_start: '20:00', shift_end: '08:00' };
  const inShift = (
    employee_id: string,
    name: string,
    status: AttendanceRecord['status'],
    shift: typeof NIGHT | null,
    check_in: string,
    extra: Partial<AttendanceRecord> = {},
  ) =>
    rec(employee_id, name, status, {
      id: `r-${employee_id}-${check_in}`,
      check_in,
      check_out: status === 'completed' ? check_in : null,
      shift_id: shift?.id ?? null,
      shift_label: shift?.label ?? null,
      shift_start: shift?.shift_start ?? null,
      shift_end: shift?.shift_end ?? null,
      ...extra,
    });
  const free = (employee_id: string, name: string, default_shift_id: string | null = null) =>
    rec(employee_id, name, 'not_in', { shift_id: null, default_shift_id });
  // Six night guards with no check-in, so the night list has more than 4 cards.
  const nightGuards = ['Manoj T', 'Meera Shah', 'Nisha R', 'Om P', 'Pooja V', 'Raj M'].map((n, i) =>
    free(`EMP2${i}`, n, 's-night'),
  );
  const BY_SHIFT: AttendanceAnswer = {
    day: '2026-11-29',
    summary: { checked_in: 2, completed: 1, not_in: 7 },
    shifts: [DAY_SHIFT, NIGHT],
    usual_shift_enabled: true,
    rows: [
      inShift('EMP1', 'Ananya Rao', 'checked_in', NIGHT, '2026-11-29T14:28:00Z', { default_shift_id: 's-night' }),
      inShift('EMP5', 'Kiran S', 'completed', DAY_SHIFT, '2026-11-29T02:30:00Z', { default_shift_id: 's-night' }),
      inShift('EMP5', 'Kiran S', 'checked_in', NIGHT, '2026-11-29T14:35:00Z', { default_shift_id: 's-night' }),
      ...nightGuards,
      free('EMP9', 'Geeta W'),
    ],
    stale_open: [],
  };
  const section = (name: RegExp | string) => screen.getByRole('region', { name });
  const header = (name: RegExp) => screen.getByRole('button', { name, expanded: undefined });

  beforeEach(() => {
    // 8:32 pm IST on Sun 29 Nov 2026.
    vi.setSystemTime(new Date('2026-11-29T15:02:00Z'));
    reply('GET /api/attendance', { status: 200, body: BY_SHIFT });
  });

  test('the running shift is first and open; the ended shift and Available are folded', async () => {
    show();
    await screen.findByText('Ananya Rao');
    const regions = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'));
    expect(regions).toEqual(['Night shift', 'Day shift', 'Available']);
    const night = header(/^Night shift/);
    expect(night).toHaveAttribute('aria-expanded', 'true');
    expect(night).toHaveTextContent('Now');
    expect(night).toHaveTextContent('8:00 pm – 8:00 am');
    expect(within(night).getByText('2 checked in')).toHaveClass('text-green-text');
    expect(within(night).getByText('6 not checked in')).toHaveClass('text-amber-text');
    const day = header(/^Day shift/);
    expect(day).toHaveAttribute('aria-expanded', 'false');
    expect(day).toHaveTextContent('8:00 am – 8:00 pm · finished');
    expect(day).toHaveTextContent('1 checked out');
    expect(header(/^Available/)).toHaveAttribute('aria-expanded', 'false');
    expect(header(/^Available/)).toHaveTextContent('No usual shift');
    // The tiles still count each guard one time.
    expect(screen.getByRole('button', { name: '10 All' })).toBeInTheDocument();
    // Kiran's night record is the second shift today. Only the first 4 cards show.
    const cards = within(section('Night shift')).getAllByRole('listitem');
    expect(cards.map((c) => within(c).getByRole('strong').textContent)).toEqual([
      'Ananya Rao',
      'Kiran S2nd shift today',
      'Manoj T',
      'Meera Shah',
    ]);
    expect(within(cards[2]).getByText('Not checked in')).toHaveClass('text-amber-text');
    expect(within(cards[2]).getByRole('button', { name: 'Check in Manoj T' })).toHaveAttribute(
      'data-variant',
      'default',
    );
  });

  test('"Show N more" shows the rest; "Show less" folds them again; a header folds the list', async () => {
    show();
    await screen.findByText('Ananya Rao');
    const night = section('Night shift');
    await userEvent.click(within(night).getByRole('button', { name: 'Show 4 more' }));
    expect(within(night).getAllByRole('listitem')).toHaveLength(8);
    await userEvent.click(within(night).getByRole('button', { name: 'Show less' }));
    expect(within(night).getAllByRole('listitem')).toHaveLength(4);
    await userEvent.click(header(/^Night shift/));
    expect(header(/^Night shift/)).toHaveAttribute('aria-expanded', 'false');
    expect(within(night).queryAllByRole('listitem')).toHaveLength(0);
    await userEvent.click(header(/^Day shift/));
    const day = within(section('Day shift')).getAllByRole('listitem');
    // Kiran is at work in the night shift, so the checked-out day card has no "Check in".
    expect(within(day[0]).getByText('Kiran S')).toBeInTheDocument();
    expect(within(day[0]).queryByRole('button', { name: /Check in/ })).not.toBeInTheDocument();
  });

  test('the status filter and the search work inside each list', async () => {
    show('/attendance?location=loc-hsr&status=checked_in');
    await screen.findByText('Ananya Rao');
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual(['Night shift']);
    expect(within(section('Night shift')).getAllByRole('listitem')).toHaveLength(2);
    await userEvent.click(screen.getByRole('button', { name: '10 All' }));
    // A search opens each list with a match, also a folded list.
    await userEvent.type(screen.getByRole('searchbox'), 'geeta');
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual(['Available']);
    expect(within(section('Available')).getByText('Geeta W')).toBeInTheDocument();
  });

  test('before the start, the guards of the next shift are upcoming', async () => {
    // 7:20 pm IST.
    vi.setSystemTime(new Date('2026-11-29T13:50:00Z'));
    reply('GET /api/attendance', {
      status: 200,
      body: { ...BY_SHIFT, rows: nightGuards.slice(0, 2), summary: { checked_in: 0, completed: 0, not_in: 2 } },
    });
    show();
    await screen.findByText('Manoj T');
    const night = header(/^Night shift/);
    expect(night).toHaveTextContent('Starts 8:00 pm');
    expect(night).toHaveTextContent('2 expected');
    const card = within(section('Night shift')).getAllByRole('listitem')[0];
    expect(within(card).getByText('Not started')).toHaveClass('text-muted-foreground');
    expect(within(card).queryByText(/8:00 pm/)).not.toBeInTheDocument();
    expect(within(card).queryByText('Not checked in')).not.toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Check in Manoj T' })).toHaveAttribute('data-variant', 'outline');
  });

  test('usual shift off: a shift lists only its records and Available is open', async () => {
    reply('GET /api/attendance', { status: 200, body: { ...BY_SHIFT, usual_shift_enabled: false } });
    show();
    await screen.findByText('Ananya Rao');
    expect(within(section('Night shift')).getAllByRole('listitem')).toHaveLength(2);
    expect(header(/^Available/)).toHaveAttribute('aria-expanded', 'true');
    expect(header(/^Available/)).toHaveTextContent('No check-in today');
    expect(within(section('Available')).getAllByRole('listitem')).toHaveLength(4);
  });

  test('check-in toast names the guard, the shift and the time', async () => {
    reply('POST /api/attendance/checkin', {
      status: 200,
      body: { employee_id: 'EMP20', name: 'Manoj T', shift: NIGHT },
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/attendance?location=loc-hsr']}>
          <AppRoutes />
          <Toaster />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Check in Manoj T' }));
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Check in' }));
    expect(await screen.findByText('Manoj T checked in')).toBeInTheDocument();
    expect(screen.getByText('Night shift · 8:32 pm')).toBeInTheDocument();
  });

  test('shift names (#52): the server name, else the suggested name with " 2"; the times under it', async () => {
    const morning = { id: 's-m1', label: null, shift_start: '06:00', shift_end: '14:00' };
    const morning2 = { id: 's-m2', label: null, shift_start: '08:00', shift_end: '16:00' };
    const night = { id: 's-n', label: null, name: 'Night shift', shift_start: '20:00', shift_end: '08:00' };
    reply('GET /api/attendance', {
      status: 200,
      body: {
        ...BY_SHIFT,
        shifts: [morning, morning2, night],
        rows: [
          inShift('EMP1', 'Ananya Rao', 'checked_in', { ...night, label: 'Night shift' }, '2026-11-29T14:28:00Z'),
          inShift('EMP5', 'Kiran S', 'completed', { ...morning2, label: '' }, '2026-11-29T02:30:00Z', {
            shift_label: null,
          }),
        ],
      },
    });
    show();
    await screen.findByText('Ananya Rao');
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
      'Night shift',
      'Morning shift',
      'Morning shift 2',
    ]);
    expect(header(/^Morning shift 2/)).toHaveTextContent('8:00 am – 4:00 pm · finished');
    expect(header(/^Night shift/)).toHaveTextContent('8:00 pm – 8:00 am');
  });

  test('a site with no shifts keeps one list; only an admin gets "Add shifts"', async () => {
    reply('GET /api/attendance', { status: 200, body: { ...ANSWER, shifts: [], usual_shift_enabled: true } });
    const { unmount } = show();
    await screen.findByText('Anil Sharma');
    expect(screen.getByText('No shifts at this site yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add shifts' })).toHaveAttribute('href', '/locations/loc-hsr?shifts=1');
    expect(within(list()).getAllByRole('listitem')).toHaveLength(3);
    unmount();
    startSession('t', { id: 'supervisor.demo', name: 'Sup', role: 'supervisor', company_id: 'c1' });
    show();
    await screen.findByText('Anil Sharma');
    expect(screen.getByText('No shifts at this site yet.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Add shifts' })).not.toBeInTheDocument();
  });
  describe('an empty shift section (#53)', () => {
    const LATE = { id: 's-late', label: 'Late shift', shift_start: '22:00', shift_end: '06:00' };
    const WITH_LATE: AttendanceAnswer = { ...BY_SHIFT, shifts: [DAY_SHIFT, NIGHT, LATE] };
    const rules = (usual_shift_enabled: boolean) =>
      reply('GET /api/settings/attendance-rules', {
        status: 200,
        body: { usual_shift_enabled, checkin_buffer_minutes: 60, checkout_buffer_minutes: 15 },
      });
    const showWithToasts = () =>
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <MemoryRouter initialEntries={['/attendance?location=loc-hsr']}>
            <Attendance />
            <Toaster />
          </MemoryRouter>
        </QueryClientProvider>,
      );
    const addGuard = async () => {
      const dialog = await screen.findByRole('dialog');
      await userEvent.type(within(dialog).getByLabelText('Name'), 'Lata V');
      await userEvent.type(within(dialog).getByLabelText('Phone'), '9876543210');
      return dialog;
    };
    const body = () => JSON.parse(calls('POST /api/employees').at(-1)![1].body as string);

    beforeEach(() => {
      reply('GET /api/attendance', { status: 200, body: WITH_LATE });
    });

    test('admin: the text and "Add guards"; other sections do not change', async () => {
      show();
      await screen.findByText('Ananya Rao');
      expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
        'Night shift',
        'Late shift',
        'Day shift',
        'Available',
      ]);
      const late = section('Late shift');
      expect(within(late).getByText('No guards in this shift yet.')).toBeInTheDocument();
      const add = within(late).getByRole('button', { name: 'Add guards to Late shift' });
      expect(add).toHaveTextContent('Add guards');
      expect(add.className).toMatch(/h-11/);
      // Only the empty section has it.
      expect(screen.getAllByText('No guards in this shift yet.')).toHaveLength(1);
      await userEvent.click(header(/^Available/));
      expect(within(section('Available')).queryByText('No guards in this shift yet.')).not.toBeInTheDocument();
    });

    test('supervisor: the text only', async () => {
      startSession('t', { id: 'supervisor.demo', name: 'Sup', role: 'supervisor', company_id: 'c1' });
      show();
      await screen.findByText('Ananya Rao');
      expect(within(section('Late shift')).getByText('No guards in this shift yet.')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Add guards/ })).not.toBeInTheDocument();
    });

    test('usual shift on: the sheet has the site and this shift; the guard shows in the section at once', async () => {
      rules(true);
      reply(
        'GET /api/attendance',
        { status: 200, body: WITH_LATE },
        {
          status: 200,
          body: { ...WITH_LATE, rows: [...WITH_LATE.rows, free('EMP30', 'Lata V', 's-late')] },
        },
      );
      reply('POST /api/employees', { status: 200, body: { id: 'EMP30', name: 'Lata V' } });
      showWithToasts();
      await userEvent.click(await screen.findByRole('button', { name: 'Add guards to Late shift' }));
      const dialog = await addGuard();
      expect(within(dialog).getByText('The guard joins HSR Layout.')).toBeInTheDocument();
      expect(await within(dialog).findByRole('radio', { name: /Late shift/ })).toBeChecked();
      await userEvent.click(within(dialog).getByRole('button', { name: 'Add guard' }));
      expect(await screen.findByText('Guard added · Lata V')).toBeInTheDocument();
      expect(body()).toMatchObject({ location_id: 'loc-hsr', default_shift_id: 's-late' });
      expect(await within(section('Late shift')).findByText('Lata V')).toBeInTheDocument();
      expect(screen.queryByText('No guards in this shift yet.')).not.toBeInTheDocument();
    });

    test('usual shift off: "No check-ins" text; the sheet has the site, the hint and no shift', async () => {
      rules(false);
      reply('GET /api/attendance', { status: 200, body: { ...WITH_LATE, usual_shift_enabled: false } });
      reply('POST /api/employees', { status: 200, body: { id: 'EMP30', name: 'Lata V' } });
      show();
      await screen.findByText('Ananya Rao');
      expect(within(section('Late shift')).getByText('No check-ins in this shift yet.')).toBeInTheDocument();
      expect(screen.queryByText('No guards in this shift yet.')).not.toBeInTheDocument();
      await userEvent.click(await screen.findByRole('button', { name: 'Add guards to Late shift' }));
      const dialog = await addGuard();
      expect(within(dialog).getByText('The guard joins HSR Layout.')).toBeInTheDocument();
      expect(await within(dialog).findByText(/turn on "Usual shift for guards"/)).toBeInTheDocument();
      expect(within(dialog).queryByRole('radio')).not.toBeInTheDocument();
      await userEvent.click(within(dialog).getByRole('button', { name: 'Add guard' }));
      await waitFor(() => expect(calls('POST /api/employees')).toHaveLength(1));
      expect(body()).toEqual({ name: 'Lata V', phone: '9876543210', location_id: 'loc-hsr' });
    });

    test('"Add a guard" from the page has no shift after "Add guards"', async () => {
      rules(true);
      show();
      await userEvent.click(await screen.findByRole('button', { name: 'Add guards to Late shift' }));
      let dialog = await screen.findByRole('dialog');
      await within(dialog).findByRole('radio', { name: /Late shift/ });
      await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: 'Add a guard' }));
      dialog = await screen.findByRole('dialog');
      expect(await within(dialog).findByRole('radio', { name: 'No fixed shift' })).toBeChecked();
    });

    test('a site with shifts and no guards shows each shift with the text; no Available or No shift', async () => {
      reply('GET /api/attendance', {
        status: 200,
        body: { ...WITH_LATE, rows: [], summary: { checked_in: 0, completed: 0, not_in: 0 } },
      });
      show();
      expect(await screen.findAllByText('No guards in this shift yet.')).toHaveLength(2);
      expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
        'Night shift',
        'Late shift',
        'Day shift',
      ]);
      // The day shift ended, so it is folded. Open, it has its own text and no button.
      await userEvent.click(header(/^Day shift/));
      expect(within(section('Day shift')).getByText('Nobody checked in to this shift.')).toBeInTheDocument();
      expect(within(section('Day shift')).queryByRole('button', { name: /Add guards/ })).not.toBeInTheDocument();
      expect(screen.getAllByRole('button', { name: /^Add guards to/ })).toHaveLength(2);
    });

    test('usual shift off: an ended shift with no records has no button', async () => {
      reply('GET /api/attendance', {
        status: 200,
        body: {
          ...WITH_LATE,
          rows: [],
          usual_shift_enabled: false,
          summary: { checked_in: 0, completed: 0, not_in: 0 },
        },
      });
      show();
      expect(await screen.findAllByText('No check-ins in this shift yet.')).toHaveLength(2);
      await userEvent.click(header(/^Day shift/));
      expect(within(section('Day shift')).getByText('Nobody checked in to this shift.')).toBeInTheDocument();
      expect(within(section('Day shift')).queryByRole('button', { name: /Add guards/ })).not.toBeInTheDocument();
    });
  });
});
