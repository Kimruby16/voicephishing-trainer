import { useEffect, useRef } from 'react'
import { isNative, onRedFlagButtons } from '../lib/native.ts'

const SIMULTANEOUS_MS = 500
const COOLDOWN_MS = 1000

// 소리 버튼 두 개를 동시에 누르는 동작(위험 신호).
// 앱은 실제 볼륨 버튼을 Kotlin(MainActivity)에서 받고, 브라우저는 키보드 A+D로 흉내 낸다.
// 키보드는 글자가 아니라 키 위치(code)로 판단해서 대소문자·한/영 자판과 상관없이 동작한다.
export function useRedFlagKeys(enabled: boolean, onDetect: () => void) {
  const onDetectRef = useRef(onDetect)

  useEffect(() => {
    onDetectRef.current = onDetect
  })

  useEffect(() => {
    if (!enabled) return

    let lastA = -Infinity
    let lastD = -Infinity
    let lockedUntil = 0

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.repeat) return
      if (event.code !== 'KeyA' && event.code !== 'KeyD') return

      const now = performance.now()
      if (now < lockedUntil) return

      if (event.code === 'KeyA') lastA = now
      else lastD = now

      if (Math.abs(lastA - lastD) <= SIMULTANEOUS_MS) {
        lockedUntil = now + COOLDOWN_MS
        lastA = -Infinity
        lastD = -Infinity
        onDetectRef.current()
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    const stopButtons = isNative ? onRedFlagButtons(() => onDetectRef.current()) : undefined
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      stopButtons?.()
    }
  }, [enabled])
}
