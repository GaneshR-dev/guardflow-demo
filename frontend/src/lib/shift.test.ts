import { describe, expect, test } from 'vitest';
import {
  addDay,
  billedText,
  checkoutNextDay,
  clock,
  endsNextDay,
  shiftFor,
  shiftProblem,
  shiftRowsBody,
  shiftRowsProblem,
} from './shift';

const DAY_SHIFT = [{ shift_start: '09:00', shift_end: '18:00' }];
const NIGHT = [{ shift_start: '22:00', shift_end: '06:00' }];

describe('shiftFor (the same rule as the server)', () => {
  test('no shift', () => {
    expect(shiftFor([], '09:00')).toBeNull();
  });

  test('day shift, also for an early check-in', () => {
    expect(shiftFor(DAY_SHIFT, '08:40')).toMatchObject({ start: 540, end: 1080, endHHMM: '18:00' });
  });

  test('overnight shift: a check-in after midnight belongs to the evening before', () => {
    expect(shiftFor(NIGHT, '22:10')).toMatchObject({ start: 1320, end: 1320 + 480 });
    expect(shiftFor(NIGHT, '01:00')).toMatchObject({ start: -120, end: 360 });
  });

  test('two shifts: the nearest start; a tie goes to the earlier start', () => {
    const two = [
      { shift_start: '06:00', shift_end: '14:00' },
      { shift_start: '14:00', shift_end: '22:00' },
    ];
    expect(shiftFor(two, '13:50')?.endHHMM).toBe('22:00');
    expect(shiftFor(two, '10:00')?.endHHMM).toBe('14:00');
  });
});

describe('shiftProblem and the check-out day', () => {
  test('check-out at the end is fine; one minute later is not', () => {
    const s = shiftFor(DAY_SHIFT, '09:00');
    expect(shiftProblem(s, '09:00', '18:00')).toBeNull();
    expect(shiftProblem(s, '09:00', '18:01')).toBe('check_out_after_end');
    expect(shiftProblem(s, '09:00', '')).toBeNull();
  });

  test('check-in after the shift end', () => {
    expect(shiftProblem(shiftFor(DAY_SHIFT, '18:30'), '18:30', '')).toBe('check_in_after_end');
  });

  test('overnight: next-day check-out up to the end', () => {
    const s = shiftFor(NIGHT, '22:05');
    expect(checkoutNextDay('22:05', '05:50')).toBe(true);
    expect(shiftProblem(s, '22:05', '05:50')).toBeNull();
    expect(shiftProblem(s, '22:05', '06:30')).toBe('check_out_after_end');
  });

  test('no shift: no limit', () => {
    expect(shiftProblem(null, '09:00', '23:00')).toBeNull();
  });

  test('the check-out buffer moves the limit: at the end + buffer is fine, one minute later is not', () => {
    const s = shiftFor(DAY_SHIFT, '09:00');
    expect(shiftProblem(s, '09:00', '18:15', 15)).toBeNull();
    expect(shiftProblem(s, '09:00', '18:16', 15)).toBe('check_out_after_end');
    const n = shiftFor(NIGHT, '22:05');
    expect(shiftProblem(n, '22:05', '07:00', 60)).toBeNull();
    expect(shiftProblem(n, '22:05', '07:01', 60)).toBe('check_out_after_end');
    // The buffer does not change the check-in rule.
    expect(shiftProblem(shiftFor(DAY_SHIFT, '18:30'), '18:30', '', 60)).toBe('check_in_after_end');
  });

  test('helpers', () => {
    expect(clock(-120)).toBe('22:00');
    expect(clock(1800)).toBe('06:00');
    expect(addDay('2026-11-30')).toBe('2026-12-01');
  });
});

describe('shiftRowsProblem', () => {
  const row = (start: string, end: string, key = 0) => ({ key, start, end });
  test('empty rows are not shifts', () => {
    expect(shiftRowsProblem([])).toBeNull();
    expect(shiftRowsProblem([row('', '')])).toBeNull();
    expect(shiftRowsProblem([row('09:00', '18:00'), row('22:00', '06:00')])).toBeNull();
  });
  test('each rule names the row', () => {
    expect(shiftRowsProblem([row('09:00', '')])).toEqual({ row: 0, text: 'Add both times for shift 1, or remove it.' });
    expect(shiftRowsProblem([row('09:00', '18:00'), row('09:00', '09:00')])?.row).toBe(1);
    expect(shiftRowsProblem([row('09:00', '18:00'), row('09:00', '18:00')])?.text).toBe(
      'Shift 2 is the same as shift 1.',
    );
    expect(shiftRowsProblem(Array.from({ length: 6 }, (_, i) => row(`0${i}:00`, `0${i}:30`)))?.text).toBe(
      'A site can have 5 shifts or fewer.',
    );
  });
  test('the body has only the filled rows and keeps the labels', () => {
    expect(shiftRowsBody([{ key: 1, label: 'Day', start: '09:00', end: '18:00' }, row('', '')])).toEqual([
      { label: 'Day', shift_start: '09:00', shift_end: '18:00' },
    ]);
    expect(endsNextDay('22:00', '06:00')).toBe(true);
    expect(endsNextDay('09:00', '18:00')).toBe(false);
  });
});

describe('billedText', () => {
  // 8:15 pm and 8:00 am IST.
  const IN = '2026-11-17T14:45:00Z';
  const OUT = '2026-11-18T02:30:00Z';
  test('null when the billed times are the same as the real times, or not known', () => {
    expect(billedText({ check_in: IN, check_out: OUT, billed_check_in: IN, billed_check_out: OUT })).toBeNull();
    expect(billedText({ check_in: IN, check_out: OUT })).toBeNull();
    expect(billedText({ check_in: null, check_out: null, billed_check_in: null })).toBeNull();
  });
  test('a different billed check-in or check-out', () => {
    const start = '2026-11-17T14:30:00Z';
    expect(billedText({ check_in: IN, check_out: OUT, billed_check_in: start, billed_check_out: OUT })).toBe(
      'Billed 8:00 pm – 8:00 am',
    );
    expect(
      billedText({ check_in: IN, check_out: '2026-11-18T03:00:00Z', billed_check_in: IN, billed_check_out: OUT }),
    ).toBe('Billed 8:15 pm – 8:00 am');
    expect(billedText({ check_in: IN, check_out: null, billed_check_in: start, billed_check_out: null })).toBe(
      'Billed from 8:00 pm',
    );
  });
});
