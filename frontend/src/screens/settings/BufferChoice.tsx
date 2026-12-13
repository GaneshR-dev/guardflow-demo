import { useId, useRef, type KeyboardEvent } from 'react';
import { ErrorBanner } from '@/components/ErrorBanner';
import { BUFFER_CHOICES } from '@/lib/rules';
import { cn } from '@/lib/utils';

interface Props {
  title: string;
  text: string;
  helper: string;
  value: number;
  // A supervisor: the choice shows, but it cannot change.
  readOnly: boolean;
  // A save runs: taps do nothing, but the focus stays.
  busy: boolean;
  // The server text when the last save of this rule failed.
  error?: string | null;
  onChange: (minutes: number) => void;
}

const label = (m: number) => (m ? String(m) : 'Off');

// A 5-choice segmented control for a buffer in minutes (Off, 15, 30, 45, 60). It is a radio group:
// one Tab stop, the arrow keys move the focus, Space or Enter (or a tap) chooses. The arrow keys do
// not choose, because each choice saves at once.
export function BufferChoice({ title, text, helper, value, readOnly, busy, error, onChange }: Props) {
  const id = useId();
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  // An unknown value (for example 20) checks no choice. Then the first choice is the Tab stop.
  const selected = BUFFER_CHOICES.indexOf(value as (typeof BUFFER_CHOICES)[number]);
  const choose = (m: number) => {
    if (!readOnly && !busy && m !== value) onChange(m);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const last = BUFFER_CHOICES.length - 1;
    const next =
      e.key === 'ArrowRight' || e.key === 'ArrowDown'
        ? (i + 1) % (last + 1)
        : e.key === 'ArrowLeft' || e.key === 'ArrowUp'
          ? (i + last) % (last + 1)
          : e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? last
              : -1;
    if (next < 0) return;
    e.preventDefault();
    refs.current[next]?.focus();
  };
  return (
    <div className="flex flex-col gap-2.5 px-4 py-3.5">
      <span className="flex flex-col gap-0.5">
        <strong id={`${id}-title`} className="text-base">
          {title}
        </strong>
        <small id={`${id}-text`} className="text-[13px] text-muted-foreground">
          {text}
        </small>
      </span>
      <div
        role="radiogroup"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-text ${id}-helper`}
        aria-readonly={readOnly || undefined}
        className="grid h-11 grid-cols-5 rounded-xl bg-line"
      >
        {BUFFER_CHOICES.map((m, i) => {
          const on = i === selected;
          return (
            <button
              key={m}
              ref={(el) => {
                refs.current[i] = el;
              }}
              type="button"
              role="radio"
              aria-checked={on}
              aria-label={m ? `${m} minutes` : 'Off'}
              aria-disabled={busy || undefined}
              disabled={readOnly}
              tabIndex={on || (selected < 0 && i === 0) ? 0 : -1}
              onClick={() => choose(m)}
              onKeyDown={(e) => onKeyDown(e, i)}
              className="tap-tab h-11 min-w-0 rounded-xl p-1 focus-visible:outline-2 focus-visible:outline-blue disabled:cursor-default"
            >
              <span
                className={cn(
                  'flex h-full items-center justify-center rounded-lg text-sm font-semibold text-muted-foreground',
                  on && 'bg-card font-bold text-text shadow-[0_1px_3px_rgba(20,45,90,0.16)]',
                )}
              >
                {label(m)}
              </span>
            </button>
          );
        })}
      </div>
      <small id={`${id}-helper`} className="text-xs text-muted-foreground">
        {helper}
      </small>
      <ErrorBanner message={error} />
    </div>
  );
}
