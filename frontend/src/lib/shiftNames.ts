// Clear shift names (issue #52). The server has the same rule (suggest_shift_name() and
// display_names() in backend/demo_shifts.py). This file has no imports, so lib/format.ts and
// lib/shift.ts can both use it.

// A shift name has at most this number of characters after trim.
export const MAX_SHIFT_NAME = 20;

// The suggested name from the start time (IST "HH:MM"). Empty when the start is not known.
export function suggestShiftName(start?: string | null): string {
  if (!start || !/^\d{1,2}:\d{2}/.test(start)) return '';
  const h = Number(start.split(':')[0]);
  if (h >= 4 && h < 11) return 'Morning shift';
  if (h >= 11 && h < 16) return 'Afternoon shift';
  if (h >= 16 && h < 20) return 'Evening shift';
  return 'Night shift';
}

interface Named {
  name?: string | null;
  label?: string | null;
  shift_start?: string | null;
}

// The name of one shift: the name from the server, else the label, else the suggested name.
export const ownName = (s: Named) => s.name?.trim() || s.label?.trim() || suggestShiftName(s.shift_start);

// The display names of the active shifts of one site, in position order. The label (or the
// suggested name) of each shift; a name that is already used gets " 2", " 3", … in order.
export function displayNames(shifts: { label?: string | null; shift_start?: string | null }[]): string[] {
  const used = new Map<string, number>();
  return shifts.map((s) => {
    const base = s.label?.trim() || suggestShiftName(s.shift_start);
    const n = (used.get(base) ?? 0) + 1;
    used.set(base, n);
    return n === 1 ? base : `${base} ${n}`;
  });
}

// The shifts of one site with a name each: the `name` from the server, else displayNames().
export function withNames<T extends Named>(shifts: T[]): (T & { name: string })[] {
  const names = displayNames(shifts);
  return shifts.map((s, i) => ({ ...s, name: s.name?.trim() || names[i] }));
}
