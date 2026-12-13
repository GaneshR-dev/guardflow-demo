import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { ErrorBanner } from '@/components/ErrorBanner';
import { LoadingRows } from '@/components/LoadingRows';
import { ScreenError } from '@/components/ScreenError';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Page } from '@/layout/AppShell';
import { api, friendlyError, isApiError } from '@/lib/api';
import { disablePush, enablePush, pushState, type PushState } from '@/lib/push';
import { toast } from '@/lib/toast';

interface Role {
  role: 'admin' | 'supervisor';
  kind: 'start' | 'late_checkin' | 'late_checkout';
  enabled: boolean;
  all_sites: boolean;
}
interface ShiftCfg {
  id: string;
  site: string;
  name: string;
  shift_start: string;
  shift_end: string;
  lead_minutes: number;
}
interface ReminderSettings {
  enabled: boolean;
  repeat_alerts: boolean;
  quiet_start: string;
  quiet_end: string;
  first_late_minutes: number;
  checkin_cap: number;
  checkout_cap: number;
  roles: Role[];
  shifts: ShiftCfg[];
  devices: number;
  can_edit: boolean;
}

const KIND_LABEL: Record<Role['kind'], string> = {
  start: 'Shift starts soon',
  late_checkin: 'Check-in is late',
  late_checkout: 'Check-out is late',
};

const STATE_TEXT: Record<PushState, string> = {
  unsupported: 'This browser cannot show alerts. Use Chrome on Android or the installed app on iPhone.',
  'needs-install': 'On iPhone, add Guardian to the Home Screen first. Then open it from there and turn alerts on.',
  blocked: 'Alerts are blocked for this app. Allow them in the phone settings.',
  off: 'Alerts are off on this phone.',
  on: 'Alerts are on for this phone.',
};

function DeviceCard({ onChange }: { onChange: () => void }) {
  const [state, setState] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    pushState().then(setState);
  }, []);
  const run = async (fn: () => Promise<PushState>) => {
    setBusy(true);
    setError(null);
    try {
      setState(await fn());
      onChange();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not change alerts.');
    } finally {
      setBusy(false);
    }
  };
  const test = useMutation({
    mutationFn: () => api('/api/reminders/test', { method: 'POST' }),
    onSuccess: () => toast('Test alert sent'),
  });
  return (
    <section className="rounded-2xl border bg-card p-4" aria-labelledby="rem-device">
      <h2 id="rem-device" className="text-base font-bold">
        This phone
      </h2>
      <p className="mt-1 text-sm text-muted-foreground" data-testid="push-state">
        {state ? STATE_TEXT[state] : 'Checking…'}
      </p>
      <ErrorBanner message={error} />
      <div className="mt-3 flex flex-wrap gap-2">
        {state === 'off' && (
          <Button className="h-11" disabled={busy} onClick={() => run(enablePush)}>
            Turn on alerts
          </Button>
        )}
        {state === 'on' && (
          <>
            <Button variant="outline" className="h-11" disabled={test.isPending} onClick={() => test.mutate()}>
              Send test alert now
            </Button>
            <Button variant="outline" className="h-11" disabled={busy} onClick={() => run(disablePush)}>
              Turn off
            </Button>
          </>
        )}
      </div>
      <PhoneGuide />
    </section>
  );
}

function Rules({ data }: { data: ReminderSettings }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState(data);
  const save = useMutation({
    mutationFn: async () => {
      await api('/api/reminders/settings', {
        method: 'PUT',
        body: JSON.stringify({
          enabled: form.enabled,
          repeat_alerts: form.repeat_alerts,
          quiet_start: form.quiet_start,
          quiet_end: form.quiet_end,
          first_late_minutes: form.first_late_minutes,
          checkin_cap: form.checkin_cap,
          checkout_cap: form.checkout_cap,
          roles: form.roles,
        }),
      });
    },
    onSuccess: () => {
      toast('Saved');
      queryClient.invalidateQueries({ queryKey: ['reminder-settings'] });
    },
  });
  const edit = data.can_edit;
  const set = (patch: Partial<ReminderSettings>) => setForm((f) => ({ ...f, ...patch }));
  const setRole = (role: Role, patch: Partial<Role>) =>
    setForm((f) => ({
      ...f,
      roles: f.roles.map((r) => (r.role === role.role && r.kind === role.kind ? { ...r, ...patch } : r)),
    }));
  const number = (v: string, min: number, max: number) => Math.min(max, Math.max(min, Number(v) || min));
  const error = save.error && friendlyError(isApiError(save.error) ? save.error.status : 0, save.error.message);
  return (
    <>
      <h2 className="mt-6 mb-2.5 text-base font-bold">Alert rules</h2>
      <p className="mb-2 text-sm text-muted-foreground">
        For all sites of your company.{edit ? '' : ' Only an admin can change these.'}
      </p>
      <div className="divide-y rounded-2xl border bg-card">
        <label className="flex min-h-14 items-center justify-between gap-3 px-4 py-3">
          <strong className="text-base">Send shift alerts</strong>
          <Switch checked={form.enabled} disabled={!edit} onCheckedChange={(v) => set({ enabled: v })} />
        </label>
        <div className="px-4 py-3">
          <label className="flex min-h-11 items-center justify-between gap-3">
            <strong className="text-base">Repeat alerts</strong>
            <Switch
              checked={form.repeat_alerts}
              disabled={!edit}
              onCheckedChange={(v) => set({ repeat_alerts: v })}
              aria-label="Repeat alerts"
            />
          </label>
          <small className="block text-[13px] text-muted-foreground">
            {form.repeat_alerts
              ? 'An alert repeats until the work is done. On the shift page, tap Snooze to pause it for 1 hour, or choose a time with Snooze until.'
              : 'Each late shift sends one alert only.'}
          </small>
        </div>
        <div className="px-4 py-3">
          <strong className="block text-base">Quiet hours</strong>
          <small className="block text-[13px] text-muted-foreground">No alerts are sent in this time.</small>
          <div className="mt-2 flex items-center gap-2">
            <Input
              aria-label="Quiet hours start"
              type="time"
              className="h-11"
              value={form.quiet_start}
              disabled={!edit}
              onChange={(e) => set({ quiet_start: e.target.value })}
            />
            <span>to</span>
            <Input
              aria-label="Quiet hours end"
              type="time"
              className="h-11"
              value={form.quiet_end}
              disabled={!edit}
              onChange={(e) => set({ quiet_end: e.target.value })}
            />
          </div>
        </div>
        <div className="px-4 py-3">
          <strong className="block text-base">First late alert</strong>
          <small className="block text-[13px] text-muted-foreground">Minutes after the shift start or end.</small>
          <Input
            aria-label="First late alert minutes"
            type="number"
            inputMode="numeric"
            className="mt-2 h-11 w-28"
            value={form.first_late_minutes}
            disabled={!edit}
            onChange={(e) => set({ first_late_minutes: number(e.target.value, 5, 60) })}
          />
        </div>
      </div>
      <h2 className="mt-6 mb-2.5 text-base font-bold">Who gets alerts</h2>
      <ul className="flex flex-col gap-2.5">
        {(['admin', 'supervisor'] as const).map((role) => (
          <li key={role} className="rounded-2xl border bg-card p-4">
            <strong className="block text-base capitalize">{role}</strong>
            {role === 'supervisor' && (
              <label className="mt-2 flex items-center justify-between gap-3 text-sm">
                <span>Supervisors also get alerts</span>
                <Switch
                  aria-label="Supervisors also get alerts"
                  checked={form.roles.some((r) => r.role === 'supervisor' && r.enabled)}
                  disabled={!edit}
                  onCheckedChange={(v) =>
                    setForm((f) => ({
                      ...f,
                      roles: f.roles.map((r) => (r.role === 'supervisor' ? { ...r, enabled: v } : r)),
                    }))
                  }
                />
              </label>
            )}
            {form.roles
              .filter(
                (r) =>
                  r.role === role &&
                  (role !== 'supervisor' || form.roles.some((x) => x.role === 'supervisor' && x.enabled)),
              )
              .map((r) => (
                <label key={r.kind} className="mt-2 flex items-center justify-between gap-3 text-sm">
                  <span>{KIND_LABEL[r.kind]}</span>
                  <Switch
                    aria-label={`${role}: ${KIND_LABEL[r.kind]}`}
                    checked={r.enabled}
                    disabled={!edit}
                    onCheckedChange={(v) => setRole(r, { enabled: v })}
                  />
                </label>
              ))}
            <small className="mt-2 block text-[13px] text-muted-foreground">
              {role === 'supervisor'
                ? 'A supervisor gets alerts for the sites assigned to them.'
                : 'An admin gets alerts for all sites.'}
            </small>
          </li>
        ))}
      </ul>
      <ErrorBanner message={error} />
      {edit && (
        <Button className="mt-4 h-12 w-full" disabled={save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? 'Saving…' : 'Save alert rules'}
        </Button>
      )}
    </>
  );
}

// Shift alerts: turn them on for this phone, see recent alerts, and set the rules.
function PhoneGuide() {
  const [tab, setTab] = useState<'iphone' | 'android'>(/Android/.test(navigator.userAgent) ? 'android' : 'iphone');
  return (
    <div className="mt-4 rounded-xl bg-muted/50 p-3 text-sm" data-testid="phone-guide">
      <div role="tablist" aria-label="Phone type" className="mb-2 flex gap-2">
        {(['iphone', 'android'] as const).map((t) => (
          <Button
            key={t}
            role="tab"
            aria-selected={tab === t}
            size="sm"
            variant={tab === t ? 'default' : 'outline'}
            className="h-10"
            onClick={() => setTab(t)}
          >
            {t === 'iphone' ? 'On iPhone' : 'On Android'}
          </Button>
        ))}
      </div>
      {tab === 'iphone' ? (
        <ol className="list-decimal space-y-1 pl-5" data-testid="iphone-guide">
          <li>Open this page in Safari. Tap Share, then Add to Home Screen, then Add.</li>
          <li>Open Guardian from the icon on the Home Screen. Do not use Safari.</li>
          <li>Come back to this screen and tap Turn on alerts. Tap Allow.</li>
          <li>Tap Send test alert now to check.</li>
        </ol>
      ) : (
        <ol className="list-decimal space-y-1 pl-5" data-testid="android-guide">
          <li>Open this page in Chrome. Tap the menu (three dots).</li>
          <li>Tap Install app or Add to Home screen, then Install.</li>
          <li>Open Guardian from the icon. Tap Turn on alerts, then Allow.</li>
          <li>Tap Send test alert now to check.</li>
        </ol>
      )}
    </div>
  );
}

export function Reminders() {
  const queryClient = useQueryClient();
  const settings = useQuery({
    queryKey: ['reminder-settings'],
    queryFn: () => api<ReminderSettings>('/api/reminders/settings'),
  });
  let body;
  if (settings.isPending) body = <LoadingRows label="Loading shift alerts…" rows={2} />;
  else if (!settings.data)
    body = <ScreenError error={settings.error} plain what="the shift alerts" onRetry={() => settings.refetch()} />;
  else
    body = (
      <>
        <DeviceCard onChange={() => queryClient.invalidateQueries({ queryKey: ['reminder-settings'] })} />
        <Rules key={JSON.stringify(settings.data)} data={settings.data} />
      </>
    );
  return (
    <Page title="Shift alerts" back={{ to: '/settings', label: 'Settings' }}>
      {body}
    </Page>
  );
}
