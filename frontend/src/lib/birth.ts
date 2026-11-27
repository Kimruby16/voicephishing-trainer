// 숫자만 남겨 1965.03.12 모양으로 맞춘다.
export function formatBirth(value: string) {
  const digits = value.replace(/\D/g, '').slice(0, 8)
  return [digits.slice(0, 4), digits.slice(4, 6), digits.slice(6, 8)].filter(Boolean).join('.')
}

// 1965.03.12 → 만 나이의 나이대 "60대". 10대~90대가 아니면 null.
export function ageGroup(birth: string, today = new Date()) {
  const [year, month, day] = birth.split('.').map(Number)
  const beforeBirthday = (today.getMonth() + 1) * 100 + today.getDate() < month * 100 + day
  const decade = Math.floor((today.getFullYear() - year - (beforeBirthday ? 1 : 0)) / 10) * 10
  return decade >= 10 && decade <= 90 ? `${decade}대` : null
}
