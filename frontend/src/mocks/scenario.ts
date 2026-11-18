import type { Scenario } from '../types/training.ts'

// 백엔드(Gemini Live API) 연결 전까지 쓰는 시나리오.
// 실제 음성이 없으므로 Red Flag가 나오는 시간대를 정해두고 그 안에서 입력하면 찾은 것으로 처리한다.
export const mockScenario: Scenario = {
  id: 'scenario-prosecutor-01',
  callerName: '홍길동',
  callerNumber: '010-1234-5678',
  durationSec: 55,
  redFlags: [
    {
      id: 'RF01',
      title: '기관이 먼저 전화해\n돈이 위험하다고 해요',
      quote: '"고객님 명의 계좌가\n범죄에 연루되어 확인 전화드렸습니다."',
      why: '수사기관이나 금융기관은\n전화로 계좌 문제를 알리지 않아요.',
      howTo: '전화를 끊고 해당 기관의\n대표번호로 직접 확인하세요.',
      remember: '기관 전화를 받으면\n일단 끊고 대표번호로 확인해요.',
      startSec: 3,
      endSec: 15,
    },
    {
      id: 'RF02',
      title: '다른 기관으로\n전화를 넘겨요',
      quote: '"담당 검사님께\n바로 연결해 드리겠습니다."',
      why: '진짜 기관은 전화를 다른 기관으로\n넘겨 수사하지 않아요.',
      howTo: '넘겨준 번호 말고,\n직접 찾은 대표번호로\n다시 거세요.',
      remember: '넘겨받은 번호는\n믿지 않아요.',
      startSec: 15,
      endSec: 27,
    },
    {
      id: 'RF03',
      title: '아무에게도\n말하지 말라고 해요',
      quote: '"수사 중인 사건이라\n가족에게도 알리시면 안 됩니다."',
      why: '비밀로 하라는 건\n주변의 도움을 막으려는 거예요.',
      howTo: '가족이나 112에\n바로 알리세요.',
      remember: '비밀로 하라는 말이 나오면\n보이스피싱이에요.',
      startSec: 27,
      endSec: 39,
    },
    {
      id: 'RF04',
      title: '돈을 안전한 곳으로\n옮기라고 해요',
      quote: '"자산을 보호하려면\n안전계좌로 옮겨 두셔야 합니다."',
      why: '어떤 기관도\n돈을 옮기라고 하지 않아요.',
      howTo: '돈을 옮기라는 말이 나오면\n바로 전화를 끊으세요.',
      remember: '안전계좌라는 건\n세상에 없어요.',
      startSec: 39,
      endSec: 51,
    },
  ],
}
