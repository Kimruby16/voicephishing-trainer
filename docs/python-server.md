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

`.env`의 LiveKit URL·API Key·Secret은 같은 프로젝트 값을 쓴다. 자체 음성 에이전트의 Gemini Live에 `GEMINI_API_KEY`를 전달한다. 백엔드의 시나리오 생성과 텍스트 평가는 LiteLLM을 사용하며 모델별 공급자 키를 읽는다.
`LIVEKIT_AGENT_NAME`이 기본값(`assistant-capstone-2026`, LiveKit Cloud의 my-agent)이면 `agent.py`는 실행하지 않아도 되고, 전사는 앱이 `/finish`의 `capture`로 보낸다. `voicephishing-trainer`로 바꾸면 자체 에이전트로 통화하므로 그때만 `agent.py`를 실행하며, API와 에이전트는 **같은 저장 경로와 호스트 시계**를 사용해야 한다.
기본 API는 `http://127.0.0.1:3001`, 저장 위치는 `backend/data/training/<trainingId>/record.json`이다.
**공유 저장 경로당 API 인스턴스 1개·worker 1개로만 운영한다.** `server.py`는 기본 단일 worker이며 직접 Uvicorn을 실행할 때도 `--workers 1`을 사용한다. 같은 저장 경로를 쓰는 API 복제본을 추가하지 않는다.
LiveKit 에이전트는 위와 같이 별도 프로세스로 실행한다. 통화별 잠금은 API 인스턴스 내부에서만 공유하므로 다중 API 프로세스·서버 간 동시 요청 제어는 지원하지 않는다.
외부 배포에는 로그인 인증과 요청 제한을 별도로 연결한다. CORS는 사용자 인증을 대신하지 않는다.

## 프런트 연동 계약

프런트(`frontend/src/lib/api.ts`, `hooks/useTrainingFlow.ts`)는 수신 화면에서 훈련을 준비한다. 전화를 받으면 토큰을 발급받아 LiveKit에 연결하고 연결 상태 조회·`/finish`·결과 조회·`/retry`를 호출한다. 받지 않으면 준비한 훈련을 취소한다. 수동 재연결(`/connection/retry`) 화면은 아직 연결하지 않았다.

| 요청 | 내용 |
| --- | --- |
| `GET /api/health` | 서버 응답 확인; 외부 서비스 연결 검사는 아님 |
| `POST /api/training` | `scenarioId`, 기기 익명 UUID `userId`, `client`(appVersion/buildType/platform)를 전달해 훈련을 준비하고 `recordToken`을 받음 |
| `POST /api/training/{trainingId}/token` | LiveKit 방을 만들고 참가자 토큰 발급 |
| `POST /api/training/{trainingId}/cancel` | 받지 않은 전화의 준비 기록 삭제 |
| `POST /api/livekit/token` | 이전 앱용. 훈련 준비와 토큰 발급을 한 요청으로 처리 |
| 응답의 `serverUrl`, `participantToken` | LiveKit 방에 연결하고 마이크 발행·상대 음성 구독 |
| `POST /api/training/{trainingId}/finish` | `endReason`, 서버 시계로 보정한 `endedAtUnixMs`, `clockUncertaintyMs`, 원본 버튼 배열 전달 |
| `GET /api/training/{trainingId}` | 저장 상태와 최종 JSON 조회 |
| `POST /api/training/{trainingId}/retry` | 처리 오류 후 재시도 |
| `GET /api/training/{trainingId}/connection` | Gemini 연결 상태·시도 횟수·사용자 선택 필요 여부 조회 |
| `POST /api/training/{trainingId}/connection/retry` | 자동 재연결 실패 후 사용자가 선택한 재연결 요청 |

훈련 ID가 있는 API는 준비 응답의 `recordToken`을 `Authorization: Bearer ...`로 전달한다. 이전 앱은 토큰 발급 응답의 `recording.recordToken`을 사용한다.
버튼 항목은 `eventId`, `pressedAtUnixMs`다. 토큰 응답 `serverTimeUnixMs`와 요청 왕복 중간점으로 시계 차이를 추정하고 절반 RTT를 불확실성으로 남긴다.
종료 요청은 먼저 디스크에 저장되며, 앱이 방에서 나간 뒤 에이전트의 마지막 전사를 기다려 JSON을 완성한다.
전체 요청·응답 형식은 실행 중인 서버의 `/openapi.json`에서 확인한다. 별도 Swagger UI는 제공하지 않는다.

## AI 통화 종료

AI가 통화를 마치면 에이전트가 종료 상태를 저장하고 앱에 알린다. 앱은 `/finish`로 종료 시각과 위험 신호 버튼을 전송한 뒤 방을 나간다.

| AI가 끊는 경우 | 방법 (`backend/agent.py`) |
| --- | --- |
| Gemini가 끊기로 판단 | LiveKit `EndCallTool`(도구 이름 `end_call`). 생성된 시나리오의 `prompts.default_agent.end_call_tool`(`extra_description`, `end_instructions`)을 적용한다. 마무리 발화 뒤 세션이 닫히면 종료를 기록한다. 세션이 닫히지 않으면 도구 호출 20초 뒤 종료한다. `delete_room=False`, 첫인사 중에는 부를 수 없음(`ignore_on_enter=True`) |
| AI 말이 작별 인사로 끝남 | Gemini가 인사만 하고 `end_call`을 빠뜨릴 때가 많아서 둔 대비책. AI(`assistant`) 말이 다 재생된 뒤 마지막 문장을 본다 (`is_farewell`) |
| 7분이 지남 | AI에게 한두 문장으로 마무리하게 하고 끊는다. 마무리 말이 20초 안에 끝나지 않아도 끊는다 |

작별 인사 판단(`is_farewell`): 마지막 문장에 작별 표현(`FAREWELLS`: "통화 감사합니다", "연락드리겠습니다", "수고하십시오" 등)이 있거나, 마지막 문장이 "감사합니다/고맙습니다"로 끝나고 말 전체에 질문(`?`)이 없으면 끊는다. 사용자 말과 사용자에게 끊긴 AI 말은 보지 않는다. 2026-11-21 기록의 AI 말 76개로 확인했을 때 작별로 본 4개가 모두 각 통화의 마지막 말이었다.

에이전트는 `connection.json`에 `status: ended`, `endReason: completed`를 저장하고 LiveKit 데이터 메시지(topic `call-end`)를 보낸 뒤 연결을 닫는다. 앱은 데이터 메시지나 `/api/training/{id}/connection` 조회로 종료를 확인하고 `endReason: completed`를 한 번만 전송한다.

디버깅 로그: 에이전트 터미널의 `[통화 종료]`, 앱 로그(`adb logcat`)의 `[call-end]`·`[notice]`(종료 안내 음성).

## 재연결 및 프런트 화면 계약

최초 연결 실패 또는 통화 중 Gemini 연결 단절 시 **추가로 최대 3회** 연결한다.
대기 시간은 1·2·4초이며 각 연결 준비에는 10초 제한이 있다. 중첩 SDK 재시도는 비활성화한다.
10초 미만의 연결·단절이 반복되면 횟수를 누적하고, 10초 이상 연결을 유지하면 다음 단절에 새 예산을 부여한다.
3회 실패 후 자동 시도를 멈추며, 방과 훈련 ID를 유지한 채 사용자 선택을 기다린다.
이후 사용자가 `재연결`을 누를 때마다 **1회만** 연결한다. 실패하면 다시 선택을 기다리며 자동 시도를 추가하지 않는다.

프런트는 기록 API와 같은 Bearer 토큰으로 연결 상태를 약 1초마다 조회한다. 아래 UI는 **팀원 구현 대상**이다.

| `status` | 프런트 표시·동작 |
| --- | --- |
| `connecting` | 연결 준비 중 표시 |
| `connected` | 재연결 표시와 선택 창 제거 |
| `reconnecting` | 회전 아이콘과 자동 모드에서는 `재연결 중 (attempt/3)`, 수동 모드에서는 `다시 연결 중` 표시; 중복 입력 방지 |
| `retry_exhausted` | `연결을 복구하지 못했어요` 안내와 `재연결`·`훈련 종료` 선택 창 표시 |
| `unavailable` | 에이전트 상태 확인 불가 안내; 재연결 버튼 비활성화 |
| `ended` | 폴링 중지 및 통화 화면 종료 |

- `재연결`: `canRetry=true`일 때만 `/connection/retry`에 `{requestId, outageId}`를 전송한다. `outageId`는 최신 조회 결과, `requestId`는 사용자 선택마다 생성한 UUID다. 전송 재시도에는 같은 값을 사용한다. 202는 접수이며 연결 성공은 아니다. 같은 SDK 세션으로 1회만 시도하며 실패하면 `retry_exhausted`, `gemini_manual_retry_failed`를 반환한다. 409면 상태를 다시 조회한다.
- 요청과 잠금은 `trainingId`별로 분리한다. 현재 `outageId`의 미처리 요청은 경과 시간과 무관하게 유지하고, 새 장애 요청은 이전 `outageId`의 요청 파일에 막히지 않도록 한다. 처리 중인 잠금을 강제로 해제하거나 시간 기준으로 요청을 삭제하지 않는다. 기존 통화 기록과 JSON 스키마는 변경하지 않는다.
- `훈련 종료`: 기존 `/finish`에 `endReason: interrupted`와 종료 시각·버튼 배열을 전송한다. 접수 후 방에서 나가고 기록 저장 상태를 조회한다. 에이전트도 종료 파일을 감지해 재시도와 통화를 끝내고 받은 전사를 저장한다. 연결 오류 기록은 `partial`로 남긴다. 종료 요청 재전송에는 원래 본문을 유지한다. 오프라인에서는 앱이 종료·버튼 정보를 기기에 보관하고 나중에 전송하며, 접수·저장 확인 전에는 `저장 대기`로 표시한다. 기기 보관 기능은 프런트 구현 대상이다.
- `retryMode`는 `automatic` 또는 `manual`, `maxAttempts`는 각각 3 또는 1이며 `attempt`는 해당 시도의 번호다. 수동 재연결이 10초 이상 유지된 뒤 새로 끊기면 자동 모드로 돌아간다. `nextRetryAtUnixMs`는 예정 시각, `code`는 공개 가능한 오류 코드, `lastCommandId`는 에이전트가 소비한 요청 ID다. 5초 간격 상태 갱신이 20초 이상 없으면 `unavailable`로 반환한다. 최초 에이전트 대기는 최대 30초다.

### 장애 구간별 화면 분기 (프런트 구현 계약)

| 확인한 상태 | 화면·재시도 대상 |
| --- | --- |
| 기기 오프라인 감지 | 네트워크 아이콘·`인터넷 연결을 확인해 주세요`; 기기 연결 복구 대기 |
| API 접속 실패 | `서버 연결을 확인하고 있어요`; 원인 미확인으로 처리하고 API 재확인 |
| LiveKit 통화 재연결 중 | 회전 아이콘·`통화 연결을 복구하고 있어요`; 앱의 LiveKit 연결만 복구 |
| `failureSource=gemini_connection`, `retryTarget=gemini` | 위 자동/수동 모드 안내·선택 창; Gemini 재연결 API 사용 |
| `failureSource=agent`, `retryTarget=null` | `훈련 서버의 응답이 없어요`; Gemini 재연결 버튼 비활성화 |

기기·통화 문제가 있거나 API 응답을 받지 못하면 이전 Gemini 오류로 선택 창을 띄우지 않는다. 복구 후 최신 상태를 다시 조회한다. 기기/통화 재시도와 Gemini 재시도 횟수는 별도로 관리한다.
`failureSource`는 서버에서 확인한 장애 구간이며 기기 네트워크 장애나 Gemini 자체 장애를 확정하지 않는다. 정상·준비·종료 상태에서는 두 필드가 `null`이다. API 요청 실패만으로 사용자 네트워크 문제라고 단정하지 않는다.

Gemini가 제공한 재개 핸들과 대화 문맥은 같은 SDK 세션에서 유지한다. 복구 중 음성을 쌓거나 재전송하지 않으므로 누락된 말의 복원은 보장하지 않는다. 연결 오류가 발생한 기록은 `partial`로 남긴다.
기존 `/retry`는 **JSON 생성 재시도**이며 `/connection/retry`와 다르다. 에이전트 강제 종료·휴대폰 오프라인 복구는 이번 범위에 포함하지 않는다.
재연결 어댑터는 고정된 LiveKit 1.8.12의 내부 연결 훅을 사용하므로 SDK 변경 시 WebSocket 회귀 검증이 필요하다.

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

전체 회귀 검증 54개(API·전사 수집·JSON 저장·로컬 HTTP·VAD·파일 잠금·재연결)가 통과했다.
재연결 관련 19개에는 실제 SDK·로컬 WebSocket의 자동 3회·수동 1회·시간 초과·종료 검증과 이전 장애 요청·정상 대기 요청 보호·통화별 잠금 격리·동시 요청 회귀 검증이 포함된다.
Gemini 메시지는 SDK 형식의 테스트 데이터이며, 실제 외부 통화·앱 연결은 별도 검증이 필요하다.

참고: [FastAPI 입력 검증](https://fastapi.tiangolo.com/tutorial/body/), [Gemini 양쪽 전사](https://ai.google.dev/gemini-api/docs/live-api/capabilities).
