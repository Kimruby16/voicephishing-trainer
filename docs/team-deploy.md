# 팀원에게 앱 배포 (Tailscale Funnel)

## 구성과 선택 이유

팀원 폰의 앱이 **내 PC의 서버**(`server.py`, 3001번)에 닿아야 훈련 통화가 된다. 통화 음성은 LiveKit Cloud를 거치므로 따로 할 일이 없다.

```text
팀원 폰 앱 ─ https://내PC이름.xxxx.ts.net ─ (Tailscale Funnel) ─ 내 PC server.py :3001
           └─ LiveKit Cloud ↔ my-agent (LiveKit Cloud) ↔ Gemini Live
```

| 방법 | 차이 |
| --- | --- |
| USB·무선 디버깅 + `adb reverse` | 내 PC에 연결한 폰에서만 된다. 팀원 폰의 `127.0.0.1`은 팀원 폰 자신이다 |
| 같은 Wi-Fi에서 PC IP로 접속 | 서버 `HOST`, Windows 방화벽, 앱의 http 차단을 모두 풀어야 하고, 같은 공간에 있을 때만 된다 |
| cloudflared 임시 터널 | 켤 때마다 주소가 바뀌어 APK를 다시 빌드·전달해야 한다 |
| Cloudflare 이름 있는 터널 | 주소가 고정되지만 Cloudflare에 등록한 도메인(유료)이 필요하다 |
| **Tailscale Funnel (선택)** | 무료로 **고정 https 주소**를 준다. https라서 앱의 http 차단에 걸리지 않고, 팀원은 Tailscale을 설치할 필요가 없다 |

## 팀원이 하는 것

APK를 받아 설치만 한다. 서버 주소는 빌드할 때 APK 안에 들어가므로 env 파일이나 Tailscale은 필요 없다.

1. 받은 `app-user-debug.apk`를 연다.
2. "출처를 알 수 없는 앱 설치"를 허용한다. Play Protect 경고가 뜨면 "무시하고 설치"를 누른다.
3. 다른 사람이 빌드한 같은 앱이 이미 있으면 서명이 달라 덮어 설치되지 않는다. 먼저 지우고 설치한다.

## 서버를 켜는 사람이 하는 것

### 처음 한 번

1. Tailscale 설치·로그인
   ```powershell
   winget install --id Tailscale.Tailscale
   ```
   설치 후 작업 표시줄의 Tailscale 아이콘에서 로그인한다 (Google 계정 등).
2. 공개 주소 켜기
   ```powershell
   & "C:\Program Files\Tailscale\tailscale.exe" funnel --bg 3001
   ```
   처음이면 Funnel을 허용하라는 링크가 나온다. 브라우저로 열어 허용한 뒤 같은 명령을 다시 실행한다. `https://내PC이름.xxxx.ts.net` 주소가 나오고 이 주소는 바뀌지 않는다.
3. 주소를 `frontend/.env.production`에 넣는다.
   ```text
   VITE_API_URL=https://내PC이름.xxxx.ts.net
   ```
   `.env.production`은 `npm run build`에만 적용된다. 브라우저 개발(`npm run dev`)은 계속 `http://127.0.0.1:3001`을 쓴다.
4. 확인: 브라우저에서 `https://내PC이름.xxxx.ts.net/api/health`가 응답하면 된다 (`server.py`가 켜져 있어야 함).

### APK 만들기 (frontend 폴더)

```powershell
npm run build
npx cap sync android
cd android
./gradlew assembleUserDebug        # 개발자 앱도 필요하면 assembleDevDebug
```

결과: `frontend/android/app/build/outputs/apk/user/debug/app-user-debug.apk` → 카톡·드라이브로 전달한다.
서버 주소가 그대로면, 앱 코드를 고쳤을 때만 다시 빌드해 보낸다.

앱의 서버 요청 형식이 바뀌면(예: PR #53의 `capture.collectedPda`), 새 APK를 전달하기 전에 새 코드로 백엔드를 재시작한다. 이전 백엔드는 알 수 없는 필드가 포함된 `/finish` 요청 전체를 `422`로 거절해 해당 통화 기록이 유실된다.

### 팀원이 테스트하는 동안

| 구성 | 실행 |
| --- | --- |
| 백엔드 | `backend`에서 `.\.venv\Scripts\python.exe server.py` |
| Funnel | `--bg`로 켰으면 PC를 켜 둔 동안 유지된다. 상태 확인: `tailscale.exe funnel status` |

## 주의

- **팀원이 통화하는 동안 내 PC에서 백엔드와 Funnel을 켜 둔다.** my-agent는 LiveKit Cloud에서 실행된다.
- **주소를 아는 사람은 누구나 내 서버로 통화를 걸 수 있고, 비용은 설정된 LiveKit·모델 계정에 청구된다.** 주소는 팀 안에서만 공유하고, 테스트하지 않을 때는 끈다.
  ```powershell
  & "C:\Program Files\Tailscale\tailscale.exe" funnel --https=443 off
  ```
- 주소에 PC 이름이 들어간다. 바꾸려면 Tailscale 관리 화면(Machines)에서 이름을 바꾼다. 바꾸면 `.env.production`을 고치고 APK를 다시 만든다.
- 서버의 출처 허용 목록(`ALLOWED_ORIGINS`)은 바꿀 필요 없다. 앱의 출처(`https://localhost`)가 이미 들어 있다.
- 서버는 PC 한 대에서 도는 시연용이다. 실제 배포라면 서버를 클라우드에 올리고 로그인·요청 제한을 붙인다 ([python-server.md](python-server.md)).
