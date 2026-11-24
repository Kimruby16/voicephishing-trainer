# 개발·운영 안내

## 구성과 실행

프런트엔드는 Node.js 22.22 이상이 필요하다.

- `backend/server.py`: FastAPI 접속 토큰·기록·평가 API
- `backend/agent.py`: LiveKit ↔ Gemini Live 음성 에이전트
- `frontend`: React/Vite 앱

프로젝트 루트에서 PowerShell 터미널을 열어 실행한다.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# .env가 없을 때만 복사하고 키를 설정한다.
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe server.py
```

다른 터미널의 `backend` 폴더에서 에이전트를 실행한다.

```powershell
.\.venv\Scripts\python.exe agent.py dev
```

프런트엔드는 별도 터미널에서 실행한다.

```powershell
cd frontend
npm ci
npm run dev
```

기본 주소는 API `http://127.0.0.1:3001`, 앱 `http://localhost:5173`이다. API와 에이전트는 같은 `LIVEKIT_AGENT_NAME`, 저장 경로, 호스트 시계를 사용한다. **공유 저장 경로당 API 프로세스·worker는 1개**로 운영한다. 환경 변수와 기본값은 [설정 코드](../backend/settings.py)·[환경 변수 예시](../backend/.env.example)를 참조한다. 키·실사용 전사·훈련 기록은 커밋하지 않는다.

## 기록 API

| 요청 | 용도 |
|---|---|
| `GET /api/health` | API 응답 확인 |
| `POST /api/livekit/token` | 방 접속 토큰과 기록 접근 정보 발급 |
| `POST /api/training/{id}/finish` | 종료 시각·사유·버튼 원본 저장 |
| `GET /api/training/{id}` | 기록·평가 상태와 JSON 조회 |
| `POST /api/training/{id}/retry` | 기록·평가 처리 재시도 |
| `GET /api/training/{id}/connection` | Gemini 연결 상태 조회 |
| `POST /api/training/{id}/connection/retry` | 자동 연결 복구 실패 후 수동 재연결 |

기록·연결 API에는 토큰 응답의 `recording.recordToken`을 `Authorization: Bearer ...`로 전달한다. 전체 요청·응답 스키마는 `/openapi.json`에서 확인한다.

버튼 원본은 `{eventId, pressedAtUnixMs}`이며, 기기 시계는 토큰 응답의 `serverTimeUnixMs`로 보정하고 `clockUncertaintyMs`를 남긴다. `/finish`의 재전송 본문은 최초 요청과 같아야 한다.

저장 경로는 `backend/data/training/<trainingId>/`이다. `transcript-events.json`은 원본 전사 이벤트, `capture.json`은 에이전트 결과, `finish.json`은 종료·버튼 원본, `record.json`은 통합 기록이다. `schemaVersion=4`는 화자·원문·발화 시각과 겹침을 보존하고, 확인되지 않은 시각은 `null`로 남긴다. 전사는 Gemini가 제공한다. 사용자 발화 시각은 전사 항목에 기록된 시작·종료 시각을 우선 사용하고, 두 시각이 모두 확인되지 않으면 하나로 특정할 수 있는 로컬 VAD 구간을 사용한다. 발신자 발화 시각은 서버의 에이전트 출력을 기준으로 한다.

## 평가와 결과 연동 계약

| 항목 | 산식 | 상한 |
|---|---|---:|
| RF 탐지 | `40 × 발견 수 / 평가 대상 수` | 40 |
| 명시적 사기 의심 | 한 번 이상 표현하면 20, 없으면 0 | 20 |
| 위험 요구 거절 | `40 × 성공 수 / 평가 대상 수` | 40 |
| 총점 | 세 항목이 모두 수치로 산정됐을 때 합산 | 100 |

비율 점수는 소수점 한 자리로 반올림한다. 성공 수는 전체 수를 초과할 수 없으며 잘못된 건수·범위 밖 점수는 계산 오류다. 모델은 근거를 추출하고 서버가 점수를 계산한다.

- 실행 RF 기준: [rf_rules.md](../backend/rf_rules.md). 최초·반복 발생마다 시작부터 종료 후 10초까지 입력을 인정하며, 겹치면 가장 최근 대상 하나에 연결한다. 같은 행동의 반복·중복 입력은 추가 가산하지 않는다. 오탐은 기록하고 별도 감점하지 않는다.
- 거절 기준과 RF→RA 목록: [response_rules.json](../backend/response_rules.json). 같은 발언의 모든 위험 요구를 거절해야 성공이다. 반복 요구는 각 발생 발언을 평가한다. 다음 발신자 발언이 시작되면 응답 구간을 닫고, 첫 실질 답변만 사용한다. 대상이 명확한 겹친 거절과 통화 중단 의사는 인정한다. 응답 전사가 없는 요구는 제외하고, 질문·맞장구만 있는 응답은 실패다.
- 정상 대상 0건은 건수 `0`, 점수 `null`, `scoreStatus=no_targets`이며 해당 항목에 **평가 대상 없음**을 표시한다. 총점은 **총점 미산정**으로 표시한다.
- 오류의 미확인 건수·점수는 `null`, `scoreStatus=unavailable`이며 **평가 불가**와 재시도를 표시한다. 진행 중에는 로딩을 표시한다. 정상 0점은 미산정과 구분한다.
- 한 항목이 실패해도 다른 정상 점수는 보존한다. 재시도는 실패한 평가만 갱신하며 정상 완료 결과를 반복 호출하지 않는다.

`evaluation.status/score`는 RF 평가, `evaluation.responseBehavior`는 추가 평가, `responseBehaviorScore`는 추가 60점 합계, `totalScore`는 100점 합계다. RF 완료 후 추가 평가가 진행 중일 수 있으므로 두 상태를 모두 확인한다. 과거 완료 기록에 추가 평가가 없으면 조회만으로 자동 재평가하지 않는다.

위 화면 문구와 상태 구분은 프런트엔드 연동 계약이다. 백엔드는 점수·상태·근거를 JSON으로 제공한다. [합성 응답 예시](../backend/test/fixtures/evaluation_results.json)를 참고할 수 있다.

기본적으로 RF 요청 1회와 추가 평가 요청 1회를 사용한다. 모델·제한 시간은 `RF_EVALUATION_*`, `BEHAVIOR_EVALUATION_*`로 설정한다. 실제 모델 호출에는 유효한 키가 필요하고 비용이 발생할 수 있다.

## 연결 복구

Gemini 연결이 끊기면 1·2·4초 간격으로 최대 3회 자동 복구한다. 각 연결 준비 제한은 10초다. 자동 복구가 끝나면 `retry_exhausted`로 대기하고, `/connection/retry` 요청마다 1회 수동 시도한다. 요청에는 최신 `outageId`와 선택마다 생성한 `requestId` UUID를 사용하며 전송 재시도에는 같은 값을 유지한다. 202는 접수, 409는 상태 재조회가 필요하다는 뜻이다.

통화 종료는 `/finish`로 저장한 뒤 방에서 나간다. 기기·LiveKit·API 접속 문제와 Gemini 장애를 구분하고, 연결 상태를 받지 못했다고 임의로 Gemini 재시도를 요청하지 않는다. SDK 내부 훅을 사용하는 연결 복구 코드는 SDK 변경 시 회귀 검증이 필요하다.

## 검사와 현재 범위

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m pytest test -q
```

```powershell
cd frontend
npm run build
npm run lint
```

자동 검사는 합성 전사와 로컬 HTTP/WebSocket 대역 서버를 사용한다. 시험 데이터는 `backend/test/fixtures/`에 둔다. RF 표본 기준과 실행 규칙은 구분하며 실행 기준은 `backend/rf_rules.md`다. 실제 Gemini 의미 판정 품질과 실기기 통화 품질은 별도 검증이 필요하다.

앱에서 빨간 종료 버튼을 누르면 `trainee_hangup`으로 기록한다. 종료 안내 후 훈련 중단 화면을 표시하며, 서버는 전사와 버튼 입력을 저장하고 `evaluation: null`을 반환한다. AI가 끝낸 통화(`completed`)는 종료 안내 후 분석 화면에서 `GET /api/training/{id}`를 조회한다. 두 평가가 끝나면 `totalScore`와 RF별 카드(서버 인용 + `frontend/src/lib/rfRules.ts` 문구)를 보여준다. 일시 오류(`error`)일 때만 "다시 평가하기"(`/retry`)를 보여준다. 개발자 평가 화면은 아직 목데이터다. 외부 배포에는 사용자 인증과 요청 제한을 추가해야 한다.
