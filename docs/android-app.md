# 안드로이드 앱 (사용자 앱 / 개발자 앱)

## 구성과 선택 이유

같은 코드로 앱 2개를 빌드한다. 개발자 평가 화면(오답노트 → 통화 상세 → "개발자 평가 보기")은 개발자 앱에서만 열린다.

| 앱 | Build Variant | 앱 ID | 홈 화면 이름 | 개발자 평가 화면 |
| --- | --- | --- | --- | --- |
| 사용자 앱 | `userDebug` | `com.voicephishing.trainer` | 보이스피싱 모의훈련 | 없음 (버튼 없음, 주소로 들어가도 상세 화면으로 돌아감) |
| 개발자 앱 | `devDebug` | `com.voicephishing.trainer.dev` | 개발자모드 | 있음 |

**앱을 나눈 이유: 지금은 로그인이 없어서 사용자 정보만으로 개발자인지 알 수 없다.**
앱은 이름·생년월일(선택)만 기기에 저장하고 계정이나 로그인 정보를 받지 않는다. 그래서 "이 사람이 개발자인가"를 사용자 정보로 판단할 방법이 없고, 처음부터 설치한 앱으로 구분한다.

| 방법 | 이 프로젝트에서의 차이 |
| --- | --- |
| 로그인 후 권한으로 구분 | 가장 정확하지만 계정·로그인·서버 권한 확인을 새로 만들어야 함. 배포하지 않는 시연용에 비해 범위가 큼 |
| 앱 안 숨은 토글·비밀번호 | 사용자가 우연히 찾거나 켤 수 있고, 사용자 앱에 개발자 기능으로 가는 길이 남음 |
| **앱 2개로 분리 (선택)** | 로그인 없이 구분됨. 사용자 앱에는 개발자 화면으로 가는 경로가 없고, 개발자 앱은 팀원만 설치함 |

브라우저(`npm run dev`)는 개발할 때만 쓰므로 항상 개발자 모드로 본다.

### 개발자 앱 판별 흐름

```text
build.gradle productFlavors (user / dev)
  → BuildConfig.FLAVOR
  → FakeCallPlugin.getBuildInfo()  { dev: true / false }
  → src/lib/devMode.ts initDevMode()  (main.tsx에서 화면을 그리기 전에 한 번 호출)
  → isDevMode()
```

| 파일 | 역할 |
| --- | --- |
| `frontend/android/app/build.gradle` | `productFlavors` `user` / `dev`. `dev`는 `applicationIdSuffix ".dev"` |
| `frontend/android/app/src/dev/res/values/strings.xml` | 개발자 앱 이름 "개발자모드" |
| `frontend/android/.../FakeCallPlugin.kt` | `getBuildInfo()`: 개발자 앱이면 `dev: true` |
| `frontend/src/lib/devMode.ts` | 브라우저면 켬, 앱이면 `getBuildInfo()` 결과를 따름. 호출이 실패하면 끔 |

## 실행 (frontend 폴더 기준)

```bash
npm install            # 처음이거나 패키지가 바뀌었을 때
npm run build          # 웹 코드 빌드 (dist는 git에 없으므로 받은 뒤 직접 빌드)
npx cap sync android   # 빌드 결과를 안드로이드 프로젝트로 복사
```

| 보는 곳 | 방법 |
| --- | --- |
| 브라우저 | `npm run dev` → http://localhost:5173 (항상 개발자 모드) |
| 에뮬레이터 (Android Studio) | `frontend/android`를 열고 왼쪽 아래 **Build Variants**에서 `devDebug` 또는 `userDebug` 선택 → ▶ 실행 |
| 에뮬레이터 (명령어) | `npx cap run android --flavor dev` / `npx cap run android --flavor user` |
| 실제 폰 | `android` 폴더에서 `./gradlew assembleUserDebug assembleDevDebug` → `app/build/outputs/apk/user/debug/app-user-debug.apk`, `app/build/outputs/apk/dev/debug/app-dev-debug.apk`를 폰에 설치 |

웹 코드를 고쳤으면 `npm run build` → `npx cap sync android`를 다시 해야 앱에 반영된다.

### 에뮬레이터에서 훈련 통화하기

훈련 통화는 PC의 백엔드 API(`server.py`, 3001번)와 에이전트(`agent.py dev`)가 켜져 있어야 한다. 에뮬레이터 안의 `127.0.0.1`은 에뮬레이터 자신이라, 켤 때마다 PC 포트로 넘겨준다.

```powershell
# "emulator-5554  device"가 보이면 연결됨
& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" devices
# 에뮬레이터 3001 → PC 3001. "3001"이 출력되면 성공
& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" reverse tcp:3001 tcp:3001
```

- 마이크: 에뮬레이터 `⋯`(Extended controls) → Microphone → "Virtual microphone uses host audio input"을 켠다. 실행할 때마다 꺼질 수 있다.
- AI는 먼저 말하지 않는다. 받은 뒤 먼저 말을 건다.

## 주의

- Android Studio에서 ▶만 누르면 지금 선택된 Variant로 실행된다. 실행 전에 Build Variants를 확인한다.
- 두 앱은 저장소가 따로라서 튜토리얼 완료 여부·오답노트 기록이 각자 쌓인다. 개발자 앱을 처음 열면 튜토리얼부터 나온다.
- 시연할 때 사용자 화면은 사용자 앱으로 보여준다.
- 두 앱의 수신 알림·전체 화면 알림 등 기존 기능은 같다. Kotlin은 앱 ID를 `context.packageName`으로 읽는다.

## 현재 범위와 한계

- 배포하지 않는 시연용이다. 두 앱은 같은 웹 코드를 쓰므로 사용자 앱에도 개발자 화면 코드는 들어 있다. 보이지 않고 들어갈 수 없을 뿐이다.
- 출시한다면 다음을 추가한다.
  - 사용자 앱 빌드에서 개발자 화면 코드를 제외 (웹 코드를 앱별로 따로 빌드)
  - 사용자 앱만 스토어에 올리고 개발자 앱은 팀 내부에만 배포
  - 로그인을 도입하면 서버의 평가 기록 조회에 개발자 권한 확인을 추가
- 개발자 평가 화면은 지금 목데이터(`frontend/src/mocks/devRecords.ts`)를 보여준다. 서버 연결 후 `GET /api/training/{id}` 응답으로 바꾼다.
