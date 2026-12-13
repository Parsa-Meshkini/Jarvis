// Free browser notifications (no SMS provider needed).

export const notificationsSupported = () => typeof window !== 'undefined' && 'Notification' in window

export const notificationsOn = () => notificationsSupported() && Notification.permission === 'granted'

export async function enableNotifications() {
  if (!notificationsSupported()) return false
  return (await Notification.requestPermission()) === 'granted'
}

/** Shows a notification only when the tab is in the background. */
export function notify(title, body) {
  if (!notificationsOn() || document.visibilityState === 'visible') return
  try {
    new Notification(title, { body, icon: '/android-chrome-192x192.png' })
  } catch {
    /* some browsers only allow notifications from a service worker */
  }
}
