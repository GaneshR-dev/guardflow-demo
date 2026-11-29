import type { ReactNode } from 'react';
import { fmtShift } from '@/lib/format';
import { shiftName, shiftTimes } from '@/lib/shift';
import { filterItems, sectionCounts, shiftIcon, type SectionItem, type ShiftSection } from './shiftGroups';
import type { StatusFilter } from './filters';
import { ShiftGroup } from './ShiftGroup';

interface Props {
  sections: ShiftSection[];
  usualShift: boolean;
  status: StatusFilter;
  find: string;
  // The user's fold choices, by section key. The screen keeps them, so a new load keeps them too.
  folds: Record<string, boolean>;
  onFold: (key: string, open: boolean) => void;
  card: (item: SectionItem, section: ShiftSection) => ReactNode;
}

const GREEN = 'text-green-text';
const AMBER = 'text-amber-text';
const GREY = 'text-muted-foreground';

// The counts in the header of a section, one time each: "4 checked in", "8 not checked in".
function headerCounts(s: ShiftSection) {
  const c = sectionCounts(s.items);
  const out: { text: string; tone: string }[] = [];
  if (c.checked_in) out.push({ text: `${c.checked_in} checked in`, tone: GREEN });
  if (c.upcoming) out.push({ text: `${c.upcoming} expected`, tone: GREY });
  if (c.not_in - c.upcoming) out.push({ text: `${c.not_in - c.upcoming} not checked in`, tone: AMBER });
  if (c.completed) out.push({ text: `${c.completed} checked out`, tone: GREY });
  if (!out.length) out.push({ text: s.kind === 'shift' ? 'No check-ins yet' : 'No guards', tone: GREY });
  return out;
}

function heading(s: ShiftSection, usualShift: boolean) {
  if (s.kind === 'available')
    return {
      title: 'Available',
      icon: 'available' as const,
      sub: usualShift ? 'No usual shift' : 'No check-in today',
    };
  if (s.kind === 'none') return { title: 'No shift', icon: 'none' as const, sub: 'Records with no shift' };
  const shift = s.shift!;
  const named = !!shift.label?.trim();
  const ended = s.phase === 'ended';
  const sub = named ? shiftTimes(shift) + (ended ? ' · finished' : '') : ended ? 'Finished' : undefined;
  const badge =
    s.phase === 'now'
      ? { text: 'Now', tone: 'now' as const }
      : s.phase === 'upcoming'
        ? { text: `Starts ${fmtShift(shift.shift_start)}`, tone: 'muted' as const }
        : undefined;
  return { title: shiftName(shift), icon: shiftIcon(shift.shift_start), sub, badge };
}

// The attendance of a site with shifts: one folding list for each shift, then "Available" and
// "No shift". The status filter and the search work inside each list. With a filter or a search,
// a list with no match does not show; with a search, each list with a match opens.
export function ShiftSections({ sections, usualShift, status, find, folds, onFold, card }: Props) {
  const filtering = status !== 'all' || !!find;
  return (
    <>
      {sections.map((s) => {
        const items = filterItems(s.items, status, find);
        if (filtering && !items.length) return null;
        const h = heading(s, usualShift);
        const open = find ? true : (folds[s.key] ?? s.open);
        const empty =
          s.kind === 'shift' && s.phase === 'upcoming' && !usualShift
            ? 'Guards who check in to this shift show here.'
            : 'Nobody checked in to this shift.';
        return (
          <ShiftGroup
            key={s.key}
            title={h.title}
            icon={h.icon}
            badge={h.badge}
            sub={h.sub}
            counts={headerCounts(s)}
            open={open}
            onToggle={() => onFold(s.key, !open)}
            cards={items.map((i) => card(i, s))}
            empty={empty}
          />
        );
      })}
    </>
  );
}
