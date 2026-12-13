import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ErrorBanner } from '@/components/ErrorBanner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { api } from '@/lib/api';
import { toast } from '@/lib/toast';
import { errorText } from './data';

interface Rules {
  reset_defaults: boolean;
  auto_checkout: boolean;
  buffer_minutes: number | null;
  shifts: { id: string; default_buffer_minutes: number | null }[];
}

// The three check-in rules of one site (admin). Each switch saves at once. The buffer saves with its button.
export function SiteRules({ siteId }: { siteId: string }) {
  const queryClient = useQueryClient();
  const key = ['site-rules', siteId];
  const rules = useQuery({ queryKey: key, queryFn: () => api<Rules>(`/api/site-rules/${encodeURIComponent(siteId)}`) });
  const [buffer, setBuffer] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (change: Partial<Pick<Rules, 'reset_defaults' | 'auto_checkout' | 'buffer_minutes'>>) => {
      const r = rules.data!;
      return api(`/api/site-rules/${encodeURIComponent(siteId)}`, {
        method: 'PUT',
        body: JSON.stringify({
          reset_defaults: r.reset_defaults,
          auto_checkout: r.auto_checkout,
          buffer_minutes: r.buffer_minutes,
          ...change,
        }),
      });
    },
    onSuccess: () => {
      toast('Saved');
      setBuffer(null);
      queryClient.invalidateQueries({ queryKey: key });
      queryClient.invalidateQueries({ queryKey: ['attendance'] });
    },
  });
  const r = rules.data;
  if (!r)
    return rules.error ? (
      <ErrorBanner message={`Could not load the check-in rules. ${errorText(rules.error)}`} />
    ) : null;

  // The default buffer of the longest shift: hours / 2 minus 1 hour. A shift of 2 hours or less has none.
  const defaults = r.shifts.map((s) => s.default_buffer_minutes).filter((m): m is number => m !== null);
  const usual = defaults.length ? Math.max(...defaults) : null;
  const shown = buffer ?? (r.buffer_minutes !== null ? String(r.buffer_minutes) : '');
  const changed = buffer !== null && buffer !== (r.buffer_minutes !== null ? String(r.buffer_minutes) : '');

  return (
    <section aria-labelledby="rules-title" className="mt-3 rounded-2xl border bg-card p-4">
      <h2 id="rules-title" className="mb-2 text-base font-bold">
        Check-in rules
      </h2>
      <div className="py-2">
        <label htmlFor="sr-buffer" className="block text-base font-semibold">
          Buffer time to check in
        </label>
        <small className="block text-[13px] text-muted-foreground">
          Minutes after the shift start. A check-in before this time counts from the shift start.
          {usual !== null
            ? ` Empty: ${usual} minutes (half the shift, less 1 hour).`
            : ' A shift of 2 hours or less has no buffer.'}
        </small>
        <div className="mt-1.5 flex gap-2">
          <Input
            id="sr-buffer"
            inputMode="numeric"
            className="h-11"
            value={shown}
            placeholder={usual !== null ? String(usual) : ''}
            onChange={(e) => setBuffer(e.target.value.replace(/\D/g, '').slice(0, 4))}
          />
          <Button
            className="h-11"
            disabled={!changed || save.isPending}
            onClick={() => save.mutate({ buffer_minutes: shown === '' ? null : Number(shown) })}
          >
            Save
          </Button>
        </div>
      </div>
      <label className="flex min-h-14 cursor-pointer items-center gap-3 border-t py-2" htmlFor="sr-reset">
        <span className="flex min-w-0 flex-1 flex-col">
          <strong className="text-base">Reset to shift defaults</strong>
          <small className="text-[13px] text-muted-foreground">
            A check-in in the buffer time records the shift start. A check-out after the shift end records the shift
            end. A check-out during the shift keeps the real time. No late alerts for this site.
          </small>
        </span>
        <Switch
          id="sr-reset"
          checked={r.reset_defaults}
          disabled={save.isPending}
          onCheckedChange={(v) => save.mutate({ reset_defaults: v })}
        />
      </label>
      <label className="flex min-h-14 cursor-pointer items-center gap-3 border-t py-2" htmlFor="sr-auto">
        <span className="flex min-w-0 flex-1 flex-col">
          <strong className="text-base">Auto check-out</strong>
          <small className="text-[13px] text-muted-foreground">
            At the shift end, each guard who is still in is checked out. The admin gets one alert.
          </small>
        </span>
        <Switch
          id="sr-auto"
          checked={r.auto_checkout}
          disabled={save.isPending}
          onCheckedChange={(v) => save.mutate({ auto_checkout: v })}
        />
      </label>
      <ErrorBanner message={save.error ? errorText(save.error) : null} />
    </section>
  );
}
