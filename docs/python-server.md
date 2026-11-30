# Python 통화 기록 서버

## 구성과 선택 이유

FastAPI는 앱의 접속 토큰·기록 API를 제공하고, 데이터 모델로 입력을 검증하고 OpenAPI 스키마를 생성한다.
음성 통화는 앱 ↔ LiveKit ↔ my-agent(LiveKit Cloud) ↔ Gemini Live 경로로 연결된다.
앱은 my-agent가 `lk.transcription`으로 발행한 양쪽 전사를 모아 서버에 보낸다.

## 실행 (프로젝트 루트 기준, PowerShell)

```powershell
cd backend
python -m venv .venv                         # 가상환경이 없을 때만
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# .env가 없을 때만 복사하고 키를 설정한다.
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe server.py
```

`.env`의 LiveKit URL·API Key·Secret은 my-agent가 배포된 프로젝트의 값을 쓴다. 서버는 기본 `LIVEKIT_AGENT_NAME`인 `assistant-capstone-2026`으로 my-agent를 호출한다. 백엔드의 시나리오 생성과 텍스트 평가는 LiteLLM을 사용하며 모델별 공급자 키를 읽는다.
Gemini는 `GEMINI_API_KEY`를 우선 읽고, 이 값이 없으면 기존 `.env`의 `GOOGLE_API_KEY`를 사용한다. `RF_EVALUATION_MODEL`을 지정하면 백엔드를 업데이트해도 이 설정이 기본 모델보다 우선한다.
프런트엔드는 별도 터미널에서 `npm run dev`로 실행한다. [앱 실행 안내](training-evaluation.md#구성과-실행)
기본 API는 `http://127.0.0.1:3001`, 저장 위치는 `backend/data/training/<trainingId>/record.json`이다.
**공유 저장 경로당 API 인스턴스 1개·worker 1개로만 운영한다.** 통화별 잠금은 API 프로세스 안에서만 공유한다. 직접 Uvicorn을 실행할 때도 `--workers 1`을 사용한다.
외부 배포에는 로그인 인증과 요청 제한을 별도로 연결한다. CORS는 사용자 인증을 대신하지 않는다.

## 프런트 연동 계약

프런트(`frontend/src/lib/api.ts`, `frontend/src/hooks/useTrainingFlow.ts`)는 수신 화면에서 훈련을 준비하고, 전화를 받으면 토큰을 받아 LiveKit 방에 접속한 뒤 종료 후 기록을 저장·조회한다. 받지 않으면 준비한 훈련을 취소한다.

| 요청 | 내용 |
| --- | --- |
| `GET /api/health` | 서버 응답 확인 |
| `POST /api/scenarios/next` | 동의했으면 `ageGroup`(나이대)·`knownPda`(이미 아는 항목의 코드)를 보내 이 이용자에 맞춘 시나리오 ID와 발신 번호를 받음. 생성은 서버가 뒤에서 함 |
| `POST /api/training` | `scenarioId`, `client`(appVersion/buildType/platform), 동의했으면 `profile`(이름·생년월일)과 `knownPda`(휴대폰에 쌓인 수집 정보 값)를 전달해 훈련 기록과 에이전트 job metadata를 미리 만들고 `recordToken`을 받음. 시나리오가 만드는 중이면 8초까지 기다리고, 못 만들었거나 자리표시자를 채울 값이 없으면 기본 시나리오로 준비 |
| `POST /api/training/{trainingId}/token` | LiveKit 방을 만들고 my-agent를 부른 뒤 참가자 토큰 발급 (훈련마다 한 번) |
| `POST /api/training/{trainingId}/cancel` | 받지 않은 전화의 준비 기록 삭제 |
| `POST /api/livekit/token` | 이전 앱용. 훈련 준비와 토큰 발급을 한 요청으로 처리 |
| 응답의 `serverUrl`, `participantToken` | LiveKit 방에 연결하고 마이크 발행·상대 음성 구독 |
| `POST /api/training/{trainingId}/finish` | `endReason`, 서버 시계로 보정한 `endedAtUnixMs`, `clockUncertaintyMs`, 원본 버튼 배열, 전사(`capture`) 전달 |
| `GET /api/training/{trainingId}` | 저장 상태와 최종 JSON 조회 |
| `POST /api/training/{trainingId}/retry` | 처리 오류 후 재시도 |
| `POST /api/training/{trainingId}/scenario` | 훈련 후 자세히 보기(개발자 모드). `/finish` 뒤에만, 시나리오 파일과 준비 때 보낸 `knownPda`로 다시 만든 job metadata 반환 |

훈련 ID가 있는 API는 준비 응답의 `recordToken`을 `Authorization: Bearer ...`로 전달한다. 이전 앱은 토큰 발급 응답의 `recording.recordToken`을 사용한다.
버튼 항목은 `eventId`, `pressedAtUnixMs`다. 토큰 응답 `serverTimeUnixMs`와 요청 왕복 중간점으로 시계 차이를 추정하고 절반 RTT를 불확실성으로 남긴다.
서버는 `/finish`로 받은 전사로 `capture.json`을 만들고, 종료 정보와 합쳐 `record.json`을 만든다.
전체 요청·응답 형식은 실행 중인 서버의 `/openapi.json`에서 확인한다. 별도 Swagger UI는 제공하지 않는다.

## 통화 종료

my-agent가 작별 인사 뒤 세션을 닫으면 `on_session_end`(`_send_dc_summary`)에서 LiveKit 방을 삭제하고, 앱은 `ROOM_DELETED`로 종료를 감지해 `/finish`에 `completed`를 보낸다. 통화 녹음 업로드보다 먼저 지워서 앱이 업로드를 기다리지 않는다. [my-agent/src/agent.py](../my-agent/src/agent.py)
앱에서 접속 후 7분 30초가 지나면 `completed`, 훈련자가 종료 버튼을 누르면 `trainee_hangup`, 통화 중 연결이 끊기면 `interrupted`로 기록한다.

## 저장 규칙과 한계

- 앱은 전사를 화자(`C1`, `trainee`)로 구분해 발화 시작 시각순으로 보낸다. 발신자 시각은 전사 수신 기준이고, 훈련자 시각은 앱의 말하기 감지 구간을 사용한다.
- 통합 기록(`schemaVersion=4`)은 화자·원문·발화 시각과 겹침을 보존한다. 종료·버튼 원본은 `finish.json`에 남긴다. 데이터와 키는 Git에서 제외한다.
- 평가 기준과 결과 형식은 [개발·운영 안내](training-evaluation.md#평가와-결과-연동-계약)를 참고한다.

## 개발 확인

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m pytest test -q
```

자동 검사는 합성 전사를 사용한다. 실제 통화와 앱 연결은 별도로 확인한다.
