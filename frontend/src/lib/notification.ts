// 브라우저 시스템 알림 (다른 탭을 보고 있을 때 전화가 왔음을 알린다)

export function requestNotificationPermission() {
  if ('Notification' in window && Notification.permission === 'default') {
    void Notification.requestPermission()
  }
}

export function showCallNotification(title: string, body: string) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return
  const notification = new Notification(title, { body, tag: 'vpt-call', requireInteraction: true })
  notification.onclick = () => {
    window.focus()
    notification.close()
  }
}
