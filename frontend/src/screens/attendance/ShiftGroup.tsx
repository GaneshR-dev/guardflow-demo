import { ChevronDown, ChevronRight, Clock, Moon, Sun, Users } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { GuardList } from './AttendanceRow';
import { FIRST_CARDS, type GroupIcon } from './shiftGroups';

const ICONS: Record<GroupIcon, typeof Sun> = { day: Sun, night: Moon, available: Users, none: Clock };

interface Props {
  title: string;
  icon: GroupIcon;
  // A badge after the title: "Now" (green) or "Starts 8:00 pm" (grey).
  badge?: { text: string; tone: 'now' | 'muted' };
  sub?: string;
  // The counts on the right, one line each, with the status colour.
  counts: { text: string; tone: string }[];
  open: boolean;
  onToggle: () => void;
  // The cards. Only the first 4 show until the user taps "Show N more".
  cards: ReactNode[];
  // The content of an open list with no cards.
  empty?: ReactNode;
}

// One shift (or "Available", or "No shift") with a header button that folds and opens the list.
export function ShiftGroup({ title, icon, badge, sub, counts, open, onToggle, cards, empty }: Props) {
  const [all, setAll] = useState(false);
  const listId = useId();
  const Icon = ICONS[icon];
  const grey = icon === 'available' || icon === 'none';
  const hidden = cards.length - FIRST_CARDS;
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <section aria-label={title} className="mt-3 flex flex-col gap-2.5">
      <h2 className="m-0">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={listId}
          onClick={onToggle}
          className="tap-icon flex min-h-[52px] w-full items-center gap-2.5 rounded-xl p-1 text-left text-text focus-visible:outline-2 focus-visible:outline-blue"
        >
          <span
            aria-hidden="true"
            className={cn(
              'grid size-8 shrink-0 place-items-center rounded-[10px]',
              grey ? 'bg-soft text-muted-foreground' : 'bg-blue-tint text-blue',
            )}
          >
            <Icon className="size-[18px]" />
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-px">
            <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
              <span className="text-[17px] font-bold">{title}</span>
              {badge && (
                <span
                  className={cn(
                    'rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap',
                    badge.tone === 'now' ? 'bg-green-soft text-green-text' : 'bg-soft text-muted-foreground',
                  )}
                >
                  {badge.text}
                </span>
              )}
            </span>
            {sub && <span className="text-[13px] font-normal text-muted-foreground">{sub}</span>}
          </span>
          <span className="flex shrink-0 flex-col items-end text-right text-[13px] leading-snug font-semibold">
            {counts.map((c) => (
              <span key={c.text} className={c.tone}>
                {c.text}
              </span>
            ))}
          </span>
          <Chevron className="size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
        </button>
      </h2>
      <div id={listId} hidden={!open} className="flex flex-col gap-2.5">
        {open &&
          (cards.length ? (
            <>
              <GuardList>{all ? cards : cards.slice(0, FIRST_CARDS)}</GuardList>
              {hidden > 0 && (
                <button
                  type="button"
                  aria-expanded={all}
                  onClick={() => setAll((v) => !v)}
                  className="tap-icon h-11 rounded-xl text-sm font-semibold text-blue focus-visible:outline-2 focus-visible:outline-blue"
                >
                  {all ? 'Show less' : `Show ${hidden} more`}
                </button>
              )}
            </>
          ) : (
            (empty ?? <p className="px-1 text-[13px] text-muted-foreground">Nobody in this group.</p>)
          ))}
      </div>
    </section>
  );
}
