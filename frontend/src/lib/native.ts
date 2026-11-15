import { Capacitor, registerPlugin } from '@capacitor/core'

// Android 앱(Capacitor)에서만 쓰는 네이티브 기능 창구 (Kotlin FakeCallPlugin).
// PC 브라우저에서는 isNative가 false라서 호출하는 쪽이 웹 동작을 그대로 쓴다.

export type CallInfo = { callerName: string; callerNumber: string }
type CallEvent = CallInfo & { id: number }
type LaunchState = { incoming: boolean } & Partial<CallEvent>
type CallStatus = { notifications: boolean; fullScreenIntent: boolean; exactAlarm: boolean; sdk: number }

type FakeCallPlugin = {
  getClientInfo(): Promise<{ appVersion: string; buildType: 'dev' | 'release'; platform: 'android' }>
  setVolumeDetection(options: { enabled: boolean }): Promise<void>
  saveTrainingJson(options: { fileName: string; json: string }): Promise<{ saved: boolean }>
  scheduleCall(options: { seconds: number } & CallInfo): Promise<{ exact: boolean }>
  cancelCall(): Promise<void>
  setBusy(options: { busy: boolean }): Promise<void>
  stopRinging(): Promise<void>
  releaseLockScreen(): Promise<void>
  getLaunchState(): Promise<LaunchState>
  checkStatus(): Promise<CallStatus>
  requestNotificationPermission(): Promise<{ granted: boolean }>
  openFullScreenIntentSettings(): Promise<void>
  addListener(event: 'incomingCall', listener: (call: CallEvent) => void): Promise<{ remove: () => Promise<void> }>
  addListener(event: 'volumeChord', listener: (event: { pressedAtUnixMs: number }) => void): Promise<{ remove: () => Promise<void> }>
}

const FakeCall = registerPlugin<FakeCallPlugin>('FakeCall')

export const isNative = Capacitor.isNativePlatform()
export const getClientInfo = () => isNative ? FakeCall.getClientInfo() : Promise.resolve(null)
export const setVolumeDetection = (enabled: boolean) => isNative ? FakeCall.setVolumeDetection({ enabled }) : Promise.resolve()
export const onVolumeChord = (listener: (event: { pressedAtUnixMs: number }) => void) => FakeCall.addListener('volumeChord', listener)
export const saveTrainingJson = (fileName: string, json: string) => FakeCall.saveTrainingJson({ fileName, json })

export const scheduleCall = (seconds: number, call: CallInfo) => FakeCall.scheduleCall({ seconds, ...call })

export const cancelCall = () => FakeCall.cancelCall()

// 훈련·튜토리얼 중에는 예약 시각이 되어도 전화를 띄우지 않게 한다.
export const setCallBusy = (busy: boolean) => FakeCall.setBusy({ busy })

export const stopRinging = () => (isNative ? FakeCall.stopRinging() : Promise.resolve())

export const releaseLockScreen = () => (isNative ? FakeCall.releaseLockScreen() : Promise.resolve())

// 알림 권한을 받고, 잠금화면 수신에 필요한 전체 화면 알림이 꺼져 있으면 설정 화면을 연다.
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
