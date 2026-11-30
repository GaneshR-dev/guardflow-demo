// Groups the rows of a Day report by shift. A pure function, so it is easy to test.
import { minutes } from '@/lib/shift';
import type { ReportRow, SiteShift } from '@/types/api';

export interface ReportItem {
  row: ReportRow;
  // 2 for the second entry of the guard on this day. 1 for the first entry, 0 for no entry.
  nth: number;
}

export interface ReportGroup {
  key: string;
  kind: 'shift' | 'available' | 'none';
  shift?: SiteShift;
  items: ReportItem[];
}

// One group for each shift that has rows (in time order), then "Available" (guards with no
// entry and no shift), then "No shift" (old records with no shift). Null when no row has a
// shift (a site with no shifts, or an older server): the report then shows one list.
// With `usualShift` on, a "not_in" row with no shift goes under its usual shift (`default_shift_id`)
// when that shift has a group. Else, or when the field is missing, it goes to "Available".
export function reportGroups(rows: ReportRow[], usualShift = false): ReportGroup[] | null {
  if (!rows.some((r) => r.shift_id)) return null;
  const entries = rows.filter((r) => r.status !== 'not_in');
  const nth = new Map<ReportRow, number>();
  const byGuard = new Map<string, ReportRow[]>();
  for (const r of entries) byGuard.set(r.employee_id, [...(byGuard.get(r.employee_id) || []), r]);
  for (const list of byGuard.values())
    [...list].sort((a, b) => (a.check_in || '').localeCompare(b.check_in || '')).forEach((r, i) => nth.set(r, i + 1));
  const item = (row: ReportRow): ReportItem => ({ row, nth: nth.get(row) || 0 });

  const shifts = new Map<string, ReportGroup>();
  const available: ReportItem[] = [];
  const none: ReportItem[] = [];
  for (const r of rows) {
    if (r.shift_id) {
      if (!shifts.has(r.shift_id))
        shifts.set(r.shift_id, {
          key: r.shift_id,
          kind: 'shift',
          shift: {
            id: r.shift_id,
            label: r.shift_label ?? null,
            shift_start: r.shift_start || '00:00',
            shift_end: r.shift_end || '00:00',
          },
          items: [],
        });
      shifts.get(r.shift_id)!.items.push(item(r));
    } else if (r.status === 'not_in') available.push(item(r));
    else none.push(item(r));
  }
  if (usualShift)
    for (const i of [...available]) {
      const g = i.row.default_shift_id ? shifts.get(i.row.default_shift_id) : undefined;
      if (!g) continue;
      g.items.push(i);
      available.splice(available.indexOf(i), 1);
    }
  const groups = [...shifts.values()].sort((a, b) => minutes(a.shift!.shift_start) - minutes(b.shift!.shift_start));
  if (available.length) groups.push({ key: 'available', kind: 'available', items: available });
  if (none.length) groups.push({ key: 'none', kind: 'none', items: none });
  return groups;
}
