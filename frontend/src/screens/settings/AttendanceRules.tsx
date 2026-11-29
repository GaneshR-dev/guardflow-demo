import { useMutation, useQueryClient } from '@tanstack/react-query';
import { uiRole, useSession } from '@/auth/session';
import { ErrorBanner } from '@/components/ErrorBanner';
import { LoadingRows } from '@/components/LoadingRows';
import { ScreenError } from '@/components/ScreenError';
import { Switch } from '@/components/ui/switch';
import { Page } from '@/layout/AppShell';
import { api, friendlyError, isApiError } from '@/lib/api';
import { useAttendanceRules } from '@/lib/rules';
import { toast } from '@/lib/toast';
import type { AttendanceRules as Rules } from '@/types/api';

// The attendance rules of the company. An admin changes them; each change saves at once.
// A supervisor sees the values but cannot change them.
export function AttendanceRules() {
  const admin = uiRole(useSession()) === 'admin';
  const queryClient = useQueryClient();
  const rules = useAttendanceRules();
  const save = useMutation({
    mutationFn: (usual_shift_enabled: boolean) =>
      api<Rules>('/api/settings/attendance-rules', {
        method: 'PATCH',
        body: JSON.stringify({ usual_shift_enabled }),
      }),
    onSuccess: (r, on) => {
      queryClient.setQueryData<Rules>(['attendance-rules'], {
        ...r,
        usual_shift_enabled: r?.usual_shift_enabled ?? on,
      });
      // The Attendance lists and the site reports use the rule.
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
    // While a save runs, the switch shows the new value.
    const on = save.isPending ? !!save.variables : rules.data.usual_shift_enabled;
    const error = save.error && friendlyError(isApiError(save.error) ? save.error.status : 0, save.error.message);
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
              onCheckedChange={(v) => save.mutate(v)}
            />
          </label>
        </div>
        <ErrorBanner message={error} />
      </>
    );
  }

  return (
    <Page title="Attendance rules" back={{ to: '/settings', label: 'Settings' }}>
      {body}
    </Page>
  );
}
