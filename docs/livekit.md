# 전화 훈련에 LiveKit 연결하기

통화 전사·버튼 입력·JSON 파일 저장 준비는 [통화 JSON 안내](training-json.md)를 함께 확인합니다. Whisper 설치와 모델 다운로드가 추가로 필요합니다.

## 연결 구조

```mermaid
flowchart LR
    A[전화 수신 버튼] --> B[useTrainingFlow.accept]
    B --> C[useLiveKitCall]
    C -->|POST /api/livekit/token| D[Node 토큰 서버]
    D -->|5분 접속 토큰 + 에이전트 배정 설정| C
    C <-->|마이크 / 상대 음성| E[LiveKit 방]
    E <-->|같은 이름으로 배정| F[Python agent.py]
    F <-->|음성 대화| G[Gemini Live API]
```

LiveKit은 음성 전달과 방 연결을 맡습니다. 상대방의 대답은 별도 프로세스인 `backend/agent.py`가 Gemini Live API로 생성합니다. 프런트엔드, 토큰 서버, 에이전트 세 개를 실행해야 대화가 됩니다. 일반 전화망/SIP 전화 연결은 포함하지 않으며, 앱 안에서 마이크로 통화합니다.

## 1. 키를 붙이는 곳

`backend/.env.example`을 `backend/.env`로 복사한 뒤 아래 값을 채웁니다. 이미 `.env`가 있으면 덮어쓰지 말고 항목을 추가합니다.

| 항목 | 넣을 값 | 사용하는 코드 |
| --- | --- | --- |
| `LIVEKIT_URL` | LiveKit Cloud 프로젝트의 `wss://…livekit.cloud` 주소 | 토큰 서버와 Python 에이전트 |
| `LIVEKIT_API_KEY` | 같은 프로젝트의 API Key | 토큰 서명 / 에이전트 등록 |
| `LIVEKIT_API_SECRET` | 같은 프로젝트의 API Secret | 토큰 서명 / 에이전트 등록 |
| `GOOGLE_API_KEY` | Gemini Live API를 사용할 수 있는 Google API 키 | Python 에이전트만 사용 |
| `LIVEKIT_AGENT_NAME` | 기본값 `voicephishing-trainer` | 토큰에 배정하는 이름과 에이전트 등록 이름을 일치시킴 |
| `GEMINI_LIVE_MODEL` | 선택 사항. 계정에서 사용 가능한 Gemini Live 모델 이름 | 생략하면 설치된 Google 플러그인의 기본 모델 사용 |

LiveKit Cloud의 프로젝트 설정에서 URL과 API 키를 확인하고, Gemini 키는 Google AI Studio에서 발급합니다. 세 가지 LiveKit 값은 반드시 같은 프로젝트여야 합니다. Python 코드가 `.env`를 파일 위치 기준으로 읽으므로 토큰 서버와 같은 설정을 사용합니다.

**API Secret과 Google 키를 `frontend/.env*`, `VITE_*` 변수, React 코드에 넣으면 안 됩니다.** Vite 변수는 브라우저 번들에 포함됩니다. `.env`는 Git에서 제외되어 있습니다.

## 2. 실행 순서 (PowerShell)

Node 22.22 이상과 Python 3.10 이상을 사용합니다. 기존 프런트엔드의 React Router가 Node 22.22 이상을 요구합니다.

프로젝트 루트 `voicephishing-trainer` 기준입니다.

첫 번째 터미널 — 토큰 서버:

```powershell
cd backend
npm ci
# .env가 아직 없을 때만 실행
Copy-Item .env.example .env
# 여기서 .env에 실제 키를 채운 뒤 실행
npm run dev
```

두 번째 터미널 — 음성 에이전트:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe agent.py dev
```

LiveKit Cloud에 에이전트를 따로 배포하지 않아도 로컬 `dev` 프로세스가 프로젝트에 등록됩니다. 토큰에 지정한 `LIVEKIT_AGENT_NAME`과 일치하는 에이전트가 방으로 배정됩니다. 기존 에이전트를 연결하려면 이 이름을 기존 에이전트 이름으로 맞추고, 그 에이전트가 토큰의 `metadata.scenarioId`를 처리하도록 연결하면 됩니다.

세 번째 터미널 — 프런트엔드:

```powershell
cd frontend
npm ci
npm run dev
```

`http://localhost:5173`에서 튜토리얼을 마치고 홈의 훈련 시작 → 전화 받기 → 마이크 권한 허용 순서로 진행합니다. 자동 재생이 차단되면 **상대방 음성 듣기**를 누릅니다. Mute 버튼은 실제 마이크를 끄고 켭니다. 다른 통화 아이콘은 기존 표시용 UI입니다.

## 3. 프런트엔드에 붙이는 주소

PC 로컬 개발은 `frontend/.env.local` 없이 동작합니다. `vite.config.ts`가 `/api` 요청을 `http://127.0.0.1:3001`로 전달합니다.

Android 앱이나 프런트/백엔드를 별도로 배포할 때는 `frontend/.env.example`을 `frontend/.env.local`로 복사하고 다음 값을 넣어 **다시 빌드**합니다.

```dotenv
VITE_API_BASE_URL=https://api.your-domain.example
```

이 값은 LiveKit WebSocket 주소가 아니라 **우리 Node 토큰 서버의 HTTPS 주소**입니다. 앱은 이 서버에서 `serverUrl`과 접속 토큰을 받아 LiveKit으로 들어갑니다. 앱에서 `localhost`는 휴대폰 자체이므로 PC 서버 주소로 사용할 수 없습니다. Android Manifest에 마이크 권한을 추가했으며, 네이티브 권한 변경을 반영하려면 빌드 후 `npx cap sync android`를 실행하고 앱을 재설치해야 합니다. 실제 WebView 마이크 승인과 오디오 출력은 기기에서 확인해야 합니다.

Vite 개발 프록시는 배포된 정적 사이트나 `vite preview`에 적용되지 않습니다. 배포 시 `/api`를 Node 서버로 전달하는 HTTPS 리버스 프록시를 두거나 `VITE_API_BASE_URL`을 설정합니다. 토큰 서버의 `ALLOWED_ORIGINS`에는 실제 웹/앱 origin을 추가합니다. 현재 서버는 로컬 개발용으로 `127.0.0.1`에 바인딩합니다. 외부 공개 전에는 기존 로그인 인증과 사용자별 발급 제한을 토큰 API 앞에 연결해야 합니다. CORS는 인증을 대신하지 않습니다.

## 4. 어떤 파일을 바꾸면 되는지

| 파일 | 연결 지점 / 수정할 때 |
| --- | --- |
| `frontend/src/routes/TrainingPage.tsx` | 수신·연결 중·통화·오류 화면과 재시도 버튼 |
| `frontend/src/hooks/useTrainingFlow.ts` | `accept()`가 실제 연결 성공 뒤 통화 타이머 시작. 종료·중단 시 연결 해제 |
| `frontend/src/hooks/useLiveKitCall.ts` | 토큰 요청 → `room.connect()` → `setMicrophoneEnabled(true)` → 상대 음성 `track.attach()` |
| `frontend/src/components/training/InCall.tsx` | 마이크 음소거와 자동 재생 재개 버튼 |
| `backend/src/server.mjs` | `POST /api/livekit/token`, 서버 SDK로 토큰 서명, 방과 에이전트 설정 |
| `backend/agent.py` | Gemini 음성 모델과 한국어 훈련 프롬프트. 대화 내용을 바꾸려면 `INSTRUCTIONS` 수정 |
| `backend/openapi.yaml` | 앱과 토큰 서버 사이의 요청·응답 계약 |
| `frontend/src/mocks/scenario.ts` | 현재 발신자 표시, 55초 훈련 길이, 연습용 Red Flag 시간대 |

토큰 요청은 `scenarioId`와 익명 `userId`, `client` 정보를 포함합니다. 서버가 매번 새로운 방/참가자를 만들고, 마이크 발행·음성 구독용 5분 토큰과 기록 전용 접속 정보를 돌려줍니다. 방 이름이나 참가자 권한은 서버가 정합니다. 에이전트 이름·시나리오·trainingId는 `roomConfig.agents`에 실려 최초 입장 때 전달됩니다. 정확한 형식은 OpenAPI를 따릅니다.

## 5. 확인할 동작과 현재 범위

- 에이전트의 오디오 트랙을 구독한 뒤 통화 타이머를 시작합니다. 30초 동안 오디오가 없으면 에이전트 실행 여부를 안내합니다.
- 마이크 거절, 토큰 서버 오류, 상대 퇴장, 최종 연결 끊김은 오류 화면에서 재시도할 수 있습니다. 수집된 실제 통화는 오류 종료 사유와 누락 상태를 포함해 저장하며 채점 완료로 취급하지 않습니다.
- 통화 종료·훈련 중단·페이지 이탈 시 토큰 요청을 취소하고 음성 요소를 제거하며 마이크 트랙을 정지합니다.
- 튜토리얼은 기존 화면 연습입니다. 실제 LiveKit 통화는 `/training`에서 연결합니다.
- **실제 통화는 발신자·수신자 전사와 버튼 시각을 JSON으로 저장하며 Red Flag 탐지나 점수를 계산하지 않습니다.** 기존 고정 시간대 채점은 실제 통화에서 제거했습니다. 통화는 현재 55초 제한으로 종료되며 이는 시나리오 완수가 아닌 `interrupted`로 기록합니다.

로컬 확인 명령:

```powershell
cd backend
npm test
.\.venv\Scripts\python.exe agent.py --help

cd ../frontend
npm test
npm run lint
npm run build
```

자동 테스트는 실제 SDK로 토큰 서명/권한/에이전트 메타데이터를 검사하고, 클라이언트 테스트에서는 LiveKit 방을 대체하여 연결 실패·취소·마이크 해제·음소거를 검사합니다. 실제 LiveKit/Gemini 음성 왕복과 Android 실기기 검증은 실제 키를 채운 뒤 별도로 확인해야 합니다.

참고: [LiveKit 클라이언트 SDK](https://docs.livekit.io/reference/client-sdk-js/), [토큰 발급](https://docs.livekit.io/frontends/build/authentication/custom/), [에이전트 배정](https://docs.livekit.io/agents/server/agent-dispatch/), [Gemini Live 모델](https://docs.livekit.io/agents/models/realtime/gemini/).
