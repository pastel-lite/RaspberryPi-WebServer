self.addEventListener('push', event => {
  let message = {};
  try { message = event.data ? event.data.json() : {}; } catch (_) {}
  event.waitUntil(self.registration.showNotification(message.title || '냉동고 경고', {body: message.body || '냉동고 상태를 확인해주세요.', tag: 'freezer-alert'}));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(windows => windows.length ? windows[0].focus() : clients.openWindow('/')));
});
