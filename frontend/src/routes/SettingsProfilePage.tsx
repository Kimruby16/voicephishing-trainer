import { useState } from 'react'
import { useNavigate } from 'react-router'
import BackButton from '../components/ui/BackButton.tsx'
import PageHeader from '../components/ui/PageHeader.tsx'
import Button from '../components/ui/Button.tsx'
import ConsentSheet from '../components/training/ConsentSheet.tsx'
import { formatBirth } from '../lib/birth.ts'
import { loadProfile, loadProfileConsent, saveProfile, saveProfileConsent } from '../lib/settingsStorage.ts'
import page from './TabPage.module.scss'
import faq from './FaqPage.module.scss'
import tutorial from './TutorialPage.module.scss'
import styles from './SettingsProfilePage.module.scss'

// 설정 > 이름·생년월일. 동의하지 않은 사람은 튜토리얼처럼 입력칸을 누르면 동의서부터 보여준다.
function SettingsProfilePage() {
  const navigate = useNavigate()
  const saved = loadProfile()
  const [agreed, setAgreed] = useState(loadProfileConsent)
  const [consentOpen, setConsentOpen] = useState(false)
  const [name, setName] = useState(saved?.name ?? '')
  const [birth, setBirth] = useState(saved?.birth ?? '')

  const agree = () => {
    saveProfileConsent()
    setAgreed(true)
    setConsentOpen(false)
  }

  const canSave = agreed && name.trim() !== '' && birth.length === 10

  const save = () => {
    saveProfile({ name: name.trim(), birth })
    navigate('/settings')
  }

  return (
    <div className={styles.profilePage}>
      <div className={page.statusCover} />
      <div className={faq.back}>
        <BackButton onClick={() => navigate('/settings')} />
      </div>

      <div className={`${page.page} ${styles.content}`}>
        <PageHeader title="내 정보" sub="더 실감 나는 훈련 전화에 쓰여요" />

        <div className={styles.fields}>
          {!agreed && (
            <button type="button" className={tutorial.consentRow} onClick={() => setConsentOpen(true)}>
              <span className={tutorial.emptyCheck} />
              <span className={tutorial.consentText}>[선택] 개인정보 수집·이용 동의</span>
              <span className={tutorial.consentRead}>읽기</span>
            </button>
          )}

          <label className={tutorial.field}>
            <span className={tutorial.fieldLabel}>이름</span>
            {agreed ? (
              <input
                className={tutorial.input}
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="예: 홍길동"
                autoComplete="name"
              />
            ) : (
              <button type="button" className={tutorial.lockedInput} onClick={() => setConsentOpen(true)}>
                예: 홍길동
              </button>
            )}
          </label>

          <label className={tutorial.field}>
            <span className={tutorial.fieldLabel}>생년월일</span>
            {agreed ? (
              <input
                className={tutorial.input}
                value={birth}
                onChange={(event) => setBirth(formatBirth(event.target.value))}
                placeholder="예: 1965.03.12"
                inputMode="numeric"
                autoComplete="bday"
              />
            ) : (
              <button type="button" className={tutorial.lockedInput} onClick={() => setConsentOpen(true)}>
                예: 1965.03.12
              </button>
            )}
          </label>
        </div>
      </div>

      <div className={styles.footer}>
        <Button disabled={!canSave} onClick={save}>
          저장하기
        </Button>
      </div>

      {consentOpen && <ConsentSheet onAgree={agree} onClose={() => setConsentOpen(false)} />}
    </div>
  )
}

export default SettingsProfilePage
