import { Navigate, Outlet } from 'react-router'
import BottomNav from '../components/ui/BottomNav.tsx'
import { loadTutorialDone } from '../lib/settingsStorage.ts'
import page from './TabPage.module.scss'
import styles from './TabLayout.module.scss'

// 하단 탭이 보이는 화면(홈·오답노트·예방수칙·도움말)의 공통 레이아웃
// 튜토리얼을 아직 안 끝냈으면 튜토리얼부터 보여준다.
function TabLayout() {
  if (!loadTutorialDone()) return <Navigate to="/tutorial" replace />

  return (
    <>
      <div className={page.statusCover} />
      <main className={styles.main}>
        <Outlet />
      </main>
      <BottomNav />
    </>
  )
}

export default TabLayout
