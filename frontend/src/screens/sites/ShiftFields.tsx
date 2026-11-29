import { Plus, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  changeShiftRow,
  endsNextDay,
  MAX_SHIFTS,
  newShiftRow,
  suggestShiftName,
  syncShiftNames,
  type ShiftRow,
} from '@/lib/shift';

const FIELD = 'h-12 rounded-xl border-line bg-field px-3.5 text-base';

interface Props {
  rows: ShiftRow[];
  onChange: (rows: ShiftRow[]) => void;
  // The row with a problem, and the text. The text shows under that row.
  problem?: { row: number; text: string; field?: 'name' } | null;
}

// The shift rows of a site: up to 5, each with a name and a start and an end time (IST). The name
// field shows the suggested name ("Night shift") and follows the start time until the admin types.
export function ShiftFields({ rows, onChange, problem }: Props) {
  // Each change also updates the names that the admin has not typed ("Morning shift 2").
  const emit = (next: ShiftRow[]) => onChange(syncShiftNames(next));
  const set = (i: number, change: Partial<Pick<ShiftRow, 'label' | 'start' | 'end'>>) =>
    emit(rows.map((r, j) => (j === i ? changeShiftRow(r, change) : r)));
  return (
    <fieldset className="flex flex-col gap-2.5">
      <legend className="mb-1.5 flex w-full items-baseline justify-between text-sm font-semibold">
        Shifts
        <span className="text-[13px] font-normal text-muted-foreground tabular-nums">
          {rows.length}/{MAX_SHIFTS}
        </span>
      </legend>
      <p className="-mt-1 text-[13px] text-muted-foreground">
        Times are in IST. An end time before the start time ends the next day.
      </p>
      {rows.map((r, i) => {
        const bad = problem?.row === i && problem.field !== 'name';
        const badName = problem?.row === i && problem.field === 'name';
        const errorId = `shift-${r.key}-error`;
        const nameErrorId = `shift-${r.key}-name-error`;
        return (
          <div key={r.key} className="rounded-xl border bg-card p-3">
            <div className="mb-1 flex items-center justify-between">
              <strong id={`shift-${r.key}-title`} className="text-sm">
                Shift {i + 1}
              </strong>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="-my-1 -mr-1.5 size-11 text-muted-foreground"
                aria-label={`Remove shift ${i + 1}`}
                onClick={() => emit(rows.filter((_, j) => j !== i))}
              >
                <Trash2 className="size-[18px]" aria-hidden="true" />
              </Button>
            </div>
            <div className="mb-2.5 flex flex-col gap-1.5">
              <Label id={`shift-${r.key}-name-label`} htmlFor={`shift-${r.key}-name`}>
                Name
              </Label>
              <Input
                id={`shift-${r.key}-name`}
                aria-labelledby={`shift-${r.key}-title shift-${r.key}-name-label`}
                autoComplete="off"
                value={r.label}
                placeholder={suggestShiftName(r.start) || 'Night shift'}
                onChange={(e) => set(i, { label: e.target.value })}
                aria-invalid={badName || undefined}
                aria-describedby={badName ? nameErrorId : undefined}
                className={FIELD}
              />
              {badName && (
                <p id={nameErrorId} role="alert" className="text-[13px] font-semibold text-red-text">
                  {problem!.text}
                </p>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor={`shift-${r.key}-start`}>Start time</Label>
                <Input
                  id={`shift-${r.key}-start`}
                  type="time"
                  value={r.start}
                  onChange={(e) => set(i, { start: e.target.value })}
                  aria-invalid={bad || undefined}
                  aria-describedby={bad ? errorId : undefined}
                  className={FIELD}
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor={`shift-${r.key}-end`}>End time</Label>
                <Input
                  id={`shift-${r.key}-end`}
                  type="time"
                  value={r.end}
                  onChange={(e) => set(i, { end: e.target.value })}
                  aria-invalid={bad || undefined}
                  aria-describedby={bad ? errorId : undefined}
                  className={FIELD}
                />
              </div>
            </div>
            {endsNextDay(r.start, r.end) && (
              <p className="mt-1.5 text-[13px] text-muted-foreground">Ends the next day.</p>
            )}
            {bad && (
              <p id={errorId} role="alert" className="mt-1.5 text-[13px] font-semibold text-red-text">
                {problem!.text}
              </p>
            )}
          </div>
        );
      })}
      {rows.length < MAX_SHIFTS && (
        <Button
          type="button"
          variant="outline"
          className="h-11 gap-1.5 text-blue"
          onClick={() => emit([...rows, newShiftRow()])}
        >
          <Plus className="size-[18px]" aria-hidden="true" />
          Add a shift
        </Button>
      )}
    </fieldset>
  );
}
