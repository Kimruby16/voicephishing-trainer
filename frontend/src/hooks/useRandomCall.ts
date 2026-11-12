import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router'
import { loadRandomCall, loadTutorialDone } from '../lib/settingsStorage.ts'
import { showCallNotification } from '../lib/notification.ts'
import { cancelCall, isNative, scheduleCall, setCallBusy } from '../lib/native.ts'
import { CALL_TEST_MODE, syncCallSchedule } from '../lib/callSchedule.ts'
import { mockScenario } from '../mocks/scenario.ts'

// 브라우저와 앱 테스트 빌드: 랜덤 대신 고정 시간 뒤에 전화가 온다.
const RANDOM_CALL_DELAY_MS = 30_000
const CALL_TITLE = '📞 전화가 왔어요'

const isBusyPath = (path: string) => path.startsWith('/training') || path.startsWith('/tutorial')

// 아무때나 전화오기. 훈련·튜토리얼 중에는 오지 않는다.
// - 앱: 09:00~21:50 사이 무작위 시각에 기기 알람으로 온다 (lib/callSchedule). 화면이 꺼져 있거나 잠겨 있어도
//   수신 화면이 뜬다 (RootLayout이 처리). 테스트 빌드는 앱을 벗어나고 30초 뒤에 온다.
// - 브라우저: 다른 탭을 보는 동안 30초 타이머를 돌리고, 시스템 알림과 탭 제목으로 알린 뒤
//   돌아왔을 때 수신 팝업을 띄운다.
export function useRandomCall() {
  const location = useLocation()
  const pathRef = useRef(location.pathname)
  const [pending, setPending] = useState(false)

  useEffect(() => {
    pathRef.current = location.pathname
    if (!isNative) return
    void setCallBusy(isBusyPath(location.pathname))
    syncCallSchedule()
  }, [location.pathname])

  useEffect(() => {
    const originalTitle = document.title
    let timer: ReturnType<typeof setTimeout> | undefined

    const canCall = () => loadRandomCall() && loadTutorialDone() && !isBusyPath(pathRef.current)

    // 앱 배포용: 다시 보일 때마다 예약을 확인한다 (전화가 왔다 갔거나, 재부팅으로 알람이 지워졌을 수 있음).
    const handleVisibilityNative = () => {
      if (document.visibilityState === 'visible') syncCallSchedule()
    }

    // 앱 테스트 빌드: 앱을 벗어나면 30초 뒤 전화, 그 전에 돌아오면 취소
    const handleVisibilityNativeTest = () => {
      if (document.visibilityState === 'visible') {
        void cancelCall()
        return
      }
      if (!canCall()) return
      void scheduleCall(RANDOM_CALL_DELAY_MS / 1000, {
        callerName: mockScenario.callerName,
        callerNumber: mockScenario.callerNumber,
      })
    }

    const handleVisibilityWeb = () => {
      clearTimeout(timer)
      if (document.visibilityState === 'visible') {
        document.title = originalTitle
        return
      }
      if (!canCall()) return
      timer = setTimeout(() => {
        if (!canCall()) return
        setPending(true)
        document.title = CALL_TITLE
        showCallNotification(CALL_TITLE, `${mockScenario.callerName} · ${mockScenario.callerNumber}`)
      }, RANDOM_CALL_DELAY_MS)
    }

    const handleVisibility = !isNative
      ? handleVisibilityWeb
      : CALL_TEST_MODE
        ? handleVisibilityNativeTest
        : handleVisibilityNative
    document.addEventListener('visibilitychange', handleVisibility)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  }, [])

  return { pending, dismiss: () => setPending(false) }
}
