import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import BackButton from '../components/ui/BackButton.tsx'
import PageHeader from '../components/ui/PageHeader.tsx'
import Button from '../components/ui/Button.tsx'
import {
  hasMicrophone,
  hasNotification,
  needsFullScreenSetting,
  openAppSettings,
  openFullScreenIntentSettings,
} from '../lib/permissions.ts'
import page from './TabPage.module.scss'
import faq from './FaqPage.module.scss'
import settings from './SettingsPage.module.scss'
import modal from './TrainingPage.module.scss'
import listItem from '../components/ui/ListItem.module.scss'
import styles from './SettingsPermissionsPage.module.scss'

const permissions = [
  {
    key: 'microphone',
    icon: '/assets/icons/settings-microphone.svg',
    title: '마이크',
    sub: '훈련 전화에서 대답할 때',
    check: hasMicrophone,
    open: openAppSettings,
  },
  {
    key: 'notification',
    icon: '/assets/icons/settings-notification.svg',
    title: '알림',
    sub: '훈련 전화가 올 때',
    check: hasNotification,
    open: openAppSettings,
  },
  {
    key: 'fullScreen',
    icon: '/assets/icons/settings-full-screen.svg',
    title: '전체 화면 알림',
    sub: '잠금화면에 전화 화면 띄우기',
    check: async () => !(await needsFullScreenSetting()),
    open: openFullScreenIntentSettings,
  },
]

// 설정 > 권한 확인. 꺼진 권한만 설정으로 이동 버튼을 보여준다.
function SettingsPermissionsPage() {
  const navigate = useNavigate()
  const [granted, setGranted] = useState<boolean[] | null>(null)

  useEffect(() => {
    const refresh = () => {
      void Promise.all(permissions.map((permission) => permission.check())).then(setGranted)
    }
    refresh()
    // 앱 설정에서 켜고 돌아오면 다시 확인한다.
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') refresh()
    }
    document.addEventListener('visibilitychange', handleVisibility)
    return () => document.removeEventListener('visibilitychange', handleVisibility)
  }, [])

  return (
    <div className={faq.faq}>
      <div className={page.statusCover} />
      <div className={faq.back}>
        <BackButton onClick={() => navigate('/settings')} />
      </div>
      <div className={`${page.page} ${faq.page}`}>
        <PageHeader title="권한 확인" sub="모두 켜져 있어야 훈련 전화가 잘 와요" />
        <div className={page.list}>
          {granted &&
            permissions.map((permission, index) => {
              const on = granted[index]
              const row = (
                <>
                  <span className={settings.icon}>
                    <img src={permission.icon} alt="" />
                  </span>
                  <div className={listItem.body}>
                    <span className={page.itemTitle}>{permission.title}</span>
                    <span className={page.itemSub}>{permission.sub}</span>
                  </div>
                  <span className={on ? styles.on : styles.off}>{on ? '켜짐' : '꺼짐'}</span>
                </>
              )
              return on ? (
                <div key={permission.key} className={listItem.item}>
                  {row}
                </div>
              ) : (
                <div key={permission.key} className={styles.offCard}>
                  <div className={styles.offRow}>{row}</div>
                  <Button
                    size="medium"
                    className={modal.permissionButtonPrimary}
                    onClick={() => void permission.open()}
                  >
                    설정으로 이동
                  </Button>
                </div>
              )
            })}
        </div>
      </div>
    </div>
  )
}

export default SettingsPermissionsPage
