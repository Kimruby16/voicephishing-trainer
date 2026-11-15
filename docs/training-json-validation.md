# 통화 JSON 자동 검증 결과

2026-11-15, `feat/call-transcript-json`에서 확인했다. 실제 Gemini 통화나 휴대폰에서 생성한 데이터가 아닌 자동 테스트·합성 음성 검증 결과다.

| 확인 | 결과 |
| --- | --- |
| 프런트엔드 | 20개 통과 |
| Node 서버/변환기/실제 로컬 HTTP | 14개 통과 |
| Python 원본 수집/전사 처리 | 12개 통과 |
| 한국어 합성 WAV → 실제 오프라인 Whisper → HTTP → JSON 파일 저장 | 통과 |
| 저장 파일의 JSON Schema 2020-12 검증(UUID·날짜 형식 포함) | 통과 |
| 웹 빌드·린트, Python/Node 문법, 에이전트 CLI 로딩 | 통과 |
| Android 컴파일 | SDK 위치가 설정되지 않아 미완료 |
| Gemini Live 실제 음성 왕복·실제 볼륨 버튼·기기 재생 시각 | 미검증 |

## 확인한 동작

발신자·수신자 원문/화자 매핑, 시간순 seq, 겹친 발화의 원래 구간, 녹음 오프셋과 음소거 공백, 반복 키 입력 제외, 순차 입력 제외, 양쪽 키 해제 후 재입력, 지연된 네이티브 콜백의 원본 시각 보존을 확인했다. 복수 발신자는 변환기 입력 데이터로 검증했으며 현재 실시간 수집의 C1 제한은 그대로다.

버튼 여러 번/0회, 수신자 무발언, 전사 누락/실패, 발신자 전사 시각 누락, 네 가지 종료 사유 보존, 실제 앱의 사용자 종료와 55초 제한 종료, 채점 결과 미저장, RF 빈 배열, 미제공 confidence 생략을 확인했다. API 접근 토큰 격리, 동시·반복 종료 요청, 저장 내용 변경 거절, 파일 저장 결과와 HTTP 응답의 일치, 오류 후 재시도도 확인했다.

## 발견해 수정한 문제

- 누락 진단이 없는 `text: null`도 partial로 처리한다.
- HTTP 200이어도 상태 형식이나 저장 JSON 버전이 잘못되면 오류로 표시하고 재시도 기록을 유지한다.
- 마이크 스트림 종료가 실패해도 확보한 전사와 진단을 저장한다.
- 설치된 PyAV 19.0.2와 faster-whisper 1.2.1의 일반 파일 디코더가 호환되지 않았다. 앱이 기록하는 16 kHz mono PCM16 WAV를 표준 wave 모듈로 읽어 float32 파형으로 전달하도록 수정했다. 다른 샘플레이트는 잘못된 시각으로 처리하지 않고 오류로 남긴다. 파형 입력은 [faster-whisper가 지원하는 입력 형식](https://github.com/SYSTRAN/faster-whisper)이다.

## 재실행

프런트엔드:

```powershell
cd frontend
npm test
npm run lint
npm run build
```

백엔드:

```powershell
cd backend
npm test
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_*.py' -v
```

한국어 합성 음성 검증(Windows의 Microsoft Heami Desktop과 준비된 Whisper base 모델 필요):

```powershell
cd backend
powershell -NoProfile -File scripts/create-validation-audio.ps1
node scripts/validate-recording.mjs
```

합성 WAV는 `backend/data/validation/trainee-ko.wav`, 결과 위치는 `backend/data/validation/latest-result.json`에 기록된다. 해당 trainingId 폴더의 `record.json`이 실제 저장 파일이다. 자동 검증용 발신자 발언은 고정 fixture이며 수신자 전사는 실제 Whisper 결과다. `synthetic_validation_fixture` 진단으로 실제 훈련 기록과 구분하고 partial로 남긴다. 이 데이터는 채점에 사용하면 안 된다. 데이터 디렉터리는 Git에서 제외한다.

이 환경에서는 위 WAV가 “검증용 문장입니다. 저는 돈을 보내지 않겠습니다. 전화를 끊고 공식 번호로 확인하겠습니다.”로 전사되고 버튼 500 ms·1500 ms가 JSON에 보존되었다. 실제 마이크의 소음·억양에 대한 정확도를 보장하는 결과는 아니다.

## 실제 통화에서 남은 확인

SDK 경로를 `ANDROID_HOME` 또는 `frontend/android/local.properties`에 지정하고 네이티브 앱을 빌드·설치해야 한다. 한글 경로에 대한 Android 빌드 검사를 이번 명령에서만 해제하려면 PowerShell에서 `'-Pandroid.overridePathCheck=true'`를 인용한다. 앱에서 통화한 뒤 양쪽 원문, 종료 직전 발화, 실제 볼륨 버튼 시각, JSON 내보내기를 확인해야 한다. 특히 에이전트 출력 시각과 기기 재생 시각의 차이는 이후 버튼 정답 판정 전에 별도로 측정해야 한다.
