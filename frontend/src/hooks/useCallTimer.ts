import { useEffect, useState } from 'react'

// 통화가 연결된 시각부터 지난 초를 센다.
export function useCallTimer(connectedAt: number | null) {
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    if (connectedAt === null) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [connectedAt])

  return connectedAt === null ? 0 : Math.max(0, Math.floor((now - connectedAt) / 1000))
}

export function formatCallTime(seconds: number) {
  const mm = String(Math.floor(seconds / 60)).padStart(2, '0')
  const ss = String(seconds % 60).padStart(2, '0')
  return `${mm}:${ss}`
}
