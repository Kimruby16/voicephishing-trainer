import Button from '../ui/Button.tsx'
import RedFlagCard from './RedFlagCard.tsx'
import type { Scenario, TrainingResult } from '../../types/training.ts'
import styles from './TrainingResultView.module.scss'

type TrainingResultViewProps = {
  scenario: Scenario
  result: TrainingResult
  // 없으면 아래 버튼을 보여주지 않는다.
  onNext?: () => void
}

function TrainingResultView({ scenario, result, onNext }: TrainingResultViewProps) {
  const total = scenario.redFlags.length
  const foundCount = result.foundRedFlags.length
  const missed = scenario.redFlags.filter((flag) => result.missedRedFlags.includes(flag.id))
  const found = scenario.redFlags.filter((flag) => result.foundRedFlags.includes(flag.id))

  return (
    <div className={styles.result}>
      <div className={styles.header}>
        <p className={styles.scoreLabel}>이번 훈련 점수</p>
        <h1 className={styles.score}>
          <em>{result.score}</em>점
        </h1>
        <p className={styles.foundCount}>
          수상한 말 {total}개 중 <em>{foundCount}개</em>를 찾았어요
        </p>
        <div className={styles.scoreChecks}>
          {scenario.redFlags.map((flag, index) => (
            <span key={flag.id} className={index < foundCount ? `${styles.scoreCheck} ${styles.filled}` : styles.scoreCheck}>
              {index < foundCount && <img src="/assets/icons/safety-check.svg" alt="" />}
            </span>
          ))}
        </div>
      </div>

      <div className={styles.divider} />

      {missed.length > 0 && (
        <section className={styles.missed}>
          <h2 className={`${styles.sectionTitle} ${styles.missedTitle}`}>
            <img src="/assets/icons/result-alert.svg" alt="" />
            놓친 말 {missed.length}개
          </h2>
          {missed.map((flag, index) => (
            <RedFlagCard key={flag.id} redFlag={flag} variant="missed" defaultOpen={index === 0} />
          ))}
        </section>
      )}

      {found.length > 0 && (
        <section className={styles.found}>
          <h2 className={styles.sectionTitle}>
            <img src="/assets/icons/result-ok.svg" alt="" />
            찾은 말 {found.length}개
          </h2>
          {found.map((flag) => (
            <RedFlagCard key={flag.id} redFlag={flag} variant="found" />
          ))}
        </section>
      )}

      {onNext && (
        <div className={styles.cta}>
          <Button onClick={onNext}>다음</Button>
        </div>
      )}
    </div>
  )
}

export default TrainingResultView
