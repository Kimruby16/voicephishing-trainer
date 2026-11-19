import { rfNames } from '../../lib/rfRules.ts'
import type { EvaluationStatus, RecognitionEvent, ScoreStatus, TrainingRecord } from '../../types/record.ts'
import styles from './SummaryTab.module.scss'

const pad = (value: number) => String(value).padStart(2, '0')

// 통화 시작 기준 ms → 0:05
const formatMs = (ms: number) => {
  const seconds = Math.floor(ms / 1000)
  return `${Math.floor(seconds / 60)}:${pad(seconds % 60)}`
}

const formatScore = (score: number) => score.toFixed(1)

// 세부 점수 한 줄의 상태 문구. 정상 0점과 미산정을 구분한다.
const scoreState = (status: EvaluationStatus, scoreStatus: ScoreStatus | null) => {
  if (status === 'not_started' || status === 'processing') return '평가 중'
  if (status !== 'complete' || scoreStatus === 'unavailable') return '평가 불가'
  if (scoreStatus === 'no_targets') return '평가 대상 없음'
  if (scoreStatus === 'pending') return '평가 중'
  return '완료'
}

const sourceLabels = { button: '버튼', speech: '음성' }
const kindLabels = { suspicion: '의심', verification: '확인', refusal: '거절' }
const outcomeLabels = { found: '발견', duplicate: '중복', false_positive: '오탐' }
const excludedLabels = { condition_not_met: '조건 미충족', no_response: '응답 없음' }

const describeEvent = (event: RecognitionEvent) =>
  `${sourceLabels[event.source]} ${formatMs(event.atMs)}${event.kind ? ` · ${kindLabels[event.kind]}` : ''}`

type Props = {
  record: TrainingRecord
  // 의심 구간의 "대화 로그에서 보기"를 누르면 그 발언 번호로 호출
  onSelectSeq: (seq: number) => void
}

// 개발자 평가 화면의 요약 탭. 서버가 준 점수와 판정을 그대로 보여준다.
function SummaryTab({ record, onSelectSeq }: Props) {
  const evaluation = record.evaluation

  if (!evaluation || evaluation.status === 'not_started' || evaluation.status === 'processing') {
    return <p className={styles.notice}>평가 중이에요. 잠시 후 다시 확인해 주세요.</p>
  }

  if (evaluation.status !== 'complete') {
    return (
      <p className={styles.notice}>
        평가 불가 ({evaluation.code ?? evaluation.status})
        <br />
        자세한 내용은 진단 탭에서 확인하세요.
      </p>
    )
  }

  const behavior = evaluation.responseBehavior
  const suspicion = behavior?.suspicionExpression
  const refusal = behavior?.refusalEvaluation
  const rfEvent = (eventId: string) => record.redFlagEvents.find((event) => event.eventId === eventId)
  const recognition = (eventId: string) => evaluation.recognitionEvents.find((event) => event.eventId === eventId)
  const turnText = (seq: number) => record.turns.find((turn) => turn.seq === seq)?.text ?? ''
  const falsePositives = evaluation.recognitionEvents.filter((event) => event.outcome === 'false_positive')

  const scoreRows = [
    {
      label: '레드플래그 탐지',
      score: evaluation.score,
      maxScore: evaluation.maxScore,
      state: scoreState(evaluation.status, evaluation.scoreStatus),
    },
    {
      label: '사기 의심 표현',
      score: suspicion?.score ?? null,
      maxScore: suspicion?.maxScore ?? null,
      state: suspicion ? scoreState(suspicion.status, suspicion.status === 'complete' ? 'scored' : null) : '평가 불가',
    },
    {
      label: '위험 요구 거절',
      score: refusal?.score ?? null,
      maxScore: refusal?.maxScore ?? null,
      state: refusal ? scoreState(refusal.status, refusal.scoreStatus) : '평가 불가',
    },
  ]

  return (
    <div className={styles.summary}>
      <section className={styles.total}>
        <p className={styles.label}>사용자 총점</p>
        {evaluation.totalScore !== null ? (
          <p className={styles.totalScore}>
            {formatScore(evaluation.totalScore)}
            <span className={styles.max}> / 100</span>
          </p>
        ) : (
          <p className={styles.totalNone}>
            총점 미산정 · {evaluation.scoreStatus === 'no_targets' ? '평가 대상 없음' : '평가 불가'}
          </p>
        )}
        <ul className={styles.scoreRows}>
          {scoreRows.map((row) => (
            <li key={row.label} className={styles.scoreRow}>
              <span>{row.label}</span>
              <span className={styles.scoreValue}>
                {row.score !== null ? formatScore(row.score) : '–'} / {row.maxScore ?? '–'}
                <span className={row.state === '평가 불가' ? `${styles.state} ${styles.stateWarn}` : styles.state}>
                  {row.state}
                </span>
              </span>
            </li>
          ))}
        </ul>
      </section>

      <ul className={styles.chips}>
        <li className={`${styles.chip} ${styles.found}`}>발견 {evaluation.foundSegments ?? 0}</li>
        <li className={`${styles.chip} ${styles.missed}`}>놓침 {evaluation.missedSeqs.length}</li>
        <li className={`${styles.chip} ${styles.falsePositive}`}>오탐 {evaluation.falsePositiveCount ?? 0}</li>
      </ul>

      <section className={styles.section}>
        <h2 className={styles.heading}>의심 구간 {evaluation.segments.length}개</h2>
        {evaluation.segments.length === 0 && <p className={styles.empty}>모델이 찾은 수상한 말이 없어요.</p>}
        {evaluation.segments.map((segment) => (
          <article key={segment.countAtSeq} className={styles.card}>
            <div className={styles.cardHead}>
              <span className={styles.seq}>발언 #{segment.countAtSeq}</span>
              <span className={segment.found ? `${styles.badge} ${styles.found}` : `${styles.badge} ${styles.missed}`}>
                {segment.found ? '발견' : '놓침'}
              </span>
            </div>
            <p className={styles.quote}>"{turnText(segment.countAtSeq)}"</p>
            <ul className={styles.rfList}>
              {segment.rfEventIds.map((eventId) => {
                const rfCode = rfEvent(eventId)?.rfCode ?? eventId
                return (
                  <li key={eventId}>
                    <span className={styles.rfCode}>{rfCode}</span> {rfNames[rfCode] ?? ''}
                  </li>
                )
              })}
            </ul>
            <dl className={styles.facts}>
              <dt>인정 구간</dt>
              <dd>
                {segment.recognitionWindows.map((window, index) => (
                  <span key={window.seq} className={styles.line}>
                    {formatMs(window.startMs)} ~ {formatMs(window.recognitionEndMs)} (발언 #{window.seq}
                    {index > 0 ? ' · 반복' : ''})
                  </span>
                ))}
              </dd>
              <dt>알아챈 방식</dt>
              <dd>
                {segment.recognitionEventIds.length === 0
                  ? '없음'
                  : segment.recognitionEventIds.map((eventId) => {
                      const event = recognition(eventId)
                      return (
                        <span key={eventId} className={styles.line}>
                          {event ? `${describeEvent(event)} (${outcomeLabels[event.outcome]})` : eventId}
                        </span>
                      )
                    })}
              </dd>
            </dl>
            <button type="button" className={styles.link} onClick={() => onSelectSeq(segment.countAtSeq)}>
              대화 로그에서 보기 ›
            </button>
          </article>
        ))}
      </section>

      <section className={styles.section}>
        <h2 className={styles.heading}>오탐 입력 {falsePositives.length}개</h2>
        {falsePositives.length === 0 && <p className={styles.empty}>인정 구간 밖에서 누르거나 말한 입력이 없어요.</p>}
        {falsePositives.length > 0 && (
          <ul className={styles.card}>
            {falsePositives.map((event) => (
              <li key={event.eventId} className={styles.line}>
                {describeEvent(event)}
                {event.quote && <span className={styles.subQuote}> "{event.quote}"</span>}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className={styles.section}>
        <h2 className={styles.heading}>위험 요구 거절</h2>
        {!refusal || refusal.status !== 'complete' ? (
          <p className={styles.empty}>평가 불가 · {refusal?.error ?? behavior?.error ?? '대응행동 평가 결과가 없어요.'}</p>
        ) : (
          <>
            {refusal.items.length === 0 && refusal.excludedItems.length === 0 && (
              <p className={styles.empty}>거절을 평가할 위험 요구가 없어요.</p>
            )}
            {refusal.items.map((item) => (
              <article key={item.callerSeq} className={styles.card}>
                <div className={styles.cardHead}>
                  <span className={styles.seq}>발언 #{item.callerSeq}</span>
                  <span
                    className={item.decision === 'success' ? `${styles.badge} ${styles.found}` : `${styles.badge} ${styles.missed}`}
                  >
                    {item.decision === 'success' ? '성공' : '실패'}
                  </span>
                </div>
                <p className={styles.quote}>"{turnText(item.callerSeq)}"</p>
                <dl className={styles.facts}>
                  <dt>요구</dt>
                  <dd>
                    {item.requiredActions.map((request) => (
                      <span key={request.requestIndex} className={styles.line}>
                        <span className={styles.rfCode}>
                          {request.rfCode} → {request.raCode}
                        </span>{' '}
                        {request.action}
                      </span>
                    ))}
                  </dd>
                  <dt>첫 답변</dt>
                  <dd>{item.evidence.length > 0 ? item.evidence.map((evidence) => `"${evidence.quote}"`).join(' ') : '없음'}</dd>
                  <dt>판단 이유</dt>
                  <dd>{item.reason}</dd>
                </dl>
              </article>
            ))}
            {refusal.excludedItems.map((item) => (
              <article key={item.callerSeq} className={styles.card}>
                <div className={styles.cardHead}>
                  <span className={styles.seq}>발언 #{item.callerSeq}</span>
                  <span className={styles.badge}>평가 제외 · {excludedLabels[item.reasonCode]}</span>
                </div>
                <p className={styles.quote}>"{item.quote}"</p>
                <p className={styles.reason}>{item.reason}</p>
              </article>
            ))}
          </>
        )}
      </section>

      <section className={styles.section}>
        <h2 className={styles.heading}>사기 의심 표현</h2>
        {!suspicion || suspicion.status !== 'complete' ? (
          <p className={styles.empty}>평가 불가 · {suspicion?.error ?? behavior?.error ?? '대응행동 평가 결과가 없어요.'}</p>
        ) : (
          <div className={styles.card}>
            <span className={suspicion.found ? `${styles.badge} ${styles.found}` : `${styles.badge} ${styles.missed}`}>
              {suspicion.found ? '표현함' : '표현 안 함'}
            </span>
            {suspicion.evidence.map((evidence) => (
              <p key={evidence.seq} className={styles.quote}>
                "{evidence.quote}" <span className={styles.seq}>발언 #{evidence.seq}</span>
              </p>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

export default SummaryTab
