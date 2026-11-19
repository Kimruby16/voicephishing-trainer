import { isNative, requestCallPermissions } from './native.ts'

// 전화가 왔음을 알리기 위한 권한.
// 브라우저: 다른 탭을 보고 있을 때 시스템 알림 / 앱: 알림 + 잠금화면 수신에 필요한 전체 화면 알림
export function requestNotificationPermission() {
  if (isNative) {
    void requestCallPermissions()
    return
  }
  if ('Notification' in window && Notification.permission === 'default') {
    void Notification.requestPermission()
  }
}
