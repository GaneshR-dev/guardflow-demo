// Groups the attendance of one site and one day by shift. Pure functions, so they are easy to test.
// The rules are in docs/UI-GUIDE.md ("Attendance screen").
import { minutes, withNames } from '@/lib/shift';
import type { AttendanceRecord, SiteShift } from '@/types/api';
import { matchesSearch, type StatusFilter } from './filters';

const DAY = 24 * 60;

// The first cards of a list. "Show N more" shows the rest.
export const FIRST_CARDS = 4;

export type GroupIcon = 'day' | 'night' | 'available' | 'none';

// A shift that starts from 6:00 am to 5:59 pm shows a sun. Other shifts show a moon.
export const shiftIcon = (start?: string | null): GroupIcon => {
  const h = Number((start || '00:00').slice(0, 2));
  return h >= 6 && h < 18 ? 'day' : 'night';
};

// now = the shift runs now; upcoming = it starts later today; ended = it finished today.
export type Phase = 'now' | 'upcoming' | 'ended';

export interface SectionItem {
  row: AttendanceRecord;
  // A guard of this usual shift, before the shift starts: grey dot, no status word.
  upcoming: boolean;
  // 2 for the second record of the guard today, 3 for the third. 1 for the first record, 0 for no record.
  nth: number;
}

export interface ShiftSection {
  key: string;
  kind: 'shift' | 'available' | 'none';
  shift?: SiteShift;
  phase?: Phase;
  items: SectionItem[];
  // The list is open when the screen opens.
  open: boolean;
}

// The phase of a shift at `now` (minutes from 00:00 on the attendance day). An overnight shift
// that started the day before and is still running counts as "now".
export function shiftPhase(s: { shift_start: string; shift_end: string }, now: number): Phase {
  const start = minutes(s.shift_start);
  let length = minutes(s.shift_end) - start;
  if (length <= 0) length += DAY;
  if (now >= start - DAY && now < start - DAY + length) return 'now';
  if (now >= start && now < start + length) return 'now';
  return now < start ? 'upcoming' : 'ended';
}

const RANK: Record<Phase, number> = { now: 0, upcoming: 1, ended: 2 };
const byName = (a: SectionItem, b: SectionItem) => a.row.name.localeCompare(b.row.name);

interface Input {
  rows: AttendanceRecord[];
  // The active shifts of the site, in position order.
  shifts: SiteShift[];
  usualShift: boolean;
  // Minutes from 00:00 IST on the attendance day.
  now: number;
}

// The sections of the Attendance screen: one for each shift (the running shift first), then
// "Available" (guards with no record today and no usual shift here), then "No shift" (old
// records with no shift). Empty "Available" and "No shift" sections are left out.
export function shiftSections({ rows, shifts, usualShift, now }: Input): ShiftSection[] {
  // A record is a check-in (checked in or checked out). A "not_in" row is a guard with no record,
  // also when it has a record ID (a placeholder) or no shift: it is never a "No shift" record.
  const records = rows.filter((r) => r.status !== 'not_in');
  const working = new Set(records.map((r) => r.employee_id));
  const noRecord = rows.filter(
    (r, i) =>
      r.status === 'not_in' &&
      !working.has(r.employee_id) &&
      rows.findIndex((x) => x.status === 'not_in' && x.employee_id === r.employee_id) === i,
  );

  // The place of each record in the day of its guard: 1st, 2nd, …
  const nth = new Map<AttendanceRecord, number>();
  const byGuard = new Map<string, AttendanceRecord[]>();
  for (const r of records) byGuard.set(r.employee_id, [...(byGuard.get(r.employee_id) || []), r]);
  for (const list of byGuard.values())
    [...list].sort((a, b) => (a.check_in || '').localeCompare(b.check_in || '')).forEach((r, i) => nth.set(r, i + 1));
  const item = (row: AttendanceRecord, upcoming = false): SectionItem => ({ row, upcoming, nth: nth.get(row) || 0 });

  // The guards of the site, one time each, with their usual shift.
  const guards = new Map<string, AttendanceRecord>();
  for (const r of [...noRecord, ...records]) if (!guards.has(r.employee_id)) guards.set(r.employee_id, r);

  // A record can belong to a shift that an admin removed today: it gets its own section from the
  // shift name and times that were copied at check-in.
  const all: SiteShift[] = withNames(shifts);
  for (const r of records)
    if (r.shift_id && !all.some((s) => s.id === r.shift_id))
      all.push({
        id: r.shift_id,
        label: r.shift_label ?? null,
        shift_start: r.shift_start || '00:00',
        shift_end: r.shift_end || '00:00',
      });
  const activeIds = new Set(shifts.map((s) => s.id));

  const sections: ShiftSection[] = all.map((shift) => {
    const phase = shiftPhase(shift, now);
    const own = records.filter((r) => r.shift_id === shift.id);
    const items = own.map((r) => item(r));
    if (usualShift && activeIds.has(shift.id))
      for (const g of guards.values()) {
        if (g.default_shift_id !== shift.id || own.some((r) => r.employee_id === g.employee_id)) continue;
        // The guard has no record for this shift yet.
        const row: AttendanceRecord = {
          ...g,
          id: null,
          status: 'not_in',
          check_in: null,
          check_out: null,
          shift_id: shift.id,
        };
        items.push(item(row, phase === 'upcoming'));
      }
    return { key: shift.id, kind: 'shift', shift, phase, items: items.sort(byName), open: phase !== 'ended' };
  });
  const start = (s: ShiftSection) => {
    const at = minutes(s.shift!.shift_start);
    // An overnight shift that started yesterday comes before a shift that starts today.
    return s.phase === 'now' && at > now ? at - DAY : at;
  };
  sections.sort((a, b) => RANK[a.phase!] - RANK[b.phase!] || start(a) - start(b));

  const available = noRecord
    .filter((r) => !(usualShift && r.default_shift_id && activeIds.has(r.default_shift_id)))
    .map((r) => item(r))
    .sort(byName);
  if (available.length)
    // With the usual shift off, these are the guards to check in, so the list is open.
    sections.push({ key: 'available', kind: 'available', items: available, open: !usualShift });

  const none = records
    .filter((r) => !r.shift_id)
    .map((r) => item(r))
    .sort(byName);
  if (none.length)
    sections.push({
      key: 'none',
      kind: 'none',
      items: none,
      open: none.some((i) => i.row.status === 'checked_in'),
    });
  return sections;
}

// The counts in a section header. `upcoming` is part of `not_in`.
export function sectionCounts(items: SectionItem[]) {
  const c = { checked_in: 0, completed: 0, not_in: 0, upcoming: 0 };
  for (const i of items) {
    c[i.row.status]++;
    if (i.upcoming) c.upcoming++;
  }
  return c;
}

// The status filter and the search work inside each section.
export const filterItems = (items: SectionItem[], status: StatusFilter, find: string) =>
  items.filter((i) => (status === 'all' || i.row.status === status) && matchesSearch(i.row, find));

// "2nd shift today", "3rd shift today". With `today` false: "2nd shift" (a report of a past day).
export function nthShiftTag(n: number, today = true) {
  if (n < 2) return undefined;
  const end = n % 10 === 2 && n % 100 !== 12 ? 'nd' : n % 10 === 3 && n % 100 !== 13 ? 'rd' : 'th';
  return `${n}${end} shift${today ? ' today' : ''}`;
}

// Minutes from 00:00 IST on `day` to `nowIST` (a Date with the IST wall clock, from istNow()).
export function minutesInto(day: string, nowIST: Date) {
  const start = new Date(day + 'T00:00:00');
  const today = new Date(nowIST.getFullYear(), nowIST.getMonth(), nowIST.getDate());
  const days = Math.round((today.getTime() - start.getTime()) / (DAY * 60_000));
  return days * DAY + nowIST.getHours() * 60 + nowIST.getMinutes();
}
