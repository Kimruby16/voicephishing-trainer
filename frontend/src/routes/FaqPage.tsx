import { useNavigate } from 'react-router'
import BackButton from '../components/ui/BackButton.tsx'
import PageHeader from '../components/ui/PageHeader.tsx'
import page from './TabPage.module.scss'
import styles from './FaqPage.module.scss'

const faqs = [
  { q: '실제로 돈이 빠져나가나요?', a: '실제 돈은 이동하지 않아요.' },
  { q: '진짜 기관에서 연락이 오나요?', a: '실제 문자나 기관의 연락이 아니에요.' },
  { q: '훈련 중간에 그만둘 수 있나요?', a: '원하면 언제든 훈련을 끝낼 수 있어요.' },
  { q: '개인정보를 말해야 하나요?', a: '개인정보나 계좌번호는 말하지 않아도 돼요.' },
]

function FaqPage() {
  const navigate = useNavigate()

  return (
    <div className={styles.faq}>
      <div className={styles.bar}>
        <BackButton onClick={() => navigate('/help')} />
      </div>
      <div className={styles.scroll}>
        <div className={`${page.page} ${styles.page}`}>
          <PageHeader title="자주 묻는 질문" />
          <div className={`${page.list} ${styles.list}`}>
            {faqs.map((faq) => (
              <div key={faq.q} className={styles.item}>
                <p className={styles.question}>
                  <span>Q</span>
                  {faq.q}
                </p>
                <p className={styles.answer}>{faq.a}</p>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

export default FaqPage
