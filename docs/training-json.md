# 통화 전사 JSON 저장

자동 검증 범위·결과와 재실행 방법은 [검증 결과](training-json-validation.md)에 정리했다.

구현 범위는 실제 대화·버튼 입력 수집과 schemaVersion 3 파일 저장이다. RF 표 로딩·탐지, 대응행동 평가, 점수 계산은 실행하지 않는다. 실제 통화 종료 화면에서는 저장 상태와 JSON 내보내기를 보여준다. 튜토리얼과 기존 예시 오답노트는 유지한다.

## 준비와 실행

기존 [LiveKit 안내](livekit.md)의 세 프로세스 실행에 앞서 `backend`에서 한 번 실행한다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe transcribe.py --download-model
```

Whisper는 `faster-whisper==1.2.1`, 기본 다국어 `base`, CPU/int8이다. `WHISPER_MODEL` 변경 시 해당 모델을 다시 준비한다. 다운로드 위치는 `backend/data/whisper-models`다. 실제 전사는 캐시만 사용하므로 모델이 없으면 실패를 명시한다. OpenAI 키는 필요 없으며, 준비 이후 JSON 변환·Whisper 전사에서 추가 LLM/음성인식 API를 호출하지 않는다.

**Node 서버와 Python 에이전트는 동일한 데이터 디렉터리와 호스트 시계를 사용해야 한다.** 기본 디렉터리는 코드 위치 기준 `backend/data/training`이다. 다른 PC·컨테이너에서는 공유 볼륨과 시계 동기화가 필요하다. 환경변수 `TRAINING_DATA_DIR`에는 두 프로세스에서 같은 절대 경로를 지정한다. `WHISPER_PYTHON`은 전사용 Python 경로이며 기본값은 프로젝트 `.venv`다.

## 저장 흐름과 파일

토큰 발급 → 에이전트의 실제 출력 전사·수신자 마이크 수집 → 앱의 종료/버튼 이벤트 저장 → 에이전트가 마지막 발화를 마무리 → 별도 Whisper 프로세스 → 시간순 병합 → 원자적 JSON 저장 순서다. Whisper 작업은 에이전트 종료 제한 시간 밖에서 실행한다.

```text
backend/data/training/<trainingId>/
  session.json        # 익명 사용자/앱/시나리오, 기록 토큰 해시
  caller-events.json  # Gemini 출력 전사와 발화 metrics 원본
  mic-1.wav           # 수신자 마이크; 트랙/프레임 공백마다 추가 파일
  agent.json          # 에이전트가 마무리한 수집 기록
  finish.json         # 원본 버튼 시각과 종료 사유
  transcript.json     # Whisper 결과를 합친 중간 기록
  record.json         # 최종 JSON 파일
  error.json          # 처리 실패 시 진단 상태
```

`backend/data`는 Git에서 제외한다. 음성·전사 원본은 로컬 개발 저장소에 남으며 별도 외부 서비스에 업로드하지 않는다. 파일 내보내기는 웹 다운로드, Android 시스템 파일 선택기를 사용한다. 기록 API는 해당 통화의 전용 `recordToken`을 요구한다. LiveKit 참가 토큰은 저장하지 않는다. 토큰 발급 API의 로그인 인증은 기존과 같이 공개 배포 전 별도 연결이 필요하다.

## 필드 출처

[JSON Schema](../backend/training-record.schema.json)와 [OpenAPI](../backend/openapi.yaml)가 계약이다. 기존 `vpt.v1.results`는 기존 오답노트용으로 유지하며 신규 실제 통화는 여기에 채점 결과를 쓰지 않는다. schemaVersion 2 JSON을 읽는 기존 사용처는 발견되지 않았다.

| 필드 | 실제 출처 |
| --- | --- |
| `trainingId` | 서버가 통화 시도마다 발급한 UUID |
| `userId` | 기기에 보관한 익명 UUID |
| `client` | 웹 package.json 또는 Android 설치 패키지 정보 |
| `scenario` | 서버가 허용한 시나리오 설정·명시적 버전 |
| `callers` | 실제 출력이 관찰된 역할과 화면 표시 설정 |
| `call.startedAt` | 에이전트가 훈련자 연결 후 기록을 시작한 시각 |
| `call.endedAt` | 앱의 종료 이벤트 시각을 서버 시계로 보정한 값 |
| `call.localDate` | 시작 시각의 한국 날짜(UTC+09:00) |
| 발신자 `turns` | Gemini Live assistant 출력 전사와 LiveKit 발화 metrics |
| 수신자 `turns` | 마이크 WAV의 Whisper segment와 녹음 시작 오프셋 |
| `buttonPressEvents` | Android OS 키 이벤트 또는 웹 A+D 이벤트 |
| `confidence` | 실제 제공되는 0~1 값이 없어 생략 |
| `redFlagEvents` | 항상 빈 배열 |
| `capture` | 누락·전사/시각 출처·시계 보정 불확실성 |

시나리오 대본이나 Gemini input 전사를 실제 출력/Whisper 전사 대신 쓰지 않는다. 원문은 요약·수정하지 않는다. 현재 에이전트에는 명시적 역할 전환 이벤트가 없어 **실시간 수집은 C1 한 명**이다. 대사만으로 C2를 추정하지 않는다. 변환 구조는 여러 callerId를 보존할 수 있지만, 이후 전환 기능은 실제 전환 시점과 callerId를 수집기에 전달해야 한다.

## 시간과 종료 사유

모든 상대 시각은 같은 통화 시작 기준 ms다. 에이전트는 wall clock을 한 번 잡고 monotonic clock으로 수신 프레임 시각을 잰다. Whisper segment에 WAV 시작 오프셋을 더한다. 프레임 공백이 250 ms를 넘으면 파일을 나누고 실제 오프셋을 보존한다. 겹친 발화는 시간을 밀지 않고 시작 시각 순서로 seq만 매긴다.

앱은 토큰 요청의 중간점으로 서버 시계 차이를 추정하고 절반 RTT를 `buttonClockUncertaintyMs`에 남긴다. 이는 비대칭 네트워크 지연을 포함한 오차의 보장값은 아니다. Android는 브리지 콜백 시각 대신 원본 `KeyEvent.eventTime`을 사용한다. 위·아래 버튼이 500 ms 안에 함께 눌리면 1회이고 둘 다 놓아야 다음 입력이 가능하다. 키 반복은 제외하며 단일 볼륨 버튼의 기본 동작은 유지한다.

발신자 시각은 **에이전트의 음성 출력 기준**이다. 기기 스피커 재생 지연·자동 재생 차단은 아직 측정하지 않아 `devicePlaybackVerified: false`다. 중단된 Gemini 발언은 단어와 오디오의 정밀 정렬이 없어 검토 필요 상태로 표시한다. 이후 버튼 정답 판정에는 기기 재생 시각 보정이 필요하다.

사용자 종료는 `trainee_hangup`, 연결 오류는 `error`, 이탈/복구 및 현재의 55초 제한은 `interrupted`다. 고정 시간 경과를 시나리오 완수로 판단하지 않는다. `completed`는 계약상 지원하지만 현재 실제 완수 이벤트가 없어 자동 부여하지 않는다.

## 누락과 복구

전사 실패·시각 누락은 `capture.status: partial`과 `issues`에 남긴다. 발화 시각은 있지만 전사가 없으면 `text: null`, 시각 자체가 없으면 최종 turns에 넣지 않고 원본과 진단을 남긴다. 없는 문장·시각·신뢰도를 만들지 않는다. 수신자가 말하지 않아 수신자 발화가 비어 있는 것은 허용한다.

원본 수집 자체가 없거나 Python 실행이 실패하면 저장 성공으로 표시하지 않는다. 종료 요청은 먼저 디스크에 저장하고 앱에도 임시 보관해 재시도한다. 다음 훈련 화면 진입 시 미완료 요청을 재전송한다. 비정상 종료로 종료 이벤트가 없으면 마지막 5초 heartbeat를 근거로 `interrupted`로 복구하고 불확실성을 추가한다. 프로세스를 강제 종료해 에이전트가 원본을 마무리하지 못한 경우 복구가 제한된다.

## 이후 평가 권장안 (미구현)

원본 JSON은 보존하고 별도 평가 JSON을 생성하는 편이 좋다.

1. 버전이 있는 RF 표로 발신자 발언을 판정한다. 수신자 발언은 문맥으로 참조하고, 한 발언의 여러 RF를 허용한다. 각 판정에 seq·인용 근거·RF ID·표 버전을 남긴다.
2. 수신자 대응은 직전 의심 발언과 이후 문맥으로 평가한다. 확인하겠다는 발언과 실제 종료·공식 경로 확인 같은 행동 근거를 구분한다.
3. 버튼을 실제 RF 발언 재생 구간과 연결한다. 반응 지연 허용 범위는 실측으로 정하고 중복 입력·여러 RF가 겹치는 입력 규칙을 명시한다. 버튼을 RF 존재의 근거로 사용하지 않는다.
4. 탐지·오탐·대응행동을 각각 집계한 뒤 합산 기준을 결정한다. partial 기록은 검토하거나 평가에서 제외한다.

trainingId와 원본/RF 표/평가 기준 버전을 함께 저장하면 기준 변경 후 재평가할 수 있다. 현재 코드에서는 이 평가를 호출하지 않는다.
