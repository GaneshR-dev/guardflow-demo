import { api } from '@/lib/api';

// An alert tap can reach the app two ways: a message from the service worker, or a note it leaves.
// Both lead to the same page. This runs on start, on return to the app and on each message.
const go = (path: string) => {
  const here = window.location.pathname + window.location.search;
  if (here !== path && path.startsWith('/app/')) window.location.assign(path);
};

export async function checkPendingAlert(): Promise<void> {
  try {
    const cache = await caches.open('gf-click');
    const hit = await cache.match('/pending');
    if (!hit) return;
    await cache.delete('/pending');
    const note = (await hit.json()) as { url?: string; at?: number };
    if (note.url && note.at && Date.now() - note.at < 2 * 60_000) go(note.url);
  } catch {
    /* no cache support: the link or message path is used */
  }
}

// Last way in: the app opens (or returns) soon after an alert came. Take the user to that alert once.
async function openFreshAlert(): Promise<void> {
  try {
    if (!localStorage.getItem('gf_token')) return;
    const { items } = await api<{ items: { id: string; kind: string; created_at: string; url: string }[] }>(
      '/api/reminders/inbox',
    );
    const seen: string[] = JSON.parse(localStorage.getItem('gf_alerts_seen') || '[]');
    const fresh = items.find(
      (n) => n.kind !== 'test' && !seen.includes(n.id) && Date.now() - Date.parse(n.created_at) < 10 * 60_000,
    );
    if (!fresh) return;
    localStorage.setItem('gf_alerts_seen', JSON.stringify([fresh.id, ...seen].slice(0, 50)));
    go(fresh.url);
  } catch {
    /* not signed in or offline */
  }
}

export function watchAlertTaps(): void {
  void checkPendingAlert().then(openFreshAlert);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') void checkPendingAlert().then(openFreshAlert);
  });
  navigator.serviceWorker?.addEventListener('message', (event) => {
    const data = event.data as { type?: string; url?: string } | undefined;
    if (data?.type === 'open-alert' && data.url) {
      void caches.delete('gf-click');
      go(data.url);
    }
  });
}
