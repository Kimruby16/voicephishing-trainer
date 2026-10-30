import { Outlet } from 'react-router'
import BottomNav from '../components/ui/BottomNav.tsx'
import styles from './TabLayout.module.scss'

// 하단 탭이 보이는 화면(홈·오답노트·예방수칙·도움말)의 공통 레이아웃
function TabLayout() {
  return (
    <>
      <main className={styles.main}>
        <Outlet />
      </main>
      <BottomNav />
    </>
  )
}

export default TabLayout
