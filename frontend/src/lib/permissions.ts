import {
  checkCallStatus,
  isNative,
  openAppSettings,
  openFullScreenIntentSettings,
  requestNativeMicrophone,
  requestNativeNotification,
} from './native.ts'

// 튜토리얼과 훈련 시작에서 쓰는 권한 확인·요청. 앱은 FakeCallPlugin, 브라우저는 웹 API로 처리한다.

// 마이크: 없으면 훈련을 할 수 없다.
export async function hasMicrophone() {
  if (isNative) return (await checkCallStatus()).microphone
  try {
    const status = await navigator.permissions.query({ name: 'microphone' as PermissionName })
    return status.state === 'granted'
  } catch {
    // 권한 상태를 물을 수 없는 브라우저는 막지 않는다.
    return true
  }
}

export async function requestMicrophone() {
  if (isNative) return (await requestNativeMicrophone()).granted
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    stream.getTracks().forEach((track) => track.stop())
    return true
  } catch {
    return false
  }
}

// 알림: 없어도 훈련은 되지만 아무때나 전화가 오지 않는다.
export async function hasNotification() {
  if (isNative) return (await checkCallStatus()).notifications
  return !('Notification' in window) || Notification.permission === 'granted'
}

export async function requestNotification() {
  if (isNative) {
    await requestNativeNotification()
    return
  }
  if ('Notification' in window && Notification.permission === 'default') await Notification.requestPermission()
}

// 전체 화면 알림: 팝업이 없어 설정에서 켜야 한다. 브라우저에는 없는 권한이다.
export async function needsFullScreenSetting() {
  return isNative && !(await checkCallStatus()).fullScreenIntent
}

export { openAppSettings, openFullScreenIntentSettings }

// 설정 > 권한 확인: 훈련 전화에 필요한 권한 중 꺼진 것의 개수
export async function countOffPermissions() {
  const on = await Promise.all([hasMicrophone(), hasNotification(), needsFullScreenSetting().then((needs) => !needs)])
  return on.filter((granted) => !granted).length
}
