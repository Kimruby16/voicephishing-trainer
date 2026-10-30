import { useState } from 'react'
import PageHeader from '../components/ui/PageHeader.tsx'
import ListItem from '../components/ui/ListItem.tsx'
import { loadResults } from '../lib/resultStorage.ts'
import page from './TabPage.module.scss'
import styles from './WrongNotesPage.module.scss'

const formatDate = (iso: string) => {
  const date = new Date(iso)
  return `${date.getMonth() + 1}월 ${date.getDate()}일`
}

function WrongNotesPage() {
  const [results] = useState(loadResults)

  return (
    <div className={page.page}>
      <PageHeader title="오답 노트" sub={`지금까지 ${results.length}번 훈련했어요`} />
      <div className={page.list}>
        {results.map((result, index) => {
          const found = result.foundRedFlags.length
          const total = found + result.missedRedFlags.length
          return (
            <ListItem
              key={result.id}
              to={`/wrong-notes/${result.id}`}
              leading={
                <img
                  className={styles.thumbnail}
                  src={found === 0 ? '/assets/images/money-bag-lost.png' : '/assets/images/money-bag.png'}
                  alt=""
                />
              }
            >
              <span className={page.itemSub}>
                {results.length - index}회차 · {formatDate(result.endedAt)}
              </span>
              <span className={page.itemTitle}>
                {total}개 중 <em>{found}개</em> 찾았어요
              </span>
            </ListItem>
          )
        })}
      </div>
    </div>
  )
}

export default WrongNotesPage
