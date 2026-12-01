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
- 통화·시나리오: Gemini Live API 연동 및 LiteLLM 시나리오 생성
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
`POST /api/scenarios/next`
```json
// 요청: 동의한 이용자만 나이대와 이미 아는 항목의 코드를 보낸다 (값은 보내지 않음). 동의하지 않았으면 {}
{ "ageGroup": "60대", "knownPda": ["PDA-001", "PDA-003", "PDA-006"] }
// 응답
{ "scenarioId": "prosecutor-7363c0fe", "callerNumber": "02-2968-4122" }
```
- 이미 설치된 예전 앱이 쓰는 `GET /api/scenarios/next`도 남겨 두었습니다 (이용자 정보 없이 만듦).
- 앱이 새 예약 시각을 고를 때와 홈 화면이 열릴 때 부릅니다. 번호는 수신 화면의 이름 자리에(모르는 번호처럼 이름 없이), `scenarioId`는 수신 화면의 기록 준비 요청(`POST /api/training`)에 씁니다.
- 서버는 실사례(`backend/scenarios/cases.json`) 하나를 고르고(이용자 나이대와 같은 사례가 있으면 그중에서) ID·발신 번호를 바로 정해 돌려준 뒤, instruction은 백그라운드에서 만들어 `backend/data/scenarios/<scenarioId>.json`을 채웁니다. 생성기 입력은 사례의 사칭 대상·명분·패턴·요약과, 이미 아는 항목(`{PDA-001}` 같은 자리표시자와 나이대), 캐낼 항목(허용 목록 중 아직 모르는 1~2개: 생년월일·나이·사는 지역·성별·전화번호·체류 신분·국적)입니다. 수집 항목(`structured_output.fields`)은 캐낼 항목만 남깁니다.
- 시나리오 파일의 `generation`에 생성기 입력(`input`), 만든 모델(`model`), 걸린 시간(`seconds`), 실패 이유(`error`)가 남습니다. `error`도 `prompts`도 없으면 아직 만드는 중(또는 서버가 꺼져 끊긴 것)입니다. 기본 시나리오로 바꿔 연결하면 `session.json`에 `requestedScenarioId`와 `fallbackReason`(`generation_failed`·`generation_timeout`·`missing_trainee_info`)이 남습니다. 로그에는 ID와 요약만 찍고 시나리오·job metadata 전체는 찍지 않습니다.
- 기록 준비 때 아직 만드는 중이면 8초까지 기다립니다. 생성이 실패했거나 늦거나, 자리표시자를 채울 이름·생년월일·수집 정보(`profile`, `knownPda`)가 오지 않으면 기본 시나리오로 연결합니다. 실제 값은 방 metadata의 지시문에만 채워 넣고 시나리오 파일에는 남기지 않습니다. 값이 채워진 지시문(`session.json`의 `jobMetadata`)은 방을 만들면 지웁니다.
- 사례는 피싱 사례 위키(structured)의 `wiki/cases.jsonl`·`exposures.jsonl`에서 전화(voice·mixed)로 기관·금융을 사칭한 사례만 뽑은 것입니다 (가족·메신저·대출 사기 제외, 번호·주소는 가림). 다시 뽑기: `cd backend && python build_cases.py <wiki 폴더>`
- 지침과 응답 형식은 `backend/scenarios/generator_instructions.md`·`generator_schema.json`에 있습니다. `backend/.env`의 `SCENARIO_MODELS`에 모델을 쉼표로 나열하면 30초씩 차례로 시도합니다. 비우면 `backend/scenario_store.py`의 기본 순서를 씁니다. 접두사 없는 모델은 Gemini로 처리하며 `GEMINI_API_KEY`를 씁니다. `openai/gpt-5`처럼 공급자 접두사를 붙이면 해당 키(`OPENAI_API_KEY` 등)를 설정합니다. 동시에 10개까지 만들고, 넘으면 기본 시나리오를 줍니다. 서버를 종료할 때 진행 중인 요청을 취소합니다.
- 번호는 기관 사칭이면 `02-XXXX-XXXX`, 은행·카드사면 `1588-XXXX` 같은 대표번호 모양입니다.
- `SCENARIO_GENERATION_ENABLED=true`이고 목록에 키가 설정된 모델이 하나 이상 있으면 생성합니다. 생성이 꺼져 있으면 기본 시나리오(`backend/scenarios/default.json`, `scenario-prosecutor-01`)를 줍니다. 앱이 서버에 닿지 못하면 같은 기본값(`frontend/src/mocks/scenario.ts`)을 씁니다.

### 훈련 결과 평가 모델
- 통화가 끝나면 서버가 전사를 평가 모델에 보내 RF 탐지·대응행동 점수를 매깁니다 (`backend/evaluation.py`, 예전 기록의 대응행동 평가는 `backend/response_behavior.py`).
- `backend/.env`의 `RF_EVALUATION_MODEL`에 모델을 쉼표로 나열하면 차례로 한 번씩 시도합니다. 모델이 503(같은 모델로 한 번 더 물은 뒤)·시간 초과·덜 끝난 응답을 내거나, 결과의 형식·근거가 전사와 맞지 않아 검증에 실패하면 다음 모델로 넘어갑니다. 검증 기준은 모델과 상관없이 같습니다.
- 비우면 `backend/settings.py`의 기본 순서(`DEFAULT_EVALUATION_MODELS`, `gemini-3.5-flash-lite`부터)를 씁니다. 모델 하나만 적으면 예전처럼 그 모델만 씁니다. 키가 없는 공급자의 모델은 건너뜁니다.
- `RF_EVALUATION_TIMEOUT_SECONDS`는 모델 하나당 제한 시간입니다. 최악이면 모델 수 × 제한 시간을 기다리니, 너무 길면 목록을 줄입니다.
- `BEHAVIOR_EVALUATION_MODEL`(`BEHAVIOR_EVALUATION_TIMEOUT_SECONDS`)도 같은 방식이고, 비우면 `RF_EVALUATION_MODEL` 목록을 씁니다.
- 평가 결과(`record.json`의 `evaluation.model`, `responseBehavior.model`)에는 실제로 답한 모델이 남습니다. 모든 모델이 실패하면 마지막 모델의 오류 코드가 남고, 그때 `model`은 설정한 목록입니다.
- 모델 하나의 품질을 재려면(`check_rf_quality.py`, `benchmark_rf.py`) `RF_EVALUATION_MODEL`에 그 모델 하나만 적습니다.

### 연동 시 교체할 임시 코드
- `frontend/src/mocks/scenario.ts`: 기본 시나리오 ID·번호와 예방수칙 카드 (다음 전화 시나리오를 받지 못했을 때의 기본값으로 씀)
