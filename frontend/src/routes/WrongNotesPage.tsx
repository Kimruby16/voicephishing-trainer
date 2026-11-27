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
          const found = result.redFlags.filter((flag) => flag.found).length
          const total = result.redFlags.length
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
              <span className={styles.round}>
                {results.length - index}회차 · {formatDate(result.endedAt)}
              </span>
              <span className={page.itemTitle}>
                {result.status === 'scored' || result.status === 'no_behavior_targets' ? (
                  <>
                    {total}개 중 <em>{found}개</em> 찾았어요
                  </>
                ) : result.status === 'no_targets' ? (
                  '수상한 말이 없었어요'
                ) : (
                  '평가하지 못했어요'
                )}
              </span>
            </ListItem>
          )
        })}
      </div>
    </div>
  )
}

export default WrongNotesPage
