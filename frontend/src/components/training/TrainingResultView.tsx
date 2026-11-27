import Button from '../ui/Button.tsx'
import RedFlagCard from './RedFlagCard.tsx'
import { rfGuides } from '../../lib/rfRules.ts'
import type { ResultRedFlag, TrainingResult } from '../../types/training.ts'
import styles from './TrainingResultView.module.scss'

type TrainingResultViewProps = {
  result: TrainingResult
  // 없으면 아래 버튼을 보여주지 않는다.
  onNext?: () => void
  // 일시 오류로 평가하지 못했을 때만 넘긴다. 있으면 "다시 평가하기" 버튼을 보여준다.
  onRetry?: () => void
}

const toCard = (flag: ResultRedFlag) => ({ ...rfGuides[flag.rfCode], quote: flag.quote })

function TrainingResultView({ result, onNext, onRetry }: TrainingResultViewProps) {
  const total = result.redFlags.length
  const missed = result.redFlags.filter((flag) => !flag.found)
  const found = result.redFlags.filter((flag) => flag.found)

  return (
    <div className={styles.result}>
      <div className={styles.header}>
        {result.status === 'scored' && (
          <>
            <p className={styles.scoreLabel}>이번 훈련 점수</p>
            <h1 className={styles.score}>
              <em>{Math.round(result.score ?? 0)}</em>점
            </h1>
            <p className={styles.foundCount}>
              수상한 말 {total}개 중 <em>{found.length}개</em>를 찾았어요
            </p>
            <div className={styles.scoreChecks}>
              {result.redFlags.map((flag, index) => (
                <span
                  key={flag.eventId}
                  className={index < found.length ? `${styles.scoreCheck} ${styles.filled}` : styles.scoreCheck}
                >
                  {index < found.length && <img src="/assets/icons/safety-check.svg" alt="" />}
                </span>
              ))}
            </div>
          </>
        )}
        {result.status === 'no_targets' && (
          <>
            <h1 className={styles.notice}>
              이번 통화에는
              <br />
              <em>수상한 말이 없었어요</em>
            </h1>
            <p className={styles.noticeSub}>
              {result.responseBehaviorCounts?.total === 0 ? '탐지·대응행동·총점 미산정' : '탐지 점수와 총점 미산정'}
            </p>
          </>
        )}
        {result.status === 'no_behavior_targets' && (
          <>
            <h1 className={styles.notice}>이번 통화에는 <em>위험한 요구가 없었어요</em></h1>
            <p className={styles.noticeSub}>대응행동과 총점 미산정</p>
            <p className={styles.noticeSub}>수상한 말 찾기 {result.detectionScore} / 40점</p>
          </>
        )}
        {result.status === 'unavailable' && (
          <>
            <h1 className={styles.notice}>
              이번 통화는
              <br />
              <em>평가하지 못했어요</em>
            </h1>
            <p className={styles.noticeSub}>
              {onRetry ? '잠시 문제가 생겼어요. 다시 평가해 볼 수 있어요' : '통화 기록에 문제가 있어 점수를 매기지 못했어요'}
            </p>
          </>
        )}
        {result.responseBehaviorScore != null && (
          <p className={styles.noticeSub}>
            대응행동 {result.responseBehaviorScore} / 60점
            {result.responseBehaviorCounts && ` · ${result.responseBehaviorCounts.total}개 중 ${result.responseBehaviorCounts.successful}개 안전 대응`}
          </p>
        )}
      </div>

      {total > 0 && <div className={styles.divider} />}

      {missed.length > 0 && (
        <section className={styles.missed}>
          <h2 className={`${styles.sectionTitle} ${styles.missedTitle}`}>
            <img src="/assets/icons/result-alert.svg" alt="" />
            놓친 말 {missed.length}개
          </h2>
          {missed.map((flag, index) => (
            <RedFlagCard key={flag.eventId} redFlag={toCard(flag)} variant="missed" defaultOpen={index === 0} />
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
            <RedFlagCard key={flag.eventId} redFlag={toCard(flag)} variant="found" />
          ))}
        </section>
      )}

      {(onRetry || onNext) && (
        <div className={styles.cta}>
          {onRetry && (
            <Button variant="secondary" onClick={onRetry}>
              다시 평가하기
            </Button>
          )}
          {onNext && <Button onClick={onNext}>다음</Button>}
        </div>
      )}
    </div>
  )
}

export default TrainingResultView
