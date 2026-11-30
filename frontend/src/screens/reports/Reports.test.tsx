import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import { AppRoutes } from '@/routes';

const SITES = [
  { id: 'loc-hsr', name: 'Bengaluru - HSR Layout', area: 'A', assigned_count: 3, active: 1 },
  { id: 'loc-wf', name: 'Bengaluru - Whitefield', area: 'B', assigned_count: 2, active: 1 },
];
const row = (id: string, name: string, status: string, hours: number | null = null) => ({
  day: '2026-11-17',
  employee_id: id,
  employee_name: name,
  location_id: 'loc-hsr',
  location_name: 'Bengaluru - HSR Layout',
  status,
  check_in: status === 'not_in' ? null : '2026-11-17T03:34:00Z',
  check_out: status === 'completed' ? '2026-11-17T12:32:00Z' : null,
  hours,
});
const DAY = {
  month: '2026-11',
  day: '2026-11-17',
  rows: [row('EMP1', 'Anil', 'not_in'), row('EMP2', 'Meena', 'checked_in'), row('EMP3', 'Suresh', 'completed', 9)],
};
const bucket = (records: number, completed: number) => ({
  records,
  completed,
  checked_in: records - completed,
  not_in: 0,
  avg_hours: 9,
});
const MONTH = {
  month: '2026-11',
  location_id: null,
  totals: bucket(10, 8),
  locations: [
    { ...bucket(6, 6), id: 'loc-hsr', name: 'Bengaluru - HSR Layout', area: 'A', assigned_count: 3, active: 1 },
    { ...bucket(4, 2), id: 'loc-wf', name: 'Bengaluru - Whitefield', area: 'B', assigned_count: 2, active: 1 },
  ],
  days: [],
};
const DETAIL = {
  ...MONTH,
  location_id: 'loc-hsr',
  totals: bucket(6, 6),
  days: [{ ...bucket(3, 2), not_in: 1, day: '2026-11-16' }],
};
const HISTORY = [
  { month: '2026-11', checked_in: 2, completed: 8, not_in: 0, total_records: 10 },
  { month: '2026-10', checked_in: 0, completed: 0, not_in: 0, total_records: 0 },
  { month: '2026-09', checked_in: 0, completed: 5, not_in: 0, total_records: 5 },
];

type Reply = { status: number; body: unknown };
let routes: Record<string, Reply[]>;
let fetchMock: ReturnType<typeof vi.fn>;
const key = (url: string, method = 'GET') => `${method} ${url.split('?')[0]}`;
const reply = (k: string, ...r: Reply[]) => (routes[k] = r);
const calls = (k: string) => fetchMock.mock.calls.filter(([u, o]) => key(u, o?.method) === k);

beforeEach(() => {
  // 6:00 pm IST on Tue 17 Nov 2026.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-11-17T12:30:00Z'));
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  routes = {};
  reply('GET /api/locations', { status: 200, body: SITES });
  reply('GET /api/reports/monthly', { status: 200, body: DAY });
  reply('GET /api/reports/summary', { status: 200, body: MONTH });
  reply('GET /api/reports/months', { status: 200, body: HISTORY });
  fetchMock = vi.fn(async (url: string, opts: RequestInit = {}) => {
    const list = routes[key(url, opts.method)];
    if (!list) throw new Error('No mock for ' + key(url, opts.method));
    const r = list.length > 1 ? list.shift()! : list[0];
    return new Response(typeof r.body === 'string' ? r.body : JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal('fetch', fetchMock);
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function Where() {
  const l = useLocation();
  return <output data-testid="url">{l.pathname + l.search}</output>;
}
function show(path = '/reports') {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
const lastUrl = (k: string) => calls(k).at(-1)?.[0] as string;

describe('Day', () => {
  test('tiles with counts, the status filter with no new request, avg shift, rows', async () => {
    show();
    const tiles = await screen.findByRole('group', { name: 'Filter entries by status' });
    expect(
      within(tiles)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['3 All entries', '1 Checked in', '1 Checked out', '1 Not checked in']);
    expect(screen.getByText('3 guards · 3 entries')).toBeInTheDocument();
    expect(screen.getByText('Avg shift 9.0 h')).toBeInTheDocument();
    expect(screen.getByText('9:04 am – 6:02 pm · 9.0 h')).toHaveClass('text-muted-foreground');
    expect(lastUrl('GET /api/reports/monthly')).toContain('location_id=loc-hsr');
    const loads = calls('GET /api/reports/monthly').length;
    await userEvent.click(within(tiles).getByRole('button', { name: '1 Not checked in' }));
    expect(screen.getByText('1 entry · not checked in')).toBeInTheDocument();
    expect(screen.queryByText('Meena')).not.toBeInTheDocument();
    expect(calls('GET /api/reports/monthly')).toHaveLength(loads);
    expect(screen.getByTestId('url')).toHaveTextContent('status=not_in');
  });

  test('the tabs: the selected tab is pressed', async () => {
    show();
    const tabs = await screen.findByRole('group', { name: 'Report type' });
    expect(within(tabs).getByRole('button', { name: 'Day' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(within(tabs).getByRole('button', { name: 'Month' }));
    expect(within(tabs).getByRole('button', { name: 'Month' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(tabs).getByRole('button', { name: 'Day' })).toHaveAttribute('aria-pressed', 'false');
  });

  test('the search finds a name or a guard ID with no new request', async () => {
    show();
    await screen.findByText('Anil');
    const loads = calls('GET /api/reports/monthly').length;
    const search = screen.getByRole('searchbox', { name: 'Search guards by name or guard ID' });
    await userEvent.type(search, 'meena');
    expect(screen.getByText('1 entry found')).toBeInTheDocument();
    expect(screen.queryByText('Anil')).not.toBeInTheDocument();
    await userEvent.clear(search);
    await userEvent.type(search, 'emp3');
    expect(screen.getByText('Suresh')).toBeInTheDocument();
    expect(screen.queryByText('Meena')).not.toBeInTheDocument();
    await userEvent.type(search, '9');
    expect(screen.getByRole('heading', { name: 'No guards match "emp39"' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(search).toHaveValue('');
    expect(screen.getByText('3 guards · 3 entries')).toBeInTheDocument();
    expect(calls('GET /api/reports/monthly')).toHaveLength(loads);
  });

  test('the date and the site change the request', async () => {
    show();
    await screen.findByText('Anil');
    fireEvent.change(screen.getByLabelText('Change date, now Tue 17 Nov'), { target: { value: '2026-11-16' } });
    await waitFor(() => expect(lastUrl('GET /api/reports/monthly')).toContain('day=2026-11-16'));
    await userEvent.click(screen.getByRole('button', { name: 'Change site, now HSR Layout' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('radio', { name: /Whitefield/ }));
    await waitFor(() => expect(lastUrl('GET /api/reports/monthly')).toContain('location_id=loc-wf'));
  });

  test('empty states: no guards today, a future day, a past day', async () => {
    reply('GET /api/reports/monthly', { status: 200, body: { ...DAY, rows: [] } });
    const { unmount } = show();
    expect(await screen.findByRole('heading', { name: 'No guards at this site' })).toBeInTheDocument();
    unmount();
    show('/reports?date=2026-11-20');
    expect(await screen.findByRole('heading', { name: 'No attendance for this day yet' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Go to today' }));
    await waitFor(() => expect(screen.getByTestId('url')).not.toHaveTextContent('date='));
  });

  test('errors: 403 has no "Try again"; 500 has "Try again" and keeps the filters', async () => {
    reply('GET /api/reports/monthly', { status: 403, body: { detail: 'No access' } });
    const { unmount } = show();
    expect(await screen.findByRole('heading', { name: 'No access to this site' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
    unmount();
    reply('GET /api/reports/monthly', { status: 500, body: { detail: 'x' } }, { status: 200, body: DAY });
    show('/reports?date=2026-11-16');
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByRole('heading')).toHaveTextContent('Something went wrong');
    expect(alert).toHaveTextContent('Please try again.');
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    await screen.findByText('Anil');
    expect(lastUrl('GET /api/reports/monthly')).toContain('day=2026-11-16');
  });
});

describe('Month and site detail', () => {
  test('the summary numbers one time; a site card opens the detail; a day opens the Day tab', async () => {
    reply('GET /api/reports/summary', { status: 200, body: MONTH }, { status: 200, body: DETAIL });
    show('/reports?tab=month');
    const summary = await screen.findByRole('region', { name: 'Month summary' });
    expect(summary).toHaveTextContent('8 of 10 completed');
    expect(summary).toHaveTextContent('80%');
    expect(summary).toHaveTextContent('2 open · avg shift 9.0 h');
    await userEvent.click(screen.getByRole('link', { name: /HSR Layout/ }));
    expect(await screen.findByRole('heading', { name: 'HSR Layout' })).toBeInTheDocument();
    expect(lastUrl('GET /api/reports/summary')).toContain('location_id=loc-hsr');
    const day = await screen.findByRole('button', { name: /16 Mon/ });
    expect(day).toHaveTextContent('3 of 3 present');
    expect(day).toHaveTextContent('2 checked out · 1 checked in · 1 not checked in');
    expect(screen.getByRole('link', { name: 'Back to Reports' })).toHaveAttribute(
      'href',
      '/reports?tab=month&month=2026-11',
    );
    await userEvent.click(day);
    await waitFor(() => expect(screen.getByTestId('url')).toHaveTextContent('/reports?date=2026-11-16&site=loc-hsr'));
  });

  test('no records: "Go to this month" for an earlier month', async () => {
    reply('GET /api/reports/summary', { status: 200, body: { ...MONTH, month: '2026-10', totals: bucket(0, 0) } });
    show('/reports?tab=month&month=2026-10');
    expect(await screen.findByRole('heading', { name: 'No attendance this month' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Go to this month' })).toBeInTheDocument();
  });
});

describe('History and Excel', () => {
  test('history rows; no download for a month with no records', async () => {
    show('/reports?tab=history');
    expect(await screen.findByText('In progress')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download October 2026 as Excel' })).toBeDisabled();
    // "x / y": amber with open entries, green when all are completed. Screen readers get full words.
    expect(screen.getByText('8 / 10').parentElement).toHaveClass('text-amber-text');
    expect(screen.getByText('5 / 5').parentElement).toHaveClass('text-green-text');
    expect(screen.getByText('8 of 10 entries completed')).toHaveClass('sr-only');
    expect(screen.getByText('No records')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Excel' })).toBeNull();
    reply('GET /api/reports/export.xlsx', { status: 200, body: 'xlsx' });
    await userEvent.click(screen.getByRole('button', { name: 'Download November 2026 as Excel' }));
    await waitFor(() => expect(calls('GET /api/reports/export.xlsx')).toHaveLength(1));
    expect(lastUrl('GET /api/reports/export.xlsx')).toBe('/api/reports/export.xlsx?month=2026-11');
  });

  test('Excel for the day: disabled with no records; a failure shows a banner', async () => {
    reply('GET /api/reports/export.xlsx', { status: 500, body: { detail: 'x' } });
    show();
    const excel = await screen.findByRole('button', { name: 'Excel' });
    // White, as the date and site buttons. 40 px high: the collaborator chose this height.
    expect(excel).toHaveClass('h-10', 'bg-card');
    await waitFor(() => expect(excel).toBeEnabled());
    await userEvent.click(excel);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not download the Excel file.');
    expect(lastUrl('GET /api/reports/export.xlsx')).toContain('day=2026-11-17');
  });
});

describe('Reports by shift', () => {
  const DAY_S = { shift_id: 's-day', shift_label: 'Day shift', shift_start: '08:00', shift_end: '20:00' };
  const NIGHT_S = { shift_id: 's-night', shift_label: 'Night shift', shift_start: '20:00', shift_end: '08:00' };
  const inShift = (id: string, name: string, status: string, s: object, checkIn: string) => ({
    ...row(id, name, status, status === 'completed' ? 12 : null),
    ...s,
    check_in: checkIn,
  });
  const BY_SHIFT = {
    ...DAY,
    rows: [
      inShift('EMP1', 'Kiran S', 'completed', NIGHT_S, '2026-11-17T14:35:00Z'),
      inShift('EMP1', 'Kiran S', 'completed', DAY_S, '2026-11-17T02:32:00Z'),
      ...['Arjun', 'Bala', 'Chitra', 'Dev', 'Esha'].map((n, i) =>
        inShift(`EMP${10 + i}`, n, 'completed', DAY_S, '2026-11-17T02:40:00Z'),
      ),
      { ...row('EMP9', 'Manoj T', 'not_in'), shift_id: null },
      { ...row('EMP8', 'Old Record', 'completed', 9), shift_id: null },
    ],
  };

  test('Day: one group for each shift in time order, then Available and No shift; show more and less', async () => {
    reply('GET /api/reports/monthly', { status: 200, body: BY_SHIFT });
    show();
    await screen.findByText('Arjun');
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
      'Day shift',
      'Night shift',
      'Available',
      'No shift',
    ]);
    const day = screen.getByRole('region', { name: 'Day shift' });
    expect(within(day).getByRole('button', { name: /^Day shift/ })).toHaveTextContent('6 checked out');
    expect(within(day).getAllByRole('listitem')).toHaveLength(4);
    await userEvent.click(within(day).getByRole('button', { name: 'Show 2 more' }));
    expect(within(day).getAllByRole('listitem')).toHaveLength(6);
    expect(within(day).getByRole('button', { name: 'Show less' })).toBeInTheDocument();
    // Kiran's night entry is the second entry of the day.
    expect(within(screen.getByRole('region', { name: 'Night shift' })).getByText('2nd shift')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Available' })).getByText('Manoj T')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'No shift' })).getByText('Old Record')).toBeInTheDocument();
    // The status filter works inside each group.
    await userEvent.click(screen.getByRole('button', { name: /1 Not checked in/ }));
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual(['Available']);
  });

  test('Day: an old entry with no shift name gets the suggested name (#52); the times show under it', async () => {
    reply('GET /api/reports/monthly', {
      status: 200,
      body: {
        ...DAY,
        rows: [
          inShift('EMP1', 'Kiran S', 'completed', { ...NIGHT_S, shift_label: null }, '2026-11-17T14:35:00Z'),
          inShift('EMP2', 'Arjun', 'completed', DAY_S, '2026-11-17T02:40:00Z'),
        ],
      },
    });
    show();
    await screen.findByText('Kiran S');
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
      'Day shift',
      'Night shift',
    ]);
    const night = screen.getByRole('region', { name: 'Night shift' });
    expect(within(night).getByRole('button', { name: /^Night shift/ })).toHaveTextContent('8:00 pm – 8:00 am');
  });

  test('Day, usual shift on: a guard with no entry goes under the usual shift; else Available', async () => {
    const rows = [
      ...BY_SHIFT.rows,
      { ...row('EMP7', 'Usha N', 'not_in'), shift_id: null, default_shift_id: 's-night' },
      { ...row('EMP6', 'Tara K', 'not_in'), shift_id: null, default_shift_id: 's-gone' },
    ];
    reply('GET /api/reports/monthly', { status: 200, body: { ...BY_SHIFT, rows, usual_shift_enabled: true } });
    const { unmount } = show();
    const night = await screen.findByRole('region', { name: 'Night shift' });
    expect(within(night).getByText('Usha N')).toBeInTheDocument();
    expect(within(night).getByRole('button', { name: /^Night shift/ })).toHaveTextContent('1 not checked in');
    const available = screen.getByRole('region', { name: 'Available' });
    expect(within(available).getByText('Tara K')).toBeInTheDocument();
    expect(within(available).getByRole('button', { name: /^Available/ })).toHaveTextContent('No usual shift');
    expect(within(available).queryByText('Usha N')).not.toBeInTheDocument();
    unmount();
    // Usual shift off: the guard is Available.
    reply('GET /api/reports/monthly', { status: 200, body: { ...BY_SHIFT, rows, usual_shift_enabled: false } });
    show();
    const off = await screen.findByRole('region', { name: 'Available' });
    expect(within(off).getByText('Usha N')).toBeInTheDocument();
    expect(within(off).getByRole('button', { name: /^Available/ })).toHaveTextContent('No check-in that day');
  });

  test('site detail: a result chip and one line for each shift; a bar only with "expected"', async () => {
    const shift = (
      id: string,
      label: string,
      start: string,
      end: string,
      completed: number,
      expected: number | null,
    ) => ({
      shift_id: id,
      label,
      shift_start: start,
      shift_end: end,
      records: completed,
      completed,
      checked_in: 0,
      not_in: expected === null ? 0 : Math.max(0, expected - completed),
      expected,
    });
    const days = [
      {
        ...bucket(18, 18),
        not_in: 2,
        day: '2026-11-16',
        shifts: [
          shift('s-day', 'Day shift', '08:00', '20:00', 10, 10),
          shift('s-night', 'Night shift', '20:00', '08:00', 8, 10),
        ],
      },
      { ...bucket(10, 10), day: '2026-11-15', shifts: [shift('s-day', 'Day shift', '08:00', '20:00', 10, null)] },
      ...Array.from({ length: 7 }, (_, i) => ({ ...bucket(1, 1), day: `2026-11-0${i + 1}`, shifts: [] })),
    ];
    reply('GET /api/reports/summary', { status: 200, body: { ...DETAIL, days, usual_shift_enabled: true } });
    show('/reports/sites/loc-hsr?month=2026-11');
    const first = await screen.findByRole('button', { name: /Mon 16 Nov/ });
    expect(within(first).getByText('2 not checked in')).toHaveClass('text-amber-text');
    expect(first).toHaveTextContent('Night shift8:00 pm – 8:00 am8 of 10');
    expect(first).toHaveTextContent('Day shift8:00 am – 8:00 pm10 of 10');
    const second = screen.getByRole('button', { name: /Sun 15 Nov/ });
    expect(within(second).getByText('All checked out')).toHaveClass('text-green-text');
    expect(second).toHaveTextContent('10 checked out');
    expect(second).not.toHaveTextContent(' of ');
    // 9 days: the first 7 show.
    await userEvent.click(screen.getByRole('button', { name: 'Show 2 more days' }));
    expect(screen.getByRole('button', { name: 'Show less' })).toBeInTheDocument();
  });
});

describe('Buffer time (#46)', () => {
  test('Day: a "Late" tag, a billed line when the billed times differ, and "· N late"', async () => {
    reply('GET /api/reports/monthly', {
      status: 200,
      body: {
        ...DAY,
        rows: [
          row('EMP1', 'Anil', 'not_in'),
          // On time: checked in 9:04 am, billed from the shift start 9:00 am.
          {
            ...row('EMP2', 'Meena', 'completed', 9),
            arrival: 'on_time',
            billed_check_in: '2026-11-17T03:30:00Z',
            billed_check_out: '2026-11-17T12:30:00Z',
          },
          // Late, billed times the same as the real times.
          {
            ...row('EMP3', 'Suresh', 'checked_in'),
            arrival: 'late',
            billed_check_in: '2026-11-17T03:34:00Z',
            billed_check_out: null,
          },
        ],
      },
    });
    show();
    expect(await screen.findByText('3 guards · 3 entries · 1 late')).toBeInTheDocument();
    const meena = screen.getByText('Meena').closest('li')!;
    expect(within(meena).getByText('9:04 am – 6:02 pm · 9.0 h')).toBeInTheDocument();
    expect(within(meena).getByText('Billed 9:00 am – 6:00 pm')).toBeInTheDocument();
    expect(within(meena).queryByText('Late')).not.toBeInTheDocument();
    const suresh = screen.getByText('Suresh').closest('li')!;
    expect(within(suresh).getByText('Late')).toHaveClass('text-amber-text');
    expect(within(suresh).queryByText(/Billed/)).not.toBeInTheDocument();
  });

  test('Day: an older server with no buffer fields shows no tag and no billed line', async () => {
    show();
    expect(await screen.findByText('3 guards · 3 entries')).toBeInTheDocument();
    expect(screen.queryByText('Late')).not.toBeInTheDocument();
    expect(screen.queryByText(/Billed/)).not.toBeInTheDocument();
  });
});
