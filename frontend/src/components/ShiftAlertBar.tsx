import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Clock } from 'lucide-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { api } from '@/lib/api';
import { toast } from '@/lib/toast';

interface Note {
  id: string;
  kind: string;
  title: string;
  body: string;
  read: boolean;
  url: string;
  action_token: string;
}

// The open alert for this site, with the two ways to pause it. Shown above the guard list,
// where the late work is done. Hidden when the admin turned repeat alerts off.
export function ShiftAlertBar({ siteId }: { siteId: string }) {
  const queryClient = useQueryClient();
  const [until, setUntil] = useState('');
  const inbox = useQuery({
    queryKey: ['reminder-inbox'],
    queryFn: () => api<{ items: Note[] }>('/api/reminders/inbox'),
    refetchInterval: 60_000,
  });
  const settings = useQuery({
    queryKey: ['reminder-settings'],
    queryFn: () => api<{ repeat_alerts: boolean }>('/api/reminders/settings'),
  });
  const snooze = useMutation({
    mutationFn: (v: { token: string; until?: string }) =>
      api('/api/reminders/action', {
        method: 'POST',
        body: JSON.stringify({ token: v.token, action: 'snooze', hours: 1, until: v.until }),
      }),
    onSuccess: (_r, v) => {
      toast(v.until ? `Snoozed until ${v.until}` : 'Snoozed for 1 hour');
      queryClient.invalidateQueries({ queryKey: ['reminder-inbox'] });
    },
  });
  const note = (inbox.data?.items ?? []).find(
    (n) => n.kind !== 'test' && !n.read && n.url.includes(`location=${encodeURIComponent(siteId)}`),
  );
  if (!note || settings.data?.repeat_alerts === false) return null;
  return (
    <section
      aria-label="Shift alert"
      data-testid="shift-alert-bar"
      className="mt-3 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm dark:bg-card"
    >
      <strong className="block text-[15px]">{note.title}</strong>
      <span className="block text-muted-foreground">{note.body}</span>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          className="h-11"
          disabled={snooze.isPending}
          onClick={() => snooze.mutate({ token: note.action_token })}
        >
          Snooze 1 h
        </Button>
        <label className="flex items-center gap-2">
          <Clock className="size-[18px]" aria-hidden="true" />
          <span className="sr-only">Snooze until</span>
          <Input
            aria-label="Snooze until"
            type="time"
            className="h-11 w-32"
            value={until}
            onChange={(e) => setUntil(e.target.value)}
          />
        </label>
        <Button
          size="sm"
          className="h-11"
          disabled={!until || snooze.isPending}
          onClick={() => snooze.mutate({ token: note.action_token, until })}
        >
          Snooze until
        </Button>
      </div>
    </section>
  );
}
