# Voicephishing Trainer

실제 음성 통화 연결과 키 설정·실행 방법은 [LiveKit 연결 가이드](docs/livekit.md)를 참고하세요.
통화 전사·볼륨 버튼 기록과 JSON 저장은 [통화 JSON 가이드](docs/training-json.md)를 참고하세요. 현재 실제 통화는 점수를 계산하지 않습니다.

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
- 서버: 전화 시각과 시나리오를 정해 앱에 푸시를 보냅니다.
- 앱: 푸시를 받아 수신 화면을 띄웁니다. 훈련·튜토리얼 중에는 전화를 띄우지 않습니다.

### 전화 예약 규칙
- 09:00~21:50 사이 무작위 시각
- 전화가 온 날로부터 1~3일 뒤 중 하루
- 사용자가 "아무때나 전화오기"를 켜고 튜토리얼을 마친 경우에만

### 전화 푸시 데이터 (제안)
```json
{ "scenarioId": "scenario-prosecutor-01", "callerName": "홍길동", "callerNumber": "010-1234-5678" }
```

### 시나리오 조회 (제안)
`GET /scenarios/{id}`

응답 형식은 `frontend/src/types/training.ts`의 `Scenario`를 따릅니다.

### 연동 시 교체할 임시 코드
- `frontend/src/lib/callSchedule.ts`: 앱이 직접 정하는 전화 예약
- `frontend/src/hooks/useRandomCall.ts`: 테스트용 고정 시간 전화
- `frontend/src/mocks/scenario.ts`: 고정 시나리오
