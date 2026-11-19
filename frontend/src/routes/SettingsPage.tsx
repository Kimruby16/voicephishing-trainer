import PageHeader from '../components/ui/PageHeader.tsx'
import ListItem from '../components/ui/ListItem.tsx'
import page from './TabPage.module.scss'
import styles from './SettingsPage.module.scss'

const items = [
  { to: '/tutorial?replay=1', icon: '/assets/icons/help-replay.svg', title: '튜토리얼 다시 보기', sub: '소리 버튼 누르는 법' },
  { to: '/settings/faq', icon: '/assets/icons/help-faq.svg', title: '자주 묻는 질문', sub: '훈련이 안전한지 궁금할 때' },
]

function SettingsPage() {
  return (
    <div className={page.page}>
      <PageHeader title="설정" sub="내 정보와 훈련 설정, 사용법을 볼 수 있어요" />
      <div className={page.list}>
        {items.map((item) => (
          <ListItem
            key={item.to}
            to={item.to}
            leading={
              <span className={styles.icon}>
                <img src={item.icon} alt="" />
              </span>
            }
          >
            <span className={page.itemTitle}>{item.title}</span>
            <span className={page.itemSub}>{item.sub}</span>
          </ListItem>
        ))}
      </div>
    </div>
  )
}

export default SettingsPage
