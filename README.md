# Voicephishing Trainer

AI와의 실시간 모의 통화를 통해 보이스피싱 위험 신호를
발견하고 대응하는 연습을 하는 훈련 앱입니다.

## 주요 기능
- 보이스피싱 시나리오 기반 AI 음성 통화
- 통화 중 의심 발언에 대한 Red Flag 선택
- 통화 종료 후 점수 및 대응 피드백 제공
- 생성 시나리오의 위험 신호 포함 여부와 품질 검수

## 개발 구성
- 앱: 통화 화면 및 사용자 입력
- 통화·시나리오: Gemini Live API 연동 및 시나리오 생성
- 평가: Red Flag 탐지, 시나리오 검수 및 채점

## 협업
- 기능별 브랜치에서 작업 후 PR로 병합합니다.
- API 키와 개인정보가 포함된 원본 데이터는 커밋하지 않습니다.

## 백엔드 연동 안내

### 역할 분담
- 앱: 전화 시각을 정해 기기 알람으로 예약하고, 시각이 되면 수신 화면을 띄웁니다. 훈련·튜토리얼 중에는 전화를 띄우지 않습니다.
- 서버: 앱이 예약할 때 다음 전화의 시나리오를 알려 줍니다 (FCM 푸시는 쓰지 않습니다).

### 전화 예약 규칙
- 09:00~21:50 사이 무작위 시각
- 전화가 온 날로부터 1~3일 뒤 중 하루
- 사용자가 "아무때나 전화오기"를 켜고 튜토리얼을 마친 경우에만

### 다음 전화 시나리오
`GET /api/scenarios/next`
```json
{ "scenarioId": "nts-01-7363c0fe", "callerNumber": "02-2968-4122" }
```
- 앱이 새 예약 시각을 고를 때 부릅니다. 번호는 수신 화면의 이름 자리에(모르는 번호처럼 이름 없이), `scenarioId`는 받기 버튼의 토큰 요청에 씁니다.
- 서버는 `backend/scenarios/prompts.json`의 기관 사칭 수법 11개 중 하나를 랜덤으로 골라, 시나리오 생성 서버(Vercel, `.env`의 `SCENARIO_API_URL`)에서 instruction을 받아 `backend/data/scenarios/<scenarioId>.json`에 저장합니다. 통화할 때 agent가 이 instruction으로 역할과 첫마디를 정합니다.
- 번호는 기관 사칭이면 `02-XXXX-XXXX`, 은행·카드사면 `1588-XXXX` 같은 대표번호 모양입니다.
- 생성이 실패하거나(20초 초과·오류) `SCENARIO_API_URL`이 비어 있으면 기본 시나리오(`backend/scenarios/default.json`, `scenario-prosecutor-01`)를 줍니다. 앱이 서버에 닿지 못하면 같은 기본값(`frontend/src/mocks/scenario.ts`)으로 예약합니다.

### 연동 시 교체할 임시 코드
- `frontend/src/mocks/scenario.ts`: 기본 시나리오 ID·번호와 예방수칙 카드 (다음 전화 시나리오를 받지 못했을 때의 기본값으로 씀)
