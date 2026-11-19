import { useEffect } from 'react'
import { rfNames } from '../../lib/rfRules.ts'
import type { Turn, TrainingRecord } from '../../types/record.ts'
import styles from './LogTab.module.scss'

const pad = (value: number) => String(value).padStart(2, '0')

// 통화 시작 기준 ms → 0:05
const formatMs = (ms: number) => {
  const seconds = Math.floor(ms / 1000)
  return `${Math.floor(seconds / 60)}:${pad(seconds % 60)}`
}

const kindLabels = { suspicion: '의심', verification: '확인', refusal: '거절' }
const outcomeLabels = { found: '발견', duplicate: '중복', false_positive: '오탐' }

// 근거 인용이 들어 있는 부분을 강조한다. 겹치는 구간은 하나로 합친다.
const highlight = (text: string, quotes: string[]) => {
  const ranges = quotes
    .map((quote) => {
      const start = text.indexOf(quote)
      return start >= 0 ? [start, start + quote.length] : null
    })
    .filter((range) => range !== null)
    .sort((a, b) => a[0] - b[0])
  const merged: number[][] = []
  for (const range of ranges) {
    const last = merged[merged.length - 1]
    if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1])
    else merged.push([...range])
  }
  const parts = []
  let cursor = 0
  for (const [start, end] of merged) {
    if (start > cursor) parts.push(text.slice(cursor, start))
    parts.push(<mark key={start}>{text.slice(start, end)}</mark>)
    cursor = end
  }
  parts.push(text.slice(cursor))
  return parts
}

type Props = {
  record: TrainingRecord
  // 요약 탭에서 누른 발언 번호. 열리면 그 발언으로 스크롤한다.
  focusSeq: number | null
}

type Row = { type: 'turn'; atMs: number; turn: Turn } | { type: 'button'; atMs: number; eventId: string; outcome: string | null }

// 개발자 평가 화면의 대화 로그 탭. 발언과 버튼 입력을 시각 순서로 보여준다.
function LogTab({ record, focusSeq }: Props) {
  const evaluation = record.evaluation

  useEffect(() => {
    if (focusSeq === null) return
    document.getElementById(`turn-${focusSeq}`)?.scrollIntoView({ block: 'center' })
  }, [focusSeq])

  // 평가가 끝났으면 버튼 입력에 판정을 붙이고, 아니면(평가 중·실패) 누른 시각만 보여준다.
  const buttons =
    evaluation?.status === 'complete'
      ? evaluation.recognitionEvents
        .filter((event) => event.source === 'button')
        .map((event) => ({ eventId: event.eventId, atMs: event.atMs, outcome: outcomeLabels[event.outcome] }))
    : record.buttonPressEvents.map((event) => ({ eventId: event.eventId, atMs: event.pressedAtMs, outcome: null }))

  const rows: Row[] = [
    ...record.turns
      .filter((turn) => turn.startMs !== null)
      .map((turn) => ({ type: 'turn' as const, atMs: turn.startMs as number, turn })),
    ...buttons.map((button) => ({ type: 'button' as const, ...button })),
  ].sort((a, b) => a.atMs - b.atMs || (a.type === 'turn' ? -1 : 1))
  const untimed = record.turns.filter((turn) => turn.startMs === null)

  const renderTurn = (turn: Turn) => {
    const isCaller = turn.speaker !== 'trainee'
    const text = turn.text ?? '(전사 없음)'
    const rfEvents = record.redFlagEvents.filter((event) => event.evidence.some((evidence) => evidence.seq === turn.seq))
    const quotes = rfEvents.flatMap((event) => event.evidence.filter((evidence) => evidence.seq === turn.seq).map((evidence) => evidence.quote))
    const speeches = evaluation?.recognitionEvents.filter((event) => event.source === 'speech' && event.traineeSeq === turn.seq) ?? []
    const refusals = evaluation?.responseBehavior?.refusalEvaluation.items.filter((item) => item.receiverSeq === turn.seq) ?? []

    return (
      <div
        key={turn.seq}
        id={`turn-${turn.seq}`}
        className={`${styles.turn} ${isCaller ? styles.caller : styles.trainee} ${turn.seq === focusSeq ? styles.focus : ''}`}
      >
        <span className={styles.meta}>
          {isCaller ? '발신자' : '사용자'} · #{turn.seq}
          {turn.startMs !== null && ` · ${formatMs(turn.startMs)}`}
        </span>
        <p className={styles.bubble}>{isCaller && quotes.length > 0 ? highlight(text, quotes) : text}</p>

        {rfEvents.length > 0 && (
          <ul className={styles.tags}>
            {rfEvents.map((event) => (
              <li key={event.eventId} className={styles.rf}>
                <span className={styles.rfCode}>{event.rfCode}</span> {rfNames[event.rfCode] ?? ''}
                {event.occurrenceSeqs.indexOf(turn.seq) > 0 && <span className={styles.repeat}>반복</span>}
              </li>
            ))}
          </ul>
        )}

        {(speeches.length > 0 || refusals.length > 0) && (
          <ul className={styles.tags}>
            {speeches.map((event) => (
              <li key={event.eventId} className={`${styles.tag} ${event.outcome === 'false_positive' ? styles.falsePositive : styles.found}`}>
                음성 {event.kind ? kindLabels[event.kind] : ''} · {outcomeLabels[event.outcome]}
              </li>
            ))}
            {refusals.map((item) => (
              <li key={item.callerSeq} className={`${styles.tag} ${item.decision === 'success' ? styles.found : styles.missed}`}>
                거절 {item.decision === 'success' ? '성공' : '실패'} (#{item.callerSeq})
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }

  return (
    <div className={styles.log}>
      {rows.map((row) =>
        row.type === 'turn' ? (
          renderTurn(row.turn)
        ) : (
          <div key={row.eventId} className={styles.button}>
            <span>
              버튼 {formatMs(row.atMs)}
              {row.outcome && ` · ${row.outcome}`}
            </span>
          </div>
        ),
      )}

      {untimed.length > 0 && (
        <>
          <p className={styles.untimed}>시각 미확인</p>
          {untimed.map(renderTurn)}
        </>
      )}
    </div>
  )
}

export default LogTab
