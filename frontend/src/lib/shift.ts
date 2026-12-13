// The shift rule for time edits. The server has the same rule (shift_window() in
// backend/demo_app.py) and checks it again. Times are IST "HH:MM". Minutes count from 00:00 on the
// record day, so a value can be below 0 (the day before) or above 1440 (the next day).
import type { Shift } from '@/types/api';
import { fmtShift, fmtTime } from './format';
import { displayNames, MAX_SHIFT_NAME, ownName, suggestShiftName } from './shiftNames';

export { displayNames, MAX_SHIFT_NAME, suggestShiftName, withNames } from './shiftNames';

const DAY = 24 * 60;

export const minutes = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number);
  return h * 60 + m;
};

export const clock = (mins: number) => {
  const m = ((mins % DAY) + DAY) % DAY;
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
};

export interface ShiftWindow {
  start: number;
  end: number;
  // The shift times as they are set on the site, for example "09:00" and "18:00".
  startHHMM: string;
  endHHMM: string;
}

// The shift that a check-in belongs to: the start (on the day before, the day, or the day after)
// nearest to the check-in. A tie goes to the earlier start. Null when the site has no shift.
export function shiftFor(shifts: Shift[], checkIn: string): ShiftWindow | null {
  if (!shifts.length || !checkIn) return null;
  const at = minutes(checkIn);
  let best: { dist: number; start: number; shift: Shift } | null = null;
  for (const shift of shifts) {
    for (const offset of [-DAY, 0, DAY]) {
      const start = minutes(shift.shift_start) + offset;
      const dist = Math.abs(start - at);
      if (!best || dist < best.dist || (dist === best.dist && start < best.start)) best = { dist, start, shift };
    }
  }
  const { start, shift } = best!;
  let duration = minutes(shift.shift_end) - minutes(shift.shift_start);
  if (duration <= 0) duration += DAY;
  return { start, end: start + duration, startHHMM: shift.shift_start, endHHMM: shift.shift_end };
}

// A check-out that is not later than the check-in on the clock is on the next day.
export const checkoutNextDay = (checkIn: string, checkOut: string) =>
  !!checkOut && minutes(checkOut) <= minutes(checkIn);

// Minutes from 00:00 on the record day to the check-out.
export const checkoutAt = (checkIn: string, checkOut: string) =>
  minutes(checkOut) + (checkoutNextDay(checkIn, checkOut) ? DAY : 0);

export type ShiftProblem = 'check_in_after_end' | 'check_out_after_end' | null;

// `checkoutBuffer` (issue #46): the minutes after the shift end in which a check-out is allowed.
export function shiftProblem(
  shift: ShiftWindow | null,
  checkIn: string,
  checkOut: string,
  checkoutBuffer = 0,
): ShiftProblem {
  if (!shift || !checkIn) return null;
  if (minutes(checkIn) >= shift.end) return 'check_in_after_end';
  if (checkOut && checkoutAt(checkIn, checkOut) > shift.end + checkoutBuffer) return 'check_out_after_end';
  return null;
}

// The billed times of a record when they are not the same as the real times (issue #46):
// "Billed 8:00 pm – 8:00 am", or "Billed from 8:00 pm" before the check-out. Else null.
export function billedText(r: {
  check_in: string | null;
  check_out: string | null;
  billed_check_in?: string | null;
  billed_check_out?: string | null;
}) {
  if (!r.check_in || !r.billed_check_in) return null;
  const inText = fmtTime(r.billed_check_in);
  const outText = r.check_out && r.billed_check_out ? fmtTime(r.billed_check_out) : null;
  const differs = inText !== fmtTime(r.check_in) || (!!outText && outText !== fmtTime(r.check_out));
  if (!differs) return null;
  return outText ? `Billed ${inText} – ${outText}` : `Billed from ${inText}`;
}

// "2026-11-17" + 1 day → "2026-11-18".
export function addDay(day: string, days = 1) {
  const d = new Date(day + 'T00:00:00');
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// "8:00 pm – 8:00 am".
export const shiftTimes = (s: { shift_start?: string | null; shift_end?: string | null }) =>
  `${fmtShift(s.shift_start)} – ${fmtShift(s.shift_end)}`;

// The name of a shift in the app (issue #52): the `name` from the server, else the label, else the
// suggested name from the start time. The times only when the start is not known.
export const shiftName = (s: {
  name?: string | null;
  label?: string | null;
  shift_start?: string | null;
  shift_end?: string | null;
}) => ownName(s) || shiftTimes(s);

// "Night shift · 8:00 pm – 8:00 am".
export const shiftNameTimes = (s: {
  name?: string | null;
  label?: string | null;
  shift_start?: string | null;
  shift_end?: string | null;
}) => (s.shift_start ? `${shiftName(s)} · ${shiftTimes(s)}` : shiftName(s));

// One row of the shift editor. Empty times are allowed while the user types.
export interface ShiftRow {
  key: number;
  // The ID of a saved shift. The server keeps the same shift (and its links) when the save sends it.
  id?: string;
  // The name field. It shows the suggested name until the admin types in it.
  label: string;
  // True when the admin typed the name, or the saved shift has a name. Else the name follows the start.
  named: boolean;
  start: string;
  end: string;
}

export const MAX_SHIFTS = 5;

let nextKey = 1;
// A new editor row, empty or from a saved shift. The key keeps React rows in place.
export const newShiftRow = (s?: Shift): ShiftRow => {
  const label = s?.label?.trim() || '';
  return {
    key: nextKey++,
    id: s?.id,
    label: label || suggestShiftName(s?.shift_start),
    named: !!label,
    start: s?.shift_start ?? '',
    end: s?.shift_end ?? '',
  };
};

// A change to one row. A new start time changes the name too, while the admin has not typed one.
export function changeShiftRow(r: ShiftRow, change: Partial<Pick<ShiftRow, 'label' | 'start' | 'end'>>): ShiftRow {
  const next = { ...r, ...change };
  if (change.label !== undefined) next.named = true;
  else if (change.start !== undefined && !r.named) next.label = suggestShiftName(change.start);
  return next;
}

// The name field of each row that the admin has not typed in: the display name of that shift in
// this list, with " 2" for a second shift with the same name. A save then stores what the admin sees.
export function syncShiftNames(rows: ShiftRow[]): ShiftRow[] {
  const names = displayNames(rows.map((r) => ({ label: r.named ? r.label : null, shift_start: r.start })));
  return rows.map((r, i) => (r.named || !r.start || r.label === names[i] ? r : { ...r, label: names[i] }));
}

// The name problem of a row, or null.
export const shiftNameProblem = (r: ShiftRow) =>
  r.label.trim().length > MAX_SHIFT_NAME ? `Use ${MAX_SHIFT_NAME} letters or fewer.` : null;

// The server rules for the shift windows of a site (ShiftBody and _unique_windows in
// backend/demo_app.py): both times, start and end differ, no window two times, at most 5.
// A row with no times is not a shift and is ignored. Returns the first problem, or null.
// A name over 20 characters shows under the name field (`field: 'name'`).
export function shiftRowsProblem(rows: ShiftRow[]): { row: number; text: string; field?: 'name' } | null {
  const seen = new Map<string, number>();
  let count = 0;
  for (const [i, r] of rows.entries()) {
    const n = i + 1;
    const nameProblem = shiftNameProblem(r);
    if (nameProblem) return { row: i, text: nameProblem, field: 'name' };
    if (!r.start && !r.end) continue;
    if (!r.start || !r.end) return { row: i, text: `Add both times for shift ${n}, or remove it.` };
    if (r.start === r.end) return { row: i, text: `Shift ${n}: the start and the end must be different.` };
    const key = `${r.start}-${r.end}`;
    if (seen.has(key)) return { row: i, text: `Shift ${n} is the same as shift ${seen.get(key)! + 1}.` };
    seen.set(key, i);
    count++;
  }
  if (count > MAX_SHIFTS) return { row: rows.length - 1, text: `A site can have ${MAX_SHIFTS} shifts or fewer.` };
  return null;
}

// The rows with times, in the shape that the server takes.
export const shiftRowsBody = (rows: ShiftRow[]) =>
  rows
    .filter((r) => r.start && r.end)
    .map((r) => ({
      ...(r.id ? { id: r.id } : {}),
      label: r.label.trim() || null,
      shift_start: r.start,
      shift_end: r.end,
    }));

// An overnight shift: the end time is before the start time, so it ends the next day.
export const endsNextDay = (start: string, end: string) => !!start && !!end && end < start;

// The real clock times of a record at a site that resets to the shift defaults: "Real times 9:40 am – 8:35 pm".
// Null when the record has no real times saved.
export function actualText(r: { actual_check_in?: string | null; actual_check_out?: string | null }) {
  if (!r.actual_check_in) return null;
  const out = r.actual_check_out ? ` – ${fmtTime(r.actual_check_out)}` : '';
  return `Real times ${fmtTime(r.actual_check_in)}${out}`;
}
