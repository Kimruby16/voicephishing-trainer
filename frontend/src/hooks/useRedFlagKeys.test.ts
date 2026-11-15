// @vitest-environment jsdom
import { cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useRedFlagKeys } from './useRedFlagKeys.ts'

beforeEach(() => vi.useFakeTimers())
afterEach(() => { cleanup(); vi.useRealTimers() })
const key = (type: 'keydown' | 'keyup', code: string, repeat = false) =>
  window.dispatchEvent(new KeyboardEvent(type, { code, repeat }))

it('records one held chord, ignores repeat, and requires both keys to be released', () => {
  const detect = vi.fn()
  renderHook(() => useRedFlagKeys(true, detect))
  key('keydown', 'KeyA')
  vi.advanceTimersByTime(200)
  key('keydown', 'KeyD')
  expect(detect).toHaveBeenCalledExactlyOnceWith(Date.now())
  key('keydown', 'KeyD', true)
  key('keyup', 'KeyD')
  key('keydown', 'KeyD')
  expect(detect).toHaveBeenCalledTimes(1)
  key('keyup', 'KeyA')
  key('keyup', 'KeyD')
  key('keydown', 'KeyD')
  key('keydown', 'KeyA')
  expect(detect).toHaveBeenCalledTimes(2)
})

it('does not accept sequential taps or keys pressed more than 500 ms apart', () => {
  const detect = vi.fn()
  renderHook(() => useRedFlagKeys(true, detect))
  key('keydown', 'KeyA'); key('keyup', 'KeyA'); key('keydown', 'KeyD'); key('keyup', 'KeyD')
  key('keydown', 'KeyA')
  vi.advanceTimersByTime(501)
  key('keydown', 'KeyD')
  expect(detect).not.toHaveBeenCalled()
})

it('clears held keys on blur and disables detection outside an active call', () => {
  const detect = vi.fn()
  const { rerender, unmount } = renderHook(({ enabled }) => useRedFlagKeys(enabled, detect), { initialProps: { enabled: true } })
  key('keydown', 'KeyA')
  window.dispatchEvent(new Event('blur'))
  key('keydown', 'KeyD')
  expect(detect).not.toHaveBeenCalled()
  rerender({ enabled: false })
  key('keydown', 'KeyA'); key('keydown', 'KeyD')
  expect(detect).not.toHaveBeenCalled()
  unmount()
})
