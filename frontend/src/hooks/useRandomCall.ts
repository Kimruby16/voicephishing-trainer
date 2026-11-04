import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router'
import { loadRandomCall, loadTutorialDone } from '../lib/settingsStorage.ts'
import { showCallNotification } from '../lib/notification.ts'
import { cancelCall, isNative, scheduleCall } from '../lib/native.ts'
import { mockScenario } from '../mocks/scenario.ts'

// 목업이라 랜덤 대신 고정 시간 뒤에 전화가 온다.
const RANDOM_CALL_DELAY_MS = 30_000
const CALL_TITLE = '📞 전화가 왔어요'

// 아무때나 전화오기: 우리 앱이 가려진 상태로 30초가 지나면 전화가 온다.
// 우리 앱을 보고 있을 때나 훈련·튜토리얼 중에는 오지 않는다.
// 브라우저: 다른 탭을 보는 동안 타이머를 돌리고, 시스템 알림과 탭 제목으로 알린 뒤 돌아왔을 때 수신 팝업을 띄운다.
// 앱: 앱이 뒤로 가면 기기 알람을 예약한다. 화면이 꺼져 있거나 잠겨 있어도 수신 화면이 뜬다 (RootLayout이 처리).
export function useRandomCall() {
  const location = useLocation()
  const pathRef = useRef(location.pathname)
  const [pending, setPending] = useState(false)

  useEffect(() => {
    pathRef.current = location.pathname
  }, [location.pathname])

  useEffect(() => {
    const originalTitle = document.title
    let timer: ReturnType<typeof setTimeout> | undefined

    const canCall = () => {
      const path = pathRef.current
      return loadRandomCall() && loadTutorialDone() && !path.startsWith('/training') && !path.startsWith('/tutorial')
    }

    const handleVisibilityNative = () => {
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

    const handleVisibility = isNative ? handleVisibilityNative : handleVisibilityWeb
    document.addEventListener('visibilitychange', handleVisibility)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  }, [])

  return { pending, dismiss: () => setPending(false) }
}
