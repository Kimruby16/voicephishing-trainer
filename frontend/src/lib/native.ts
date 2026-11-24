import { Capacitor, registerPlugin } from '@capacitor/core'

// Android 앱(Capacitor)에서만 쓰는 네이티브 기능 창구 (Kotlin FakeCallPlugin).
// PC 브라우저에서는 isNative가 false라서 호출하는 쪽이 웹 동작을 그대로 쓴다.

export type CallInfo = { callerName: string; callerNumber: string }
type CallEvent = CallInfo & { id: number }
type LaunchState = { incoming: boolean } & Partial<CallEvent>
type CallStatus = {
  notifications: boolean
  fullScreenIntent: boolean
  exactAlarm: boolean
  microphone: boolean
  sdk: number
}

type FakeCallPlugin = {
  scheduleCall(options: { seconds: number } & CallInfo): Promise<{ exact: boolean }>
  cancelCall(): Promise<void>
  setBusy(options: { busy: boolean }): Promise<void>
  stopRinging(): Promise<void>
  releaseLockScreen(): Promise<void>
  getLaunchState(): Promise<LaunchState>
  checkStatus(): Promise<CallStatus>
  requestNotificationPermission(): Promise<{ granted: boolean }>
  requestMicrophonePermission(): Promise<{ granted: boolean }>
  openFullScreenIntentSettings(): Promise<void>
  openAppSettings(): Promise<void>
  getBuildInfo(): Promise<{ dev: boolean }>
  setRedFlagListening(options: { listening: boolean }): Promise<void>
  setRealCallListening(options: { listening: boolean }): Promise<void>
  addListener(event: 'incomingCall', listener: (call: CallEvent) => void): Promise<{ remove: () => Promise<void> }>
  addListener(event: 'redFlag' | 'realCall', listener: () => void): Promise<{ remove: () => Promise<void> }>
}

const FakeCall = registerPlugin<FakeCallPlugin>('FakeCall')

export const isNative = Capacitor.isNativePlatform()

export const scheduleCall = (seconds: number, call: CallInfo) => FakeCall.scheduleCall({ seconds, ...call })

export const cancelCall = () => FakeCall.cancelCall()

// 훈련·튜토리얼 중에는 예약 시각이 되어도 전화를 띄우지 않게 한다.
export const setCallBusy = (busy: boolean) => FakeCall.setBusy({ busy })

export const stopRinging = () => (isNative ? FakeCall.stopRinging() : Promise.resolve())

export const releaseLockScreen = () => (isNative ? FakeCall.releaseLockScreen() : Promise.resolve())

// 권한을 하나씩 따로 묻고 확인한다 (튜토리얼·훈련 시작에서 시점이 다르다). 웹과 묶은 쪽은 lib/permissions.ts
export const checkCallStatus = () => FakeCall.checkStatus()
export const requestNativeNotification = () => FakeCall.requestNotificationPermission()
export const requestNativeMicrophone = () => FakeCall.requestMicrophonePermission()
export const openFullScreenIntentSettings = () => FakeCall.openFullScreenIntentSettings()
export const openAppSettings = () => FakeCall.openAppSettings()

// 개발자 앱(Android dev flavor)인지
export const getBuildInfo = () => FakeCall.getBuildInfo()

// 소리 버튼 두 개 동시 누름(위험 신호)을 받는다. 받는 동안은 볼륨이 바뀌지 않는다 (MainActivity.dispatchKeyEvent)
export function onRedFlagButtons(handler: () => void) {
  void FakeCall.setRedFlagListening({ listening: true })
  const listener = FakeCall.addListener('redFlag', handler)
  return () => {
    void FakeCall.setRedFlagListening({ listening: false })
    void listener.then((l) => l.remove())
  }
}

// 훈련 통화 중에 실제 전화가 오면 한 번 알린다.
export function onRealCall(handler: () => void) {
  const listener = FakeCall.addListener('realCall', handler)
  void FakeCall.setRealCallListening({ listening: true })
  return () => {
    void FakeCall.setRealCallListening({ listening: false })
    void listener.then((l) => l.remove())
  }
}

// 홈 토글: 알림 권한을 받고, 잠금화면 수신에 필요한 전체 화면 알림이 꺼져 있으면 설정 화면을 바로 연다.
export async function requestCallPermissions() {
  await FakeCall.requestNotificationPermission()
  const status = await FakeCall.checkStatus()
  if (!status.fullScreenIntent) await FakeCall.openFullScreenIntentSettings()
}

// 전화가 오면 한 번만 알린다.
// 앱이 꺼져 있다가 켜지면 이벤트가 늦게 오거나 놓칠 수 있어서 시작할 때 직접 물어보는 것도 함께 쓰고,
// 같은 전화(id)가 두 경로로 오면 한 번만 처리한다.
let lastCallId: number | undefined

export function onIncomingCall(handler: (call: CallInfo) => void) {
  const handle = (call: Partial<CallEvent>) => {
    if (call.id === undefined || call.id === lastCallId) return
    lastCallId = call.id
    handler({ callerName: call.callerName ?? '', callerNumber: call.callerNumber ?? '' })
  }

  void FakeCall.getLaunchState().then((state) => {
    if (state.incoming) handle(state)
  })
  const listener = FakeCall.addListener('incomingCall', handle)
  return () => void listener.then((l) => l.remove())
}
