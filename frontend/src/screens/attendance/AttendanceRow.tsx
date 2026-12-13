import { Pencil } from 'lucide-react';
import type { ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { initials } from '@/lib/format';
import { cn } from '@/lib/utils';

interface Props {
  name: string;
  id: string;
  // The status text and its colour class, for example "Checked in 9:04 am" in green. `hollow`
  // shows an empty grey dot (a guard whose shift has not started).
  status?: { text: string; tone: string; hollow?: boolean };
  // Extra text after the ID, for example the home site of an ad hoc guard.
  meta?: string;
  adhoc?: boolean;
  // A short tag after the name, for example "2nd shift today".
  tag?: string;
  faded?: boolean;
  // A small amber "Late" tag after the status (issue #46).
  late?: boolean;
  // A second line under the status, for example "Billed 8:00 pm – 8:00 am".
  note?: string | null;
  // The edit button (admin). It shows at the top right of the card.
  edit?: ReactNode;
  // The action button. It shows at the bottom right of the card.
  action?: ReactNode;
}

// One guard card: initials, name and guard ID at the top; the status and one action at the bottom.
export function GuardCard({ name, id, status, meta, adhoc, tag, faded, late, note, edit, action }: Props) {
  return (
    <li className={cn('rounded-2xl border bg-card p-4', faded && 'opacity-70')}>
      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className="grid size-10 shrink-0 place-items-center rounded-full bg-soft text-[13px] font-bold text-blue-text"
        >
          {initials(name)}
        </span>
        <span className="flex min-w-0 flex-1 flex-col pt-0.5">
          <strong className="text-base leading-snug break-words text-text">
            {name}
            {adhoc && (
              <span className="ml-1.5 rounded-full bg-blue-tint px-2 py-0.5 align-middle text-[11px] font-semibold text-blue-text">
                ad hoc
              </span>
            )}
            {tag && (
              <span className="ml-1.5 rounded-full bg-blue-tint px-2 py-0.5 align-middle text-[11px] font-semibold whitespace-nowrap text-blue-text">
                {tag}
              </span>
            )}
          </strong>
          <small className="text-[13px] text-muted-foreground">
            {id}
            {meta && ` · ${meta}`}
          </small>
        </span>
        {edit && <span className="-mt-2 -mr-2">{edit}</span>}
      </div>
      {(status || action) && (
        <div className="mt-3 flex items-center justify-between gap-3">
          {status ? (
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className={cn('flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold', status.tone)}>
                <span
                  aria-hidden="true"
                  className={cn(
                    'size-2 shrink-0 rounded-full',
                    status.hollow ? 'border-[1.5px] border-current' : 'bg-current',
                  )}
                />
                {status.text}
                {late && (
                  <span className="rounded-full bg-amber-soft px-2 py-0.5 text-[11px] font-semibold text-amber-text">
                    Late
                  </span>
                )}
              </span>
              {note && <small className="pl-4 text-[13px] text-muted-foreground">{note}</small>}
            </span>
          ) : (
            <span />
          )}
          {action}
        </div>
      )}
    </li>
  );
}

// The list of guard cards, with space between the cards.
export function GuardList({ children }: { children: ReactNode }) {
  return <ul className="flex flex-col gap-2.5">{children}</ul>;
}

export function EditButton({ name, onClick }: { name: string; onClick: () => void }) {
  return (
    <Button
      variant="ghost"
      size="icon"
      className="size-11 text-blue"
      aria-label={`Edit times for ${name}`}
      onClick={onClick}
    >
      <Pencil className="size-[18px]" aria-hidden="true" />
    </Button>
  );
}

// A card action. All actions have the same width. The label names the guard, so a screen reader
// can tell the cards apart.
export function RowButton({
  children,
  guard,
  onClick,
  outline,
}: {
  children: string;
  guard: string;
  onClick: () => void;
  outline?: boolean;
}) {
  return (
    <Button
      variant={outline ? 'outline' : 'default'}
      className="h-11 w-28 shrink-0 text-sm font-bold"
      aria-label={`${children} ${guard}`}
      onClick={onClick}
    >
      {children}
    </Button>
  );
}
