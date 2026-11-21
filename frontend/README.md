# Frontend

보이스피싱 모의훈련 웹앱의 프론트엔드입니다.

- Vite + React + TypeScript
- React Router
- SCSS + CSS Modules
- 훈련 통화와 결과 화면은 백엔드에 연결됩니다 (LiveKit 실시간 통화와 서버 평가, `src/lib/api.ts`). 오답노트 초기 3회차와 개발자 평가 화면은 아직 Mock 데이터입니다.
- 훈련 통화를 하려면 백엔드 API(`server.py`)와 에이전트(`agent.py dev`)가 켜져 있어야 합니다: [docs/training-evaluation.md](../docs/training-evaluation.md)
- API 주소 기본값은 `http://127.0.0.1:3001`입니다. 바꾸려면 `frontend/.env.local`에 `VITE_API_URL`을 넣습니다.

## 실행

```bash
npm install
npm run dev      # 개발 서버 (http://localhost:5173)
npm run build    # 타입 검사 + 빌드
```

안드로이드 앱(사용자 앱 / 개발자 앱) 빌드와 실행: [docs/android-app.md](../docs/android-app.md)
