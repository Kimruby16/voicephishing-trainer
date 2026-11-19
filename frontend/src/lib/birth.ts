// 숫자만 남겨 1965.03.12 모양으로 맞춘다.
export function formatBirth(value: string) {
  const digits = value.replace(/\D/g, '').slice(0, 8)
  return [digits.slice(0, 4), digits.slice(4, 6), digits.slice(6, 8)].filter(Boolean).join('.')
}
