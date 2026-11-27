# 개발·운영 안내

## 구성과 실행

프런트엔드는 Node.js 22.22 이상이 필요하다.

- `backend/server.py`: FastAPI 접속 토큰·기록·평가 API
- `frontend`: React/Vite 앱

훈련 통화는 LiveKit Cloud에 배포된 my-agent(`assistant-capstone-2026`)가 받는다. 에이전트를 직접 실행하거나 배포하려면 [my-agent 안내](../my-agent/README.md)를 참고한다.

프로젝트 루트에서 PowerShell 터미널을 열어 실행한다.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# .env가 없을 때만 복사하고 키를 설정한다.
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe server.py
```

프런트엔드는 별도 터미널에서 실행한다.

```powershell
cd frontend
npm ci
npm run dev
```

기본 주소는 API `http://127.0.0.1:3001`, 앱 `http://localhost:5173`이다. **공유 저장 경로당 API 프로세스·worker는 1개**로 운영한다. 환경 변수와 기본값은 [설정 코드](../backend/settings.py)·[환경 변수 예시](../backend/.env.example)를 참조한다. 키·실사용 전사·훈련 기록은 커밋하지 않는다.

## 기록 API

| 요청 | 용도 |
|---|---|
| `GET /api/health` | API 응답 확인 |
| `POST /api/training` | 수신 화면에서 기록과 에이전트에 넘길 값을 미리 만들고 기록 접근 정보 발급 |
| `POST /api/training/{id}/token` | 받기 뒤 방을 만들고 에이전트를 부른 뒤 방 접속 토큰 발급 |
| `POST /api/training/{id}/cancel` | 받지 않은 전화의 준비 기록 삭제 |
| `POST /api/livekit/token` | 이전 앱용. 준비와 토큰 발급을 한 요청으로 처리 |
| `POST /api/training/{id}/finish` | 종료 시각·사유·버튼 원본·전사 저장 |
| `GET /api/training/{id}` | 기록·평가 상태와 JSON 조회 |
| `POST /api/training/{id}/retry` | 기록·평가 처리 재시도 |

기록 API에는 준비 응답(또는 토큰 응답의 `recording`)의 `recordToken`을 `Authorization: Bearer ...`로 전달한다. 전체 요청·응답 스키마는 `/openapi.json`에서 확인한다.

버튼 원본은 `{eventId, pressedAtUnixMs}`이며, 기기 시계는 토큰 응답의 `serverTimeUnixMs`로 보정하고 `clockUncertaintyMs`를 남긴다. `/finish`의 재전송 본문은 최초 요청과 같아야 한다.

앱은 my-agent가 발행한 양쪽 전사(`lk.transcription`)를 모아 `/finish`의 `capture`로 보낸다. 서버는 `backend/data/training/<trainingId>/`에 `capture.json`(전사), `finish.json`(종료·버튼 원본), `record.json`(통합 기록)을 저장한다. `schemaVersion=4`는 화자·원문·발화 시각과 겹침을 보존한다.

앱은 구조화된 수집 결과에서 항목 코드만 `capture.collectedPda`로 보내고, 서버는 이를 `record.json`의 `collectedPda`에 저장한다. 구조화된 값은 동의한 사용자의 휴대폰에만 보관한다. 통화 중 훈련자가 말한 내용은 전사(`turns`)에 그대로 남는다.

## 평가와 결과 연동 계약

| 항목 | 산식 | 상한 |
|---|---|---:|
| 의심 발언 찾기 | `40 × 발견한 위험 발언 수 / 평가 대상 위험 발언 수` | 40 |
| 대응행동 | 안전 행동을 한 번 이상 하면 60, 의심만 말하면 30, 둘 다 없으면 0 | 60 |
| 총점 | 두 점수의 합 | 100 |

비율 점수는 소수점 한 자리로 반올림한다. 성공 수는 전체 수를 초과할 수 없으며 잘못된 건수·범위 밖 점수는 계산 오류다. 모델은 근거를 추출하고 서버가 점수를 계산한다.

- 실행 RF 기준은 [rf_rules.md](../backend/rf_rules.md)에 있다. `rf-v4`는 위험 발언 시작부터 다음 발신자 발언이 시작되기 직전까지 버튼과 음성 반응을 인정한다. 마지막 발언은 통화 종료 시각까지 인정한다. 한 발언에 위험 신호가 여러 개여도 탐지 1건이고, 반응은 가장 최근에 시작한 위험 발언 하나에 연결한다. 같은 요구의 반복과 중복 반응은 추가 가산하지 않는다. 오탐은 기록하고 별도 감점하지 않는다.
- 위험 요구를 명확히 거절하거나, 공식 경로로 직접 확인하겠다고 말하거나, 의심 상황에서 통화를 끊겠다고 말하면 안전 행동으로 인정한다. 훈련자가 직접 전화를 끊은 경우, 첫 인사를 포함해 통화 종료까지 발신자 발언이 한 단위 이상 전사와 시각으로 확인되면 의심 버튼 사용과 관계없이 대응행동 60점을 준다. 통화 전체에서 가장 높은 대응 점수 하나를 적용한다.
- 탐지 대상이 0건이면 `scoreStatus=no_targets`이고 탐지 점수와 총점은 `null`이다. 산정된 대응행동 점수는 `responseBehaviorScore`에 남는다. 직접 종료로 확정된 대응행동 점수는 탐지 분석에 실패해도 보존한다. 기록이나 평가 오류의 미확인 점수는 `null`이며, 일시 오류에는 다시 평가하기를 제공한다.

`evaluation.status`는 평가 진행 상태다. `score`는 탐지 40점, `responseBehaviorScore`는 대응행동 60점, `totalScore`는 100점 합계다. 이전 버전 기록에서는 `responseBehavior`에 별도 평가 세부 결과가 저장된다. 완료된 과거 기록은 조회 시 기존 결과를 반환한다.

백엔드는 점수, 상태, 근거를 JSON으로 제공한다. [이전 버전 합성 응답 예시](../backend/test/fixtures/evaluation_results.json)를 참고할 수 있다.

새 통화는 LiteLLM 요청 한 번으로 발신자의 위험 신호와 훈련자의 반응을 함께 추출한다. 공급자가 `503`을 반환하면 같은 평가를 1.5초 뒤 한 번만 더 요청한다. 서버가 근거의 원문 일치 여부를 확인하고 시간 매칭과 채점을 수행한다. 기본 모델은 `gemini-3.5-flash-lite`이며 모델과 제한 시간은 `RF_EVALUATION_*`로 설정한다. `BEHAVIOR_EVALUATION_*`는 이전 버전에서 별도 평가가 남은 기록에 사용한다. 접두사 없는 모델은 Gemini로 처리하며 `GEMINI_API_KEY`를 쓴다. `openai/gpt-5`처럼 공급자 접두사를 붙이면 해당 키(`OPENAI_API_KEY` 등)를 설정한다.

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

자동 검사는 합성 전사와 로컬 HTTP 대역 서버를 사용한다. 시험 데이터는 `backend/test/fixtures/`에 둔다. RF 표본 기준과 실행 규칙은 구분하며 실행 기준은 `backend/rf_rules.md`다. 실제 모델의 의미 판정 품질과 실기기 통화 품질은 별도 검증이 필요하다.

my-agent가 LiveKit 방을 삭제하거나 접속 후 7분 30초가 지나면 앱은 `/finish`에 `completed`를 보낸다. 훈련자가 빨간 종료 버튼을 누르면 `trainee_hangup`을 보낸다. 종료 안내 후 분석 화면에서 `GET /api/training/{id}`를 조회한다. 평가가 끝나면 점수와 함께 실제 발언, 사칭 수법, 대응방법을 보여준다. 오답노트에는 기기에 저장된 결과가 표시된다. 위험 신호 평가가 완료된 두 종료 유형의 기록은 별도 시나리오 품질 평가에도 사용할 수 있다. 개발자 평가 화면은 목데이터를 표시한다. 외부 배포에는 사용자 인증과 요청 제한을 추가해야 한다.
