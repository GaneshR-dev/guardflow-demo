import { CalendarX2, MapPin, SearchX } from 'lucide-react';
import { useState } from 'react';
import { EmptyState } from '@/components/EmptyState';
import { StatTile } from '@/components/StatTile';
import { StickySearchBar } from '@/components/StickySearchBar';
import { Button } from '@/components/ui/button';
import { fmtDate, fmtTime, plural, shortLoc, STATUS_LABEL, todayISO } from '@/lib/format';
import { billedText, shiftName, shiftTimes } from '@/lib/shift';
import { TONE_TEXT } from '@/lib/tone';
import { useScrolledPast } from '@/lib/useScrolledPast';
import type { Location, ReportRow } from '@/types/api';
import { GuardCard, GuardList } from '../attendance/AttendanceRow';
import { CompactFilters } from '../attendance/CompactFilters';
import { matchesSearch } from '../attendance/filters';
import { nthShiftTag, shiftIcon } from '../attendance/shiftGroups';
import { ShiftGroup } from '../attendance/ShiftGroup';
import { reportGroups, type ReportGroup } from './dayGroups';
import { useAttendanceRules } from '@/lib/rules';
import { fmtHours, type DayFilter } from './data';

interface Props {
  rows: ReportRow[];
  date: string;
  site: Location | undefined;
  status: DayFilter;
  onStatus: (s: DayFilter) => void;
  onToday: () => void;
  onChooseSite: () => void;
  // The usual shift rule, when the report answer has it. Else the app reads the rule.
  usualShift?: boolean;
}

const FILTERS: { key: DayFilter; label: string; tone?: 'green' | 'grey' | 'amber' }[] = [
  { key: 'all', label: 'All entries' },
  { key: 'checked_in', label: 'Checked in', tone: 'green' },
  { key: 'completed', label: 'Checked out', tone: 'grey' },
  { key: 'not_in', label: 'Not checked in', tone: 'amber' },
];

function rowStatus(r: ReportRow) {
  if (r.status === 'completed')
    return { text: `${fmtTime(r.check_in)} – ${fmtTime(r.check_out)} · ${fmtHours(r.hours)}`, tone: TONE_TEXT.grey };
  if (r.status === 'checked_in') return { text: `Checked in ${fmtTime(r.check_in)}`, tone: TONE_TEXT.green };
  return { text: STATUS_LABEL.not_in, tone: TONE_TEXT.amber };
}

// The counts in a group header, one time each.
function groupCounts(g: ReportGroup) {
  const n = (k: ReportRow['status']) => g.items.filter((i) => i.row.status === k).length;
  const out: { text: string; tone: string }[] = [];
  if (n('checked_in')) out.push({ text: `${n('checked_in')} checked in`, tone: TONE_TEXT.green });
  if (n('completed')) out.push({ text: `${n('completed')} checked out`, tone: TONE_TEXT.grey });
  if (n('not_in')) out.push({ text: `${n('not_in')} not checked in`, tone: TONE_TEXT.amber });
  return out;
}

function groupHeading(g: ReportGroup, usualShift: boolean) {
  if (g.kind === 'available')
    return {
      title: 'Available',
      icon: 'available' as const,
      sub: usualShift ? 'No usual shift' : 'No check-in that day',
    };
  if (g.kind === 'none') return { title: 'No shift', icon: 'none' as const, sub: 'Records with no shift' };
  const s = g.shift!;
  return { title: shiftName(s), icon: shiftIcon(s.shift_start), sub: s.label?.trim() ? shiftTimes(s) : undefined };
}

// One day at one site. The status filter and the search work on the phone, with no new request.
// The parent gives a new `key` for each site and date, so the search clears.
export function DayReportView({ rows, date, site, status, onStatus, onToday, onChooseSite, usualShift }: Props) {
  const today = todayISO();
  const [text, setText] = useState('');
  const [tilesRef, compact] = useScrolledPast<HTMLDivElement>();
  const rules = useAttendanceRules(usualShift === undefined && rows.some((r) => r.default_shift_id));
  // The groups that the user folded. All groups are open at the start.
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  if (!rows.length) {
    if (date === today)
      return (
        <EmptyState
          icon={<MapPin />}
          title="No guards at this site"
          text={`${site ? shortLoc(site.name) : 'This site'} has no active guards. Choose another site, or add guards.`}
        >
          <Button variant="outline" className="h-12 px-[22px]" onClick={onChooseSite}>
            Choose site
          </Button>
        </EmptyState>
      );
    const future = date > today;
    return (
      <EmptyState
        icon={<CalendarX2 />}
        title={future ? 'No attendance for this day yet' : 'No attendance records'}
        text={
          future
            ? `${fmtDate(new Date(date + 'T00:00:00'))} is in the future. Records show here when guards check in.`
            : 'Nobody checked in at this site on this day.'
        }
      >
        <Button className="h-12 px-[22px]" onClick={onToday}>
          Go to today
        </Button>
      </EmptyState>
    );
  }

  const count = (k: DayFilter) => rows.filter((r) => k === 'all' || r.status === k).length;
  const find = text.trim();
  const shown = rows.filter(
    (r) =>
      (status === 'all' || r.status === status) &&
      matchesSearch({ name: r.employee_name, employee_id: r.employee_id }, find),
  );
  const counts = { checked_in: count('checked_in'), completed: count('completed'), not_in: count('not_in') };
  const hours = rows.map((r) => r.hours).filter((h): h is number => !!h);
  const avg = hours.length ? hours.reduce((a, b) => a + b, 0) / hours.length : 0;
  // A guard can have more than one shift, so rows are entries, not guards.
  const guards = new Set(rows.map((r) => r.employee_id)).size;
  const late = rows.filter((r) => r.arrival === 'late').length;
  // A site with shifts: one group for each shift. The filter and the search work inside each group.
  const usual = usualShift ?? !!rules.data?.usual_shift_enabled;
  const groups = reportGroups(rows, usual);
  const visible = (g: ReportGroup) => g.items.filter((i) => shown.includes(i.row));

  return (
    <>
      <div ref={tilesRef} role="group" aria-label="Filter entries by status" className="grid grid-cols-2 gap-2.5">
        {FILTERS.map((f) => (
          <StatTile
            key={f.key}
            value={count(f.key)}
            label={f.label}
            tone={f.tone}
            pressed={status === f.key}
            onClick={() => onStatus(f.key)}
          />
        ))}
      </div>
      {/* The search stays at the top while the list scrolls. When the tiles scroll out of view, a
          one-line copy of the filters shows here too. */}
      <StickySearchBar
        value={text}
        onChange={setText}
        label="Search guards by name or guard ID"
        placeholder="Search name or guard ID"
        stuck={compact}
      >
        {compact && <CompactFilters value={status} counts={counts} onChange={onStatus} />}
      </StickySearchBar>
      <div className="mt-2 mb-2.5 flex min-h-11 items-center justify-between gap-3 text-sm">
        <strong>
          {status !== 'all'
            ? `${plural(shown.length, 'entry', 'entries')} · ${STATUS_LABEL[status].toLowerCase()}`
            : find
              ? `${plural(shown.length, 'entry', 'entries')} found`
              : `${plural(guards, 'guard')} · ${plural(rows.length, 'entry', 'entries')}${late ? ` · ${late} late` : ''}`}
        </strong>
        {status !== 'all' ? (
          <Button variant="link" className="h-11 px-0 text-blue" onClick={() => onStatus('all')}>
            Show all
          </Button>
        ) : avg ? (
          <span className="text-muted-foreground">Avg shift {avg.toFixed(1)} h</span>
        ) : null}
      </div>
      {shown.length && groups ? (
        groups.map((g) => {
          const items = visible(g);
          if ((status !== 'all' || find) && !items.length) return null;
          const h = groupHeading(g, usual);
          const open = find ? true : !folded[g.key];
          return (
            <ShiftGroup
              key={g.key}
              title={h.title}
              icon={h.icon}
              sub={h.sub}
              counts={groupCounts(g)}
              open={open}
              onToggle={() => setFolded((f) => ({ ...f, [g.key]: open }))}
              cards={items.map(({ row: r, nth }, i) => (
                <GuardCard
                  key={r.employee_id + (r.check_in || i)}
                  name={r.employee_name}
                  id={r.employee_id}
                  tag={nthShiftTag(nth, false)}
                  status={rowStatus(r)}
                  late={r.arrival === 'late'}
                  note={billedText(r)}
                />
              ))}
            />
          );
        })
      ) : shown.length ? (
        <GuardList>
          {shown.map((r, i) => (
            <GuardCard
              key={r.employee_id + (r.check_in || i)}
              name={r.employee_name}
              id={r.employee_id}
              status={rowStatus(r)}
              late={r.arrival === 'late'}
              note={billedText(r)}
            />
          ))}
        </GuardList>
      ) : find ? (
        <EmptyState icon={<SearchX />} title={`No guards match "${find}"`} text="Check the name or the guard ID.">
          <Button variant="outline" className="h-12 px-[22px]" onClick={() => setText('')}>
            Clear search
          </Button>
        </EmptyState>
      ) : (
        <p className="text-[13px] text-muted-foreground">Nobody in this group.</p>
      )}
    </>
  );
}
