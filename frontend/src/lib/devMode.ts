import { getBuildInfo, isNative } from './native.ts'

// 개발자 화면을 보여줄지. 브라우저(npm run dev)에서는 항상 켜고,
// 앱에서는 개발자 앱(Android dev flavor)일 때만 켠다. 사용자 앱에는 켜는 방법이 없다.
let devMode = !isNative

// 앱 시작 때 한 번 네이티브에 물어본다 (main.tsx). 실패하면 꺼진 채로 둔다.
export async function initDevMode() {
  if (!isNative) return
  try {
    devMode = (await getBuildInfo()).dev
  } catch {
    devMode = false
  }
}

export const isDevMode = () => devMode
