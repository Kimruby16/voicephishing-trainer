import { useEffect } from 'react'
import { useLocation } from 'react-router'
import { isNative, setCallBusy } from '../lib/native.ts'
import { syncCallSchedule } from '../lib/callSchedule.ts'

const isBusyPath = (path: string) => path.startsWith('/training') || path.startsWith('/tutorial')

// 아무때나 전화오기 (앱 전용). 훈련·튜토리얼 중에는 오지 않는다.
// 09:00~21:50 사이 무작위 시각에 기기 알람으로 온다 (lib/callSchedule). 화면이 꺼져 있거나 잠겨 있어도
// 수신 화면이 뜬다 (RootLayout이 처리).
export function useRandomCall() {
  const location = useLocation()

  useEffect(() => {
    if (!isNative) return
    void setCallBusy(isBusyPath(location.pathname))
    syncCallSchedule()
  }, [location.pathname])

  // 다시 보일 때마다 예약을 확인한다 (전화가 왔다 갔거나, 재부팅으로 알람이 지워졌을 수 있음).
  useEffect(() => {
    if (!isNative) return
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') syncCallSchedule()
    }
    document.addEventListener('visibilitychange', handleVisibility)
    return () => document.removeEventListener('visibilitychange', handleVisibility)
  }, [])
}
