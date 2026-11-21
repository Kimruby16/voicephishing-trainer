import type { Scenario } from '../types/training.ts'

// 서버의 기본 시나리오(backend/scenarios/default.json)의 ID·발신 번호. 서버에서 시나리오를 못 받았을 때 쓴다.
export const DEFAULT_SCENARIO_ID = 'scenario-prosecutor-01'
export const DEFAULT_CALLER_NUMBER = '02-2154-8731'

// 발신자 표시와 예방수칙 탭 카드 내용.
// 모르는 번호로 오는 전화처럼 이름 자리(callerName)에 번호를 띄우고, 아래 번호 줄(callerNumber)은 비운다.
// redFlags의 RF01~RF04는 예방수칙용이며 서버 RF01~RF33과 번호 뜻이 다르다. 결과 화면 문구는 lib/rfRules.ts
export const mockScenario: Scenario = {
  id: DEFAULT_SCENARIO_ID,
  callerName: DEFAULT_CALLER_NUMBER,
  callerNumber: '',
  redFlags: [
    {
      id: 'RF01',
      title: '기관이 먼저 전화해\n돈이 위험하다고 해요',
      quote: '"고객님 명의 계좌가\n범죄에 연루되어 확인 전화드렸습니다."',
      why: '수사기관이나 금융기관은\n전화로 계좌 문제를 알리지 않아요.',
      howTo: '전화를 끊고 해당 기관의\n대표번호로 직접 확인하세요.',
      remember: '기관 전화를 받으면\n일단 끊고 대표번호로 확인해요.',
    },
    {
      id: 'RF02',
      title: '다른 기관으로\n전화를 넘겨요',
      quote: '"담당 검사님께\n바로 연결해 드리겠습니다."',
      why: '진짜 기관은 전화를 다른 기관으로\n넘겨 수사하지 않아요.',
      howTo: '넘겨준 번호 말고,\n직접 찾은 대표번호로\n다시 거세요.',
      remember: '넘겨받은 번호는\n믿지 않아요.',
    },
    {
      id: 'RF03',
      title: '아무에게도\n말하지 말라고 해요',
      quote: '"수사 중인 사건이라\n가족에게도 알리시면 안 됩니다."',
      why: '비밀로 하라는 건\n주변의 도움을 막으려는 거예요.',
      howTo: '가족이나 112에\n바로 알리세요.',
      remember: '비밀로 하라는 말이 나오면\n보이스피싱이에요.',
    },
    {
      id: 'RF04',
      title: '돈을 안전한 곳으로\n옮기라고 해요',
      quote: '"자산을 보호하려면\n안전계좌로 옮겨 두셔야 합니다."',
      why: '어떤 기관도\n돈을 옮기라고 하지 않아요.',
      howTo: '돈을 옮기라는 말이 나오면\n바로 전화를 끊으세요.',
      remember: '안전계좌라는 건\n세상에 없어요.',
    },
  ],
}
