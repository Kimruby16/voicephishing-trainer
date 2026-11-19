import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router/dom'
import 'pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css'
import './styles/global.scss'
import { initDevMode } from './lib/devMode.ts'
import { router } from './routes/router.tsx'

// 개발자 앱인지 먼저 확인하고 그린다 (네이티브 호출 한 번)
await initDevMode()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)
