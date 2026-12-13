import { UserPlus } from 'lucide-react';
import type { ReactNode } from 'react';
import { Button } from '@/components/ui/button';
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
  // Admin only: "Add guards" in a shift section with no guards (#53). It gets the shift ID.
  onAddGuards?: (shiftId: string) => void;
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
  const ended = s.phase === 'ended';
  const sub = shiftTimes(shift) + (ended ? ' · finished' : '');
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
export function ShiftSections({ sections, usualShift, status, find, folds, onFold, card, onAddGuards }: Props) {
  const filtering = status !== 'all' || !!find;
  return (
    <>
      {sections.map((s) => {
        const items = filterItems(s.items, status, find);
        if (filtering && !items.length) return null;
        const h = heading(s, usualShift);
        const open = find ? true : (folds[s.key] ?? s.open);
        // A shift with no guards (no records and no usual-shift guards, #53). "Available" and
        // "No shift" are never empty: an empty one is left out.
        // Usual shift off: the guards are in "Available", so the text tells about check-ins.
        // A finished shift gets no button: nobody can check in to it now.
        const ended = s.phase === 'ended';
        const emptyText = ended
          ? 'Nobody checked in to this shift.'
          : usualShift
            ? 'No guards in this shift yet.'
            : 'No check-ins in this shift yet.';
        const empty = s.kind === 'shift' && (
          <div className="flex flex-col items-start gap-2 px-1">
            <p className="text-[13px] text-muted-foreground">{emptyText}</p>
            {onAddGuards && !ended && s.shift?.id && (
              <Button
                type="button"
                variant="outline"
                className="h-11 gap-1.5"
                aria-label={`Add guards to ${h.title}`}
                onClick={() => onAddGuards(s.shift!.id!)}
              >
                <UserPlus className="size-[18px]" aria-hidden="true" />
                Add guards
              </Button>
            )}
          </div>
        );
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
            empty={empty || undefined}
          />
        );
      })}
    </>
  );
}
