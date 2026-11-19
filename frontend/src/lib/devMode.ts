import { isNative } from './native.ts'

// 개발자 화면을 보여줄지. 지금은 브라우저(npm run dev)에서만 켜고,
// 앱 2개 분리(plan.md C단계)에서 개발자 앱 판별을 더한다.
export const isDevMode = () => !isNative
