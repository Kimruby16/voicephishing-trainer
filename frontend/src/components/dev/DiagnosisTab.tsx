import Button from '../ui/Button.tsx'
import type { EvaluationStatus, TrainingRecord } from '../../types/record.ts'
import styles from './DiagnosisTab.module.scss'

// 통화 기록 문제 코드 설명 (backend/training_capture.py, record_store.py). 목록에 없으면 코드만 보여준다.
const issueLabels: Record<string, string> = {
  client_metadata_missing: '앱 정보 없음 (채점에는 영향 없음)',
  speech_timing_missing: '발화 시각 없음',
  transcript_missing: '전사 없음',
  turn_after_hangup: '통화 종료 뒤 발화',
  unknown_speaker: '알 수 없는 화자',
  caller_timing_missing: '발신자 발화 시각 없음',
  caller_transcript_missing: '발신자 전사 없음',
  caller_audio_missing: '발신자 음성 재생 기록 없음',
  trainee_timing_missing: '사용자 발화 시각 없음',
  trainee_transcript_missing: '사용자 전사 없음',
  trainee_transcript_incomplete: '사용자 전사 일부 누락',
  trainee_item_id_missing: '사용자 발화 식별자 없음',
  speech_timing_failed: '발화 시각 수집 실패',
  microphone_timing_stream_failed: '마이크 시각 수집 실패',
  raw_transcript_save_failed: '원본 전사 저장 실패',
}

const statusLabels: Record<EvaluationStatus, string> = {
  not_started: '시작 전',
  processing: '평가 중',
  complete: '완료',
  input_incomplete: '기록 문제로 평가 불가',
  not_configured: '서버 설정 없음',
  error: '일시 오류',
}

const endReasonLabels = {
  completed: '끝까지 통화',
  trainee_hangup: '사용자가 끊음',
  interrupted: '중단',
  error: '오류로 종료',
}

type StatusRow = {
  label: string
  status: EvaluationStatus
  code: string | null
  error: string | null
  model?: string | null
  latencyMs?: number | null
}

type Props = {
  record: TrainingRecord
}

// 개발자 평가 화면의 진단 탭. 기록 상태와 평가별 상태·오류를 보여준다.
function DiagnosisTab({ record }: Props) {
  const evaluation = record.evaluation
  const behavior = evaluation?.responseBehavior ?? null
  // 이 코드 말고 다른 문제 코드가 하나라도 있으면 서버가 채점하지 않는다 (backend/evaluation.py prepare_turns)
  const blockingIssues = record.capture.issues.filter((issue) => issue !== 'client_metadata_missing')

  const rows: StatusRow[] = []
  if (evaluation) {
    rows.push({ label: '레드플래그 평가', ...evaluation })
  }
  if (behavior) {
    rows.push({ label: '대응행동 평가', ...behavior })
    rows.push({ label: '└ 사기 의심 표현', ...behavior.suspicionExpression })
    rows.push({ label: '└ 위험 요구 거절', ...behavior.refusalEvaluation })
  }

  const hasError = evaluation?.status === 'error' || behavior?.status === 'error'
  const inputIncomplete = evaluation?.status === 'input_incomplete' || behavior?.status === 'input_incomplete'

  return (
    <div className={styles.diagnosis}>
      <section className={styles.section}>
        <h2 className={styles.heading}>통화 기록</h2>
        {blockingIssues.length > 0 && (
          <p className={styles.alert}>문제 코드가 있어서 이 기록은 채점되지 않아요. 다시 평가해도 결과가 같아요.</p>
        )}
        <dl className={styles.card}>
          <dt>기록 상태</dt>
          <dd>{record.capture.status === 'complete' ? '정상' : '일부 문제'} ({record.capture.status})</dd>
          <dt>문제 코드</dt>
          <dd>
            {record.capture.issues.length === 0
              ? '없음'
              : record.capture.issues.map((issue) => (
                  <span key={issue} className={styles.line}>
                    <code className={styles.code}>{issue}</code> {issueLabels[issue] ?? ''}
                  </span>
                ))}
          </dd>
          <dt>종료 사유</dt>
          <dd>
            {endReasonLabels[record.call.endReason]} ({record.call.endReason})
          </dd>
          <dt>버튼 시각 오차</dt>
          <dd>±{record.capture.buttonClockUncertaintyMs}ms</dd>
          <dt>기록 ID</dt>
          <dd>
            <code className={styles.code}>{record.trainingId}</code>
          </dd>
        </dl>
      </section>

      <section className={styles.section}>
        <h2 className={styles.heading}>평가 상태</h2>
        {rows.length === 0 && <p className={styles.empty}>아직 평가 결과가 없어요.</p>}
        {rows.map((row) => (
          <dl key={row.label} className={styles.card}>
            <dt className={styles.rowTitle}>{row.label}</dt>
            <dd className={row.status === 'complete' ? styles.ok : styles.bad}>
              {statusLabels[row.status]} ({row.status})
            </dd>
            {row.code && (
              <>
                <dt>코드</dt>
                <dd>
                  <code className={styles.code}>{row.code}</code>
                </dd>
              </>
            )}
            {row.error && (
              <>
                <dt>오류</dt>
                <dd>{row.error}</dd>
              </>
            )}
            {row.model !== undefined && (
              <>
                <dt>모델</dt>
                <dd>{row.model ?? '–'}</dd>
                <dt>응답 시간</dt>
                <dd>{row.latencyMs != null ? `${(row.latencyMs / 1000).toFixed(1)}초` : '–'}</dd>
              </>
            )}
          </dl>
        ))}
      </section>

      {hasError && (
        <section className={styles.section}>
          {/* 서버 연결(plan.md B단계) 전이라 누를 수 없다. 연결 후 POST /api/training/{id}/retry */}
          <Button variant="secondary" size="medium" disabled>
            실패한 평가 다시 하기
          </Button>
          <p className={styles.empty}>서버 연결 후에 동작해요. 실패한 평가만 다시 해요.</p>
        </section>
      )}
      {!hasError && inputIncomplete && (
        <p className={styles.empty}>기록 문제로 평가하지 못한 통화는 다시 평가해도 결과가 같아서 재시도 버튼이 없어요.</p>
      )}
    </div>
  )
}

export default DiagnosisTab
