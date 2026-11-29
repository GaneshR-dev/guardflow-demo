import { describe, expect, test } from 'vitest';
import type { AttendanceRecord, SiteShift } from '@/types/api';
import { minutesInto, nthShiftTag, sectionCounts, shiftPhase, shiftSections } from './shiftGroups';

const DAY: SiteShift = { id: 's-day', label: 'Day shift', shift_start: '08:00', shift_end: '20:00' };
const NIGHT: SiteShift = { id: 's-night', label: 'Night shift', shift_start: '20:00', shift_end: '08:00' };
const SHIFTS = [DAY, NIGHT];
const at = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number);
  return h * 60 + m;
};

// A guard with no record today.
const free = (id: string, name: string, def: string | null = null): AttendanceRecord => ({
  id: null,
  employee_id: id,
  name,
  location_id: 'loc',
  status: 'not_in',
  check_in: null,
  check_out: null,
  shift_id: null,
  default_shift_id: def,
});
// A record of a guard in a shift.
const rec = (
  id: string,
  name: string,
  status: 'checked_in' | 'completed',
  shift: SiteShift | null,
  checkIn: string,
  def: string | null = null,
): AttendanceRecord => ({
  id: `r-${id}-${checkIn}`,
  employee_id: id,
  name,
  location_id: 'loc',
  status,
  check_in: checkIn,
  check_out: status === 'completed' ? checkIn : null,
  shift_id: shift?.id ?? null,
  shift_label: shift?.label ?? null,
  shift_start: shift?.shift_start ?? null,
  shift_end: shift?.shift_end ?? null,
  default_shift_id: def,
});

const names = (s: { items: { row: AttendanceRecord }[] }) => s.items.map((i) => i.row.name);

describe('shiftPhase', () => {
  test('a day shift and an overnight shift through the day', () => {
    expect(shiftPhase(DAY, at('07:00'))).toBe('upcoming');
    expect(shiftPhase(DAY, at('08:00'))).toBe('now');
    expect(shiftPhase(DAY, at('20:00'))).toBe('ended');
    expect(shiftPhase(NIGHT, at('19:59'))).toBe('upcoming');
    expect(shiftPhase(NIGHT, at('20:32'))).toBe('now');
    // The night shift that started yesterday at 8:00 pm still runs at 2:00 am.
    expect(shiftPhase(NIGHT, at('02:00'))).toBe('now');
    expect(shiftPhase(NIGHT, at('09:00'))).toBe('upcoming');
  });

  test('minutesInto counts from 00:00 on the attendance day', () => {
    expect(minutesInto('2026-11-29', new Date(2026, 10, 29, 20, 32))).toBe(at('20:32'));
    expect(minutesInto('2026-11-28', new Date(2026, 10, 29, 1, 0))).toBe(24 * 60 + 60);
  });
});

describe('shiftSections, usual shift on', () => {
  const rows = [
    rec('E1', 'Ananya Rao', 'checked_in', NIGHT, '2026-11-29T14:28:00Z', 's-night'),
    rec('E2', 'Kiran S', 'completed', DAY, '2026-11-29T02:30:00Z', 's-night'),
    rec('E2', 'Kiran S', 'checked_in', NIGHT, '2026-11-29T14:35:00Z', 's-night'),
    rec('E3', 'Divya L', 'completed', DAY, '2026-11-29T02:40:00Z', 's-day'),
    free('E4', 'Manoj T', 's-night'),
    free('E5', 'Geeta W'),
    free('E6', 'Old Shift Guard', 's-gone'),
  ];

  test('8:32 pm: the running night shift first and open, the day shift folded, then Available', () => {
    const s = shiftSections({ rows, shifts: SHIFTS, usualShift: true, now: at('20:32') });
    expect(s.map((x) => [x.key, x.phase ?? null, x.open])).toEqual([
      ['s-night', 'now', true],
      ['s-day', 'ended', false],
      ['available', null, false],
    ]);
    // The night list has its records and the usual-shift guards with no night record, by name.
    expect(names(s[0])).toEqual(['Ananya Rao', 'Kiran S', 'Manoj T']);
    expect(s[0].items.find((i) => i.row.name === 'Manoj T')).toMatchObject({
      upcoming: false,
      row: { status: 'not_in' },
    });
    // Kiran's night record is the second record today.
    expect(s[0].items.find((i) => i.row.name === 'Kiran S')!.nth).toBe(2);
    expect(names(s[1])).toEqual(['Divya L', 'Kiran S']);
    // A usual shift that is not an active shift of the site: the guard is Available.
    expect(names(s[2])).toEqual(['Geeta W', 'Old Shift Guard']);
    expect(sectionCounts(s[0].items)).toEqual({ checked_in: 2, completed: 0, not_in: 1, upcoming: 0 });
  });

  test('7:20 pm: the night guards are upcoming', () => {
    const s = shiftSections({
      rows: [free('E4', 'Manoj T', 's-night')],
      shifts: SHIFTS,
      usualShift: true,
      now: at('19:20'),
    });
    expect(s.map((x) => [x.key, x.phase])).toEqual([
      ['s-day', 'now'],
      ['s-night', 'upcoming'],
    ]);
    expect(s[1].open).toBe(true);
    expect(s[1].items[0].upcoming).toBe(true);
    expect(sectionCounts(s[1].items)).toEqual({ checked_in: 0, completed: 0, not_in: 1, upcoming: 1 });
  });

  test('2:00 am: the night shift that started yesterday is first', () => {
    const s = shiftSections({ rows: [], shifts: SHIFTS, usualShift: true, now: at('02:00') });
    expect(s.map((x) => [x.key, x.phase])).toEqual([
      ['s-night', 'now'],
      ['s-day', 'upcoming'],
    ]);
  });
});

describe('shiftSections, usual shift off', () => {
  test('a shift lists only its records; Available is open; old records go in "No shift"', () => {
    const rows = [
      rec('E1', 'Ananya Rao', 'checked_in', NIGHT, '2026-11-29T14:28:00Z', 's-night'),
      free('E4', 'Manoj T', 's-night'),
      rec('E9', 'Ravi K', 'completed', null, '2026-11-29T03:00:00Z'),
    ];
    const s = shiftSections({ rows, shifts: SHIFTS, usualShift: false, now: at('20:32') });
    expect(s.map((x) => [x.key, x.open])).toEqual([
      ['s-night', true],
      ['s-day', false],
      ['available', true],
      ['none', false],
    ]);
    expect(names(s[0])).toEqual(['Ananya Rao']);
    expect(names(s[2])).toEqual(['Manoj T']);
    expect(names(s[3])).toEqual(['Ravi K']);
  });

  test('a "not_in" placeholder with a record ID and no shift is Available, not "No shift"', () => {
    const placeholder = { ...free('E4', 'Manoj T'), id: 'r-placeholder' };
    const s = shiftSections({ rows: [placeholder], shifts: SHIFTS, usualShift: false, now: at('20:32') });
    expect(s.map((x) => x.key)).toEqual(['s-night', 's-day', 'available']);
    // With the usual shift on, the placeholder goes to the usual shift.
    const on = shiftSections({
      rows: [{ ...placeholder, default_shift_id: 's-night' }],
      shifts: SHIFTS,
      usualShift: true,
      now: at('20:32'),
    });
    expect(names(on[0])).toEqual(['Manoj T']);
    expect(on.map((x) => x.key)).toEqual(['s-night', 's-day']);
  });

  test('a record of a shift that an admin removed today keeps its own section from the copy', () => {
    const gone: SiteShift = { id: 's-gone', label: 'Evening', shift_start: '16:00', shift_end: '22:00' };
    const s = shiftSections({
      rows: [rec('E1', 'Ananya Rao', 'checked_in', gone, '2026-11-29T10:30:00Z')],
      shifts: [DAY],
      usualShift: false,
      now: at('17:00'),
    });
    expect(s.map((x) => [x.key, x.shift?.label, x.phase])).toEqual([
      ['s-day', 'Day shift', 'now'],
      ['s-gone', 'Evening', 'now'],
    ]);
  });
});

test('nthShiftTag', () => {
  expect(nthShiftTag(0)).toBeUndefined();
  expect(nthShiftTag(1)).toBeUndefined();
  expect(nthShiftTag(2)).toBe('2nd shift today');
  expect(nthShiftTag(3, false)).toBe('3rd shift');
});
