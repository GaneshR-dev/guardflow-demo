import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { startSession } from '@/auth/session';
import type { Employee, Location } from '@/types/api';
import { GuardSheet } from './GuardSheet';

const SITES: Location[] = [
  {
    id: 'loc-kor',
    name: 'Bengaluru - Koramangala',
    area: 'A',
    assigned_count: 3,
    active: 1,
    shifts: [
      { id: 's-night', label: 'Night shift', shift_start: '22:00', shift_end: '06:00' },
      { id: 's-morning', label: 'Morning shift', shift_start: '06:00', shift_end: '14:00' },
      { id: 's-noon', label: null, shift_start: '14:00', shift_end: '22:00' },
    ],
  },
  { id: 'loc-hsr', name: 'Bengaluru - HSR Layout', area: 'B', assigned_count: 2, active: 1, shifts: [] },
];
const KIRAN: Employee = {
  id: 'EMP1054',
  name: 'Kiran S',
  phone: '9845000000',
  role: 'guard',
  location_id: 'loc-kor',
  active: 1,
  default_shift_id: 's-noon',
};

type Reply = { status: number; body: unknown };
let routes: Record<string, Reply>;
let fetchMock: ReturnType<typeof vi.fn>;
const key = (url: string, method = 'GET') => `${method} ${url.split('?')[0]}`;
const body = (k: string) => JSON.parse(fetchMock.mock.calls.find(([u, o]) => key(u, o?.method) === k)![1].body);

beforeEach(() => {
  startSession('t', { id: 'admin.demo', name: 'Admin', role: 'admin', company_id: 'c1' });
  routes = { 'GET /api/settings/attendance-rules': { status: 200, body: { usual_shift_enabled: true } } };
  fetchMock = vi.fn(async (url: string, opts: RequestInit = {}) => {
    const r = routes[key(url, opts.method)];
    if (!r) throw new Error('No mock for ' + key(url, opts.method));
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

function show(props: Partial<Parameters<typeof GuardSheet>[0]> = {}) {
  const onSaved = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <GuardSheet open sites={SITES} onClose={() => {}} onSaved={onSaved} {...props} />
    </QueryClientProvider>,
  );
  return onSaved;
}
const shiftGroup = () => screen.findByRole('radiogroup', { name: 'Usual shift (optional)' });

describe('GuardSheet usual shift', () => {
  test('lists the shifts of the site in time order, then "No fixed shift"; saves the choice', async () => {
    routes['PATCH /api/employees/EMP1054'] = { status: 200, body: { id: 'EMP1054' } };
    const onSaved = show({ guard: KIRAN });
    const group = await shiftGroup();
    expect(
      within(group)
        .getAllByRole('radio')
        .map((r) => r.closest('label')!.textContent),
    ).toEqual([
      'Morning shift6:00 am – 2:00 pm',
      'Afternoon shift2:00 pm – 10:00 pm',
      'Night shift10:00 pm – 6:00 am',
      'No fixed shift',
    ]);
    expect(within(group).getByRole('radio', { name: /^Afternoon shift/ })).toBeChecked();
    expect(screen.getByText('The guard can still check in to any shift.')).toBeInTheDocument();
    await userEvent.click(within(group).getByRole('radio', { name: /Night shift/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(body('PATCH /api/employees/EMP1054')).toMatchObject({ location_id: 'loc-kor', default_shift_id: 's-night' });
  });

  test('a new guard starts with "No fixed shift"; a new site clears the choice', async () => {
    show({ defaultSite: 'loc-kor' });
    const group = await shiftGroup();
    expect(within(group).getByRole('radio', { name: 'No fixed shift' })).toBeChecked();
    await userEvent.click(within(group).getByRole('radio', { name: /Morning shift/ }));
    await userEvent.selectOptions(screen.getByLabelText('Site'), 'loc-hsr');
    // HSR Layout has no shifts, so the field hides.
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Site'), 'loc-kor');
    expect(within(await shiftGroup()).getByRole('radio', { name: 'No fixed shift' })).toBeChecked();
  });

  test('the field hides when the usual shift rule is off', async () => {
    routes['GET /api/settings/attendance-rules'] = { status: 200, body: { usual_shift_enabled: false } };
    routes['PATCH /api/employees/EMP1054'] = { status: 200, body: { id: 'EMP1054' } };
    const onSaved = show({ guard: KIRAN });
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText('Phone'));
    await userEvent.type(screen.getByLabelText('Phone'), '9845000001');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    // The guard keeps the usual shift that the server has.
    expect(body('PATCH /api/employees/EMP1054')).not.toHaveProperty('default_shift_id');
  });

  test('a 400 shows the server text above Save and keeps the choice', async () => {
    routes['PATCH /api/employees/EMP1054'] = { status: 400, body: { detail: 'This shift is not at this site.' } };
    show({ guard: KIRAN });
    const group = await shiftGroup();
    await userEvent.click(within(group).getByRole('radio', { name: /Morning shift/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('This shift is not at this site.');
    expect(alert.compareDocumentPosition(screen.getByRole('button', { name: 'Save' }))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(within(group).getByRole('radio', { name: /Morning shift/ })).toBeChecked();
  });
});
