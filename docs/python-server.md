# Python 통화 기록 서버

## 구성과 선택 이유

FastAPI는 앱의 접속 토큰·기록 API를 제공한다.
음성 통화 경로는 앱 ↔ LiveKit ↔ Python 에이전트 ↔ Gemini Live다.
AI 발언과 사람 발언은 각각 Gemini 출력·입력 전사에서 가져온다. Whisper는 사용하지 않는다.

| 서버 선택 | 이 프로젝트에서의 차이 |
| --- | --- |
| Python + FastAPI | 에이전트·기록 처리와 언어/환경을 공유하고, 데이터 모델로 입력 검증·OpenAPI를 생성할 수 있어 선택 |
| Node.js | 기존 JS 토큰 서버를 재사용하기 좋지만, Python 에이전트와 별도 실행 환경을 관리해야 함 |
| Kotlin | Kotlin 서버 경험이 있는 팀에 적합하지만, 현재 Python 에이전트와의 연결은 별도로 필요 |

이는 현재 구성의 관리 비용을 기준으로 한 선택이며 언어별 성능 우열을 뜻하지 않는다.
API와 에이전트는 Python으로 각각 실행한다. React/Vite 개발·빌드에는 Node.js가 여전히 필요하다.
이 문서는 정적 안내 파일이며 서버 실행 시 읽거나 모델에 전달하지 않는다.

## 실행 (프로젝트 루트 기준, PowerShell)

```powershell
cd backend
python -m venv .venv                         # 가상환경이 없을 때만
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env                  # .env가 없을 때만; 기존 파일을 덮어쓰지 않음
.\.venv\Scripts\python.exe server.py
```

다른 터미널의 같은 `backend` 폴더에서:

```powershell
.\.venv\Scripts\python.exe agent.py dev
```

`.env`의 LiveKit URL·API Key·Secret은 같은 프로젝트 값이며, `GOOGLE_API_KEY`도 필요하다.
API와 에이전트의 `LIVEKIT_AGENT_NAME`을 맞춘다. 둘은 **같은 저장 경로와 호스트 시계**를 사용해야 한다.
기본 API는 `http://127.0.0.1:3001`, 저장 위치는 `backend/data/training/<trainingId>/record.json`이다.
외부 배포에는 로그인 인증과 요청 제한을 별도로 연결한다. CORS는 사용자 인증을 대신하지 않는다.

## 프런트 연동 계약

기존 프런트·Kotlin·Gradle·README는 수정하지 않았다. 현재 화면에 실제 통화를 연결하려면 아래 API를 호출하는 연동이 별도로 필요하다.

| 요청 | 내용 |
| --- | --- |
| `GET /api/health` | 서버 응답 확인; 외부 서비스 연결 검사는 아님 |
| `POST /api/livekit/token` | `scenarioId`, 기기 익명 UUID `userId`, `client`(appVersion/buildType/platform) 전달 |
| 응답의 `serverUrl`, `participantToken` | LiveKit 방에 연결하고 마이크 발행·상대 음성 구독 |
| `POST /api/training/{trainingId}/finish` | `endReason`, 서버 시계로 보정한 `endedAtUnixMs`, `clockUncertaintyMs`, 원본 버튼 배열 전달 |
| `GET /api/training/{trainingId}` | 저장 상태와 최종 JSON 조회 |
| `POST /api/training/{trainingId}/retry` | 처리 오류 후 재시도 |

기록 API는 토큰 응답의 `recording.recordToken`을 `Authorization: Bearer ...`로 전달한다.
버튼 항목은 `eventId`, `pressedAtUnixMs`다. 토큰 응답 `serverTimeUnixMs`와 요청 왕복 중간점으로 시계 차이를 추정하고 절반 RTT를 불확실성으로 남긴다.
종료 요청은 먼저 디스크에 저장되며, 앱이 방에서 나간 뒤 에이전트의 마지막 전사를 기다려 JSON을 완성한다.
전체 요청·응답 형식은 실행 중인 서버의 `/openapi.json`에서 확인한다. 별도 Swagger UI는 제공하지 않는다.

## 저장 규칙과 한계

- Gemini 전사를 화자(`C1`, `trainee`)로 구분하고 측정한 시작 시각순으로 통합한다. 원문과 겹친 구간을 보존한다.
- 사람의 발화 시각은 로컬 Silero VAD가 측정한다. VAD는 시각 감지용이며 음성 전사는 Gemini만 수행한다.
- 전사와 음성 구간 연결이 모호하면 `partial`로 표시한다. 없는 시각을 만들지 않고 `null`로 남기기 위해 새 기록은 **schemaVersion 4**다. 시간 미확인 발언은 배열 뒤에 보존한다.
- 발신자 시간은 에이전트 출력 기준이다. 기기 스피커 재생 지연·한국어 전사 품질·종료 직전 누락은 실제 통화 검증이 필요하다.
- 원본 전사 이벤트는 `transcript-events.json`, 에이전트 결과는 `capture.json`, 종료·버튼 원본은 `finish.json`에 남긴다. 새 통화는 WAV 파일을 생성하지 않는다.
- 현재 역할은 C1 한 명이다. 말의 내용으로 발신자 전환을 추정하지 않는다. confidence를 만들지 않으며 `redFlagEvents`는 항상 `[]`다. RF 평가와 채점은 미구현이다.
- 기존 v3 통화 파일·환경 설정은 수정하지 않는다. 데이터와 키는 Git에서 제외한다.

## 개발 확인

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m pytest test -q
```

자동 검증 34개(API·전사 수집·저장·실제 로컬 HTTP·VAD 무음 처리·파일 잠금 처리)가 통과했다.
Gemini 메시지는 SDK 형식의 테스트 데이터이며, 실제 외부 통화·앱 연결은 별도 검증이 필요하다.

참고: [FastAPI 입력 검증](https://fastapi.tiangolo.com/tutorial/body/), [Gemini 양쪽 전사](https://ai.google.dev/gemini-api/docs/live-api/capabilities).
