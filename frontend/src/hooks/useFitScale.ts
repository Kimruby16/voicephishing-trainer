import { useEffect, useRef, useState } from 'react'

// 감싼 요소의 높이에 맞춰, designHeight로 그린 그림을 몇 배로 보여줄지 계산한다. 최대 1배.
export function useFitScale<T extends HTMLElement>(designHeight: number) {
  const ref = useRef<T>(null)
  const [scale, setScale] = useState(1)

  useEffect(() => {
    const element = ref.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => {
      setScale(Math.min(1, entry.contentRect.height / designHeight))
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [designHeight])

  return [ref, scale] as const
}
