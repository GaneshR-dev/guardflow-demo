import { useMutation, useQueryClient } from '@tanstack/react-query';
import { uiRole, useSession } from '@/auth/session';
import { ErrorBanner } from '@/components/ErrorBanner';
import { LoadingRows } from '@/components/LoadingRows';
import { ScreenError } from '@/components/ScreenError';
import { Switch } from '@/components/ui/switch';
import { Page } from '@/layout/AppShell';
import { api, friendlyError, isApiError } from '@/lib/api';
import { checkinBuffer, checkoutBuffer, useAttendanceRules } from '@/lib/rules';
import { toast } from '@/lib/toast';
import type { AttendanceRules as Rules } from '@/types/api';
import { BufferChoice } from './BufferChoice';

// The attendance rules of the company. An admin changes them; each change saves at once.
// A supervisor sees the values but cannot change them.
export function AttendanceRules() {
  const admin = uiRole(useSession()) === 'admin';
  const queryClient = useQueryClient();
  const rules = useAttendanceRules();
  // Each change sends only the changed rule.
  const save = useMutation({
    mutationFn: (change: Partial<Rules>) =>
      api<Rules>('/api/settings/attendance-rules', {
        method: 'PATCH',
        body: JSON.stringify(change),
      }),
    onSuccess: (r, change) => {
      queryClient.setQueryData<Rules>(['attendance-rules'], (old) => ({
        ...(old as Rules),
        ...change,
        ...r,
      }));
      // The Attendance lists and the site reports use the rules.
      queryClient.invalidateQueries({ queryKey: ['attendance'] });
      queryClient.invalidateQueries({ queryKey: ['report-month'] });
      toast('Saved');
    },
  });

  let body;
  if (rules.isPending) body = <LoadingRows label="Loading the attendance rules…" rows={1} />;
  else if (!rules.data)
    body = <ScreenError error={rules.error} plain what="the attendance rules" onRetry={() => rules.refetch()} />;
  else {
    // While a save runs, the controls show the new value.
    const shown: Rules = { ...rules.data, ...(save.isPending ? save.variables : {}) };
    const on = shown.usual_shift_enabled;
    const error = save.error && friendlyError(isApiError(save.error) ? save.error.status : 0, save.error.message);
    // The error shows under the rule that failed.
    const errorFor = (rule: keyof Rules) => (error && save.variables && rule in save.variables ? error : null);
    body = (
      <>
        <p className="text-sm text-muted-foreground">
          For all sites of your company.{admin ? '' : ' Only an admin can change these.'}
        </p>
        <h2 className="mt-6 mb-2.5 text-base font-bold">Shifts</h2>
        <div className="rounded-2xl border bg-card">
          <label
            htmlFor="ar-usual-shift"
            className="tap-card flex min-h-16 cursor-pointer items-center gap-3 rounded-2xl px-4 py-3 has-[:disabled]:cursor-default"
          >
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <strong className="text-base">Usual shift for guards</strong>
              <small id="ar-usual-shift-text" className="text-[13px] text-muted-foreground">
                Show each guard under the usual shift. Guards can still check in to any shift.
              </small>
            </span>
            <Switch
              id="ar-usual-shift"
              checked={on}
              disabled={!admin || save.isPending}
              aria-describedby="ar-usual-shift-text"
              onCheckedChange={(v) => save.mutate({ usual_shift_enabled: v })}
            />
          </label>
        </div>
        <ErrorBanner message={errorFor('usual_shift_enabled')} />
        <h2 className="mt-6 mb-2.5 text-base font-bold">Buffer time</h2>
        <div className="divide-y rounded-2xl border bg-card">
          <BufferChoice
            title="Check-in buffer"
            text="A late check-in up to this time is on time."
            helper="Minutes. Most is 60."
            value={checkinBuffer(shown)}
            readOnly={!admin}
            busy={save.isPending}
            error={errorFor('checkin_buffer_minutes')}
            onChange={(m) => save.mutate({ checkin_buffer_minutes: m })}
          />
          <BufferChoice
            title="Check-out buffer"
            text="A check-out up to this time after the shift end is allowed."
            helper="Minutes. Off: no check-out after the shift end."
            value={checkoutBuffer(shown)}
            readOnly={!admin}
            busy={save.isPending}
            error={errorFor('checkout_buffer_minutes')}
            onChange={(m) => save.mutate({ checkout_buffer_minutes: m })}
          />
        </div>
      </>
    );
  }

  return (
    <Page title="Attendance rules" back={{ to: '/settings', label: 'Settings' }}>
      {body}
    </Page>
  );
}
