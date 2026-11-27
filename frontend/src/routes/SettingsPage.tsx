import { useEffect, useState } from 'react'
import PageHeader from '../components/ui/PageHeader.tsx'
import ListItem from '../components/ui/ListItem.tsx'
import Modal from '../components/ui/Modal.tsx'
import Button from '../components/ui/Button.tsx'
import ConsentSheet from '../components/training/ConsentSheet.tsx'
import {
  clearProfile,
  loadProfile,
  loadProfileConsent,
  loadRandomCall,
  saveRandomCall,
} from '../lib/settingsStorage.ts'
import { requestNotificationPermission } from '../lib/notification.ts'
import { syncCallSchedule } from '../lib/callSchedule.ts'
import { countOffPermissions } from '../lib/permissions.ts'
import page from './TabPage.module.scss'
import home from './HomePage.module.scss'
import modal from './TrainingPage.module.scss'
import styles from './SettingsPage.module.scss'

const guideItems = [
  { to: '/tutorial?replay=1', icon: '/assets/icons/help-replay.svg', title: '튜토리얼 다시 보기', sub: '소리 버튼 누르는 법' },
  { to: '/settings/faq', icon: '/assets/icons/help-faq.svg', title: '자주 묻는 질문', sub: '훈련이 안전한지 궁금할 때' },
]

function ItemIcon({ src }: { src: string }) {
  return (
    <span className={styles.icon}>
      <img src={src} alt="" />
    </span>
  )
}

function SettingsPage() {
  const [randomCall, setRandomCall] = useState(loadRandomCall)
  const [consented, setConsented] = useState(loadProfileConsent)
  const profile = consented ? loadProfile() : null
  const [consentOpen, setConsentOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [offPermissions, setOffPermissions] = useState<number | null>(null)

  useEffect(() => {
    void countOffPermissions().then(setOffPermissions)
  }, [])

  const deleteProfile = () => {
    clearProfile()
    setConsented(false)
    setDeleteOpen(false)
  }

  // 홈 화면 스위치와 같은 동작: 저장만 하면 전화가 예약되지 않는다.
  const toggleRandomCall = () => {
    // 다른 탭에 있을 때 전화를 알리려면 알림 권한이 필요하다.
    if (!randomCall) requestNotificationPermission()
    saveRandomCall(!randomCall)
    setRandomCall(!randomCall)
    // 앱: 켜면 다음 전화 시각을 예약하고, 끄면 취소한다.
    syncCallSchedule()
  }

  return (
    <div className={page.page}>
      <PageHeader title="설정" sub="내 정보와 훈련 설정, 사용법을 볼 수 있어요" />

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>사용법</h2>
        <div className={page.list}>
          {guideItems.map((item) => (
            <ListItem key={item.to} to={item.to} leading={<ItemIcon src={item.icon} />}>
              <span className={page.itemTitle}>{item.title}</span>
              <span className={page.itemSub}>{item.sub}</span>
            </ListItem>
          ))}
        </div>
      </section>

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>내 정보</h2>
        <div className={page.list}>
          <ListItem to="/settings/profile" leading={<ItemIcon src="/assets/icons/settings-profile.svg" />}>
            <span className={page.itemTitle}>이름·생년월일</span>
            <span className={page.itemSub}>
              {profile ? `${profile.name} · ${profile.birth}` : '아직 입력하지 않았어요'}
            </span>
          </ListItem>
          {consented && (
            <ListItem onClick={() => setConsentOpen(true)} leading={<ItemIcon src="/assets/icons/settings-consent.svg" />}>
              <span className={page.itemTitle}>동의 내용 다시 보기</span>
              <span className={page.itemSub}>개인정보 수집·이용 동의</span>
            </ListItem>
          )}
          {/* 이전 동의서(v1)로 저장한 정보는 다시 동의하지 않아도 지울 수 있어야 한다. */}
          {(consented || loadProfile() !== null) && (
            <ListItem onClick={() => setDeleteOpen(true)} leading={<ItemIcon src="/assets/icons/settings-delete.svg" />}>
              <span className={page.itemTitle}>내 정보 지우기</span>
              <span className={page.itemSub}>맞춤 훈련을 그만할 때</span>
            </ListItem>
          )}
        </div>
      </section>

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>훈련 전화</h2>
        <div className={page.list}>
          <ListItem
            onClick={toggleRandomCall}
            leading={<ItemIcon src="/assets/icons/settings-call.svg" />}
            trailing={<span className={randomCall ? `${home.switch} ${home.on}` : home.switch} />}
          >
            <span className={page.itemTitle}>아무때나 전화오기</span>
            <span className={page.itemSub}>{randomCall ? '켜져 있어요' : '꺼져 있어요'}</span>
          </ListItem>
          <ListItem to="/settings/permissions" leading={<ItemIcon src="/assets/icons/settings-permission.svg" />}>
            <span className={page.itemTitle}>권한 확인하기</span>
            <span className={page.itemSub}>
              {offPermissions ? `${offPermissions}개가 꺼져 있어요` : '마이크 · 알림 · 전체 화면'}
            </span>
          </ListItem>
        </div>
      </section>

      {consentOpen && <ConsentSheet onClose={() => setConsentOpen(false)} />}

      {deleteOpen && (
        <Modal
          title={
            <>
              내 정보를 <em>지울까요?</em>
            </>
          }
          description="이름·생년월일, 통화에서 알아낸 정보와 동의 기록이 지워져요"
          actions={
            <>
              <Button
                variant="secondary"
                size="medium"
                className={modal.permissionButton}
                onClick={() => setDeleteOpen(false)}
              >
                취소
              </Button>
              <Button
                size="medium"
                className={`${modal.permissionButton} ${modal.permissionButtonPrimary}`}
                onClick={deleteProfile}
              >
                지우기
              </Button>
            </>
          }
        />
      )}
    </div>
  )
}

export default SettingsPage
