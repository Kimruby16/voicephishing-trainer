import { NavLink } from 'react-router'
import { isNative } from '../../lib/native.ts'
import styles from './BottomNav.module.scss'

const tabs = [
  { to: '/', label: '홈', icon: '/assets/icons/nav-home.svg' },
  { to: '/wrong-notes', label: '오답노트', icon: '/assets/icons/nav-wrong-note.svg' },
  { to: '/prevention', label: '예방수칙', icon: '/assets/icons/nav-prevention.svg' },
  { to: '/settings', label: '설정', icon: '/assets/icons/nav-settings.svg' },
]

function BottomNav() {
  return (
    <nav className={isNative ? `${styles.bottomNav} ${styles.native}` : styles.bottomNav}>
      {tabs.map((tab) => (
        <NavLink
          key={tab.to}
          to={tab.to}
          end={tab.to === '/'}
          className={({ isActive }) => (isActive ? `${styles.tab} ${styles.active}` : styles.tab)}
        >
          <img className={styles.icon} src={tab.icon} alt="" />
          {tab.label}
        </NavLink>
      ))}
    </nav>
  )
}

export default BottomNav
