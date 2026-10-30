import { useOutletContext } from 'react-router'

// 하단 탭 레이아웃이 들고 있는 "아무때나 전화오기" 상태를 탭 화면에서 쓰기 위한 값
export type RandomCallSetting = {
  randomCall: boolean
  setRandomCall: (enabled: boolean) => void
}

export const useRandomCallSetting = () => useOutletContext<RandomCallSetting>()
