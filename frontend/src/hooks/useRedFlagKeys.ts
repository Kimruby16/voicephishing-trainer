import { useEffect, useRef } from 'react'
import { isNative, onVolumeChord, setVolumeDetection } from '../lib/native.ts'

const SIMULTANEOUS_MS = 500

// Android 볼륨 버튼 두 개를 동시에 누르는 동작을 키보드 A+D로 흉내 낸다.
// 글자가 아니라 키 위치(code)로 판단해서 대소문자·한/영 자판과 상관없이 동작한다.
export function useRedFlagKeys(enabled: boolean, onDetect: (pressedAtDeviceUnixMs?: number) => void) {
  const onDetectRef = useRef(onDetect)

  useEffect(() => {
    onDetectRef.current = onDetect
  })

  useEffect(() => {
    if (!enabled) return

    if (isNative) {
      let disposed = false
      const listener = onVolumeChord(({ pressedAtUnixMs }) => {
        if (!disposed) onDetectRef.current(pressedAtUnixMs)
      })
      void listener.then(async () => { if (!disposed) await setVolumeDetection(true) })
      return () => {
        disposed = true
        void setVolumeDetection(false)
        void listener.then((entry) => entry.remove())
      }
    }

    const down = new Set<string>()
    let firstPressedAt = 0
    let detected = false

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.repeat) return
      if (event.code !== 'KeyA' && event.code !== 'KeyD') return

      if (down.size === 0) firstPressedAt = performance.now()
      down.add(event.code)
      if (down.size === 2 && !detected && performance.now() - firstPressedAt <= SIMULTANEOUS_MS) {
        detected = true
        onDetectRef.current(Date.now())
      }
    }
    const handleKeyUp = (event: KeyboardEvent) => {
      down.delete(event.code)
      if (down.size === 0) detected = false
    }
    const reset = () => { down.clear(); detected = false }

    window.addEventListener('keydown', handleKeyDown)
    window.addEventListener('keyup', handleKeyUp)
    window.addEventListener('blur', reset)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('keyup', handleKeyUp)
      window.removeEventListener('blur', reset)
    }
  }, [enabled])
}
