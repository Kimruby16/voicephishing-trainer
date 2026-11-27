import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'
import {
  clearProfile,
  loadCollectedPda,
  saveCollectedPda,
  saveProfile,
  saveProfileConsent,
} from '../src/lib/settingsStorage.ts'

// 브라우저 localStorage 대신 쓰는 메모리 저장소
const store = new Map<string, string>()
Object.defineProperty(globalThis, 'localStorage', {
  configurable: true,
  value: {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  },
})

const COLLECTED_KEY = 'vpt.v1.collectedPda'

beforeEach(() => store.clear())

test('v1 동의만 있으면 아무것도 저장하지 않는다', () => {
  store.set('vpt.v1.profileConsentAt', new Date().toISOString())
  saveCollectedPda({ 'PDA-006': '수원시' })
  assert.equal(store.has(COLLECTED_KEY), false)
  assert.deepEqual(loadCollectedPda(), {})
})

test('동의하지 않았으면 저장하지 않고 빈 객체를 돌려준다', () => {
  saveCollectedPda({ 'PDA-006': '수원시' })
  assert.equal(store.has(COLLECTED_KEY), false)
  assert.deepEqual(loadCollectedPda(), {})
})

test('동의해도 허용 항목이 아닌 PDA-013은 저장하지 않는다', () => {
  saveProfileConsent()
  saveCollectedPda({ 'PDA-013': '900101-1234567', 'PDA-007': '123-456', 'PDA-006': '수원시' })
  assert.deepEqual(loadCollectedPda(), { 'PDA-006': '수원시' })
})

test('프로필에 생년월일이 있으면 수집된 PDA-003은 저장하지 않는다', () => {
  saveProfileConsent()
  saveProfile({ name: '', birth: '1965.03.02' })
  saveCollectedPda({ 'PDA-003': '1970-01-01', 'PDA-001': '홍길동' })
  assert.deepEqual(loadCollectedPda(), { 'PDA-001': '홍길동' })
})

test('같은 코드가 다시 들어오면 최신 값으로 덮는다', () => {
  saveProfileConsent()
  saveCollectedPda({ 'PDA-006': '수원시', 'PDA-009': '여성' })
  saveCollectedPda({ 'PDA-006': '성남시' })
  assert.deepEqual(loadCollectedPda(), { 'PDA-006': '성남시', 'PDA-009': '여성' })
})

test('저장된 값이 깨졌거나 허용 항목이 아니면 읽을 때 빼고 돌려준다', () => {
  saveProfileConsent()
  store.set(COLLECTED_KEY, '[1,2]')
  assert.deepEqual(loadCollectedPda(), {})
  store.set(COLLECTED_KEY, '5')
  assert.deepEqual(loadCollectedPda(), {})
  store.set(COLLECTED_KEY, JSON.stringify({ 'PDA-013': '900101-1234567', 'PDA-009': 1, 'PDA-006': '수원시' }))
  assert.deepEqual(loadCollectedPda(), { 'PDA-006': '수원시' })
})

test('공백뿐인 값은 기존 값을 덮지 않고 돌려주지도 않는다', () => {
  saveProfileConsent()
  saveCollectedPda({ 'PDA-006': '수원시' })
  saveCollectedPda({ 'PDA-006': '  ', 'PDA-009': '여성' })
  assert.deepEqual(loadCollectedPda(), { 'PDA-006': '수원시', 'PDA-009': '여성' })
  store.set(COLLECTED_KEY, JSON.stringify({ 'PDA-006': ' ' }))
  assert.deepEqual(loadCollectedPda(), {})
})

test('수집된 이름은 직접 이름을 입력하면 더 이상 돌려주지 않는다', () => {
  saveProfileConsent()
  saveCollectedPda({ 'PDA-001': '홍길동', 'PDA-006': '수원시' })
  assert.deepEqual(loadCollectedPda(), { 'PDA-001': '홍길동', 'PDA-006': '수원시' })
  saveProfile({ name: '김철수', birth: '' })
  assert.deepEqual(loadCollectedPda(), { 'PDA-006': '수원시' })
})

test('내 정보를 지우면 수집 정보와 v1 동의 날짜도 사라진다', () => {
  store.set('vpt.v1.profileConsentAt', new Date().toISOString())
  saveProfileConsent()
  saveCollectedPda({ 'PDA-006': '수원시' })
  clearProfile()
  assert.equal(store.has(COLLECTED_KEY), false)
  assert.equal(store.has('vpt.v1.profileConsentAt'), false)
  assert.deepEqual(loadCollectedPda(), {})
})
