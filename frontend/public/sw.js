// Guardian service worker: shows shift alerts and handles the alert buttons.
// It does not cache pages, so the app always shows live data.
const ACTIONS = [{ action: 'snooze', title: 'Snooze 1 hour' }];

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: 'Guardian', body: event.data ? event.data.text() : '' };
  }
  const isShiftAlert = data.kind && data.kind !== 'test';
  event.waitUntil(
    self.registration.showNotification(data.title || 'Guardian', {
      body: data.body || '',
      icon: '/app/icons/icon-192.png',
      badge: '/app/icons/icon-192.png',
      tag: data.id,
      data,
      actions: isShiftAlert ? ACTIONS : [],
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  const data = event.notification.data || {};
  event.notification.close();
  if ((event.action === 'snooze' || event.action === 'stop') && data.token) {
    event.waitUntil(
      fetch('/api/reminders/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: data.token, action: event.action, hours: 1 }),
      }).catch(() => {}),
    );
    return;
  }
  const path = data.url || '/app/attendance';
  const url = new URL(path, self.location.origin).href;
  event.waitUntil(
    (async () => {
      // iPhone may ignore the link when it opens the app. So also leave a note the app reads on start.
      try {
        const cache = await caches.open('gf-click');
        await cache.put('/pending', new Response(JSON.stringify({ url: path, at: Date.now() })));
      } catch {
        /* the link below still works on most phones */
      }
      const list = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const client of list) {
        if ('focus' in client) {
          try {
            await client.focus();
            client.postMessage({ type: 'open-alert', url: path });
            return;
          } catch {
            /* try the next way */
          }
        }
      }
      await self.clients.openWindow(url);
    })(),
  );
});
