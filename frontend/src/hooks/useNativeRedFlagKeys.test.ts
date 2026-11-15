// @vitest-environment jsdom
import { cleanup, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useRedFlagKeys } from './useRedFlagKeys.ts'

const bridge = vi.hoisted(() => ({ listen: vi.fn(), enable: vi.fn().mockResolvedValue(undefined) }))
vi.mock('../lib/native.ts', () => ({ isNative: true, onVolumeChord: bridge.listen, setVolumeDetection: bridge.enable }))
afterEach(() => { cleanup(); vi.clearAllMocks() })

it('preserves the OS key time across a delayed bridge callback and removes the listener', async () => {
  let callback!: (event: { pressedAtUnixMs: number }) => void
  const remove = vi.fn().mockResolvedValue(undefined)
  bridge.listen.mockImplementation((listener) => { callback = listener; return Promise.resolve({ remove }) })
  const detect = vi.fn()
  const { unmount } = renderHook(() => useRedFlagKeys(true, detect))
  await Promise.resolve()
  callback({ pressedAtUnixMs: 123456 })
  expect(detect).toHaveBeenCalledExactlyOnceWith(123456)
  unmount()
  await Promise.resolve()
  expect(remove).toHaveBeenCalledOnce()
  expect(bridge.enable).toHaveBeenLastCalledWith(false)
  callback({ pressedAtUnixMs: 123999 })
  expect(detect).toHaveBeenCalledTimes(1)
})

it('never enables native keys if the listener registration completes after unmount', async () => {
  let resolve!: (value: unknown) => void
  const remove = vi.fn().mockResolvedValue(undefined)
  bridge.listen.mockImplementation(() => new Promise((done) => { resolve = done }))
  const { unmount } = renderHook(() => useRedFlagKeys(true, vi.fn()))
  unmount()
  resolve({ remove })
  await Promise.resolve()
  await Promise.resolve()
  expect(bridge.enable).not.toHaveBeenCalledWith(true)
  expect(remove).toHaveBeenCalledOnce()
})
