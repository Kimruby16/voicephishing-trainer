import { useEffect, useState } from 'react'
import { getTrainingScenario, type RecordingAccess, type TrainingScenario } from '../../lib/api.ts'
import styles from './ScenarioSheet.module.scss'

type Props = {
  access: RecordingAccess
  // 이 통화 준비에 보낸 수집 정보. 서버가 같은 job metadata를 다시 만드는 데 쓴다.
  knownPda: Record<string, string>
  onClose: () => void
}

const json = (value: unknown) => JSON.stringify(value, null, 2)

// 훈련 결과 화면의 "자세히 보기" (개발자 모드). 이 통화에 쓴 생성 시나리오와 job metadata를 보여준다.
function ScenarioSheet({ access, knownPda, onClose }: Props) {
  const [data, setData] = useState<TrainingScenario | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getTrainingScenario(access, knownPda)
      .then(setData)
      .catch((reason: Error) => setError(reason.message))
  }, [access, knownPda])

  return (
    <div className={styles.dim} onClick={onClose}>
      <div
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-labelledby="scenario-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div className={styles.header}>
          <h2 id="scenario-title" className={styles.title}>
            시나리오 자세히 보기
          </h2>
          <button type="button" className={styles.close} onClick={onClose} aria-label="닫기">
            <svg viewBox="0 0 18 18" fill="none" aria-hidden="true">
              <path d="m2 2 14 14M16 2 2 16" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className={styles.body}>
          {error && <p className={styles.text}>{error}</p>}
          {!data && !error && <p className={styles.text}>불러오는 중…</p>}
          {data && (
            <>
              <p className={styles.text}>
                {data.scenario.persona} · {data.scenario.caseType} · {data.scenario.callerNumber}
              </p>
              {data.jobMetadata ? (
                <>
                  <h3 className={styles.label}>첫마디 instruction</h3>
                  <pre className={styles.code}>{data.jobMetadata.prompts.default_agent.greeting_instructions}</pre>
                  <h3 className={styles.label}>역할 instruction</h3>
                  <pre className={styles.code}>{data.jobMetadata.prompts.default_agent.agent_instructions}</pre>
                  <h3 className={styles.label}>job metadata (my-agent에 넘긴 값)</h3>
                  <pre className={styles.code}>{json(data.jobMetadata)}</pre>
                </>
              ) : (
                <p className={styles.text}>수집 정보가 통화 준비 때와 달라 job metadata를 다시 만들지 못했어요.</p>
              )}
              <h3 className={styles.label}>{data.fallbackReason ? '연결한 기본 시나리오 파일' : '생성된 시나리오 파일'}</h3>
              <pre className={styles.code}>{json(data.scenario)}</pre>
              {data.fallbackReason && (
                <>
                  <h3 className={styles.label}>요청한 시나리오 파일 (기본 시나리오로 바꾼 이유: {data.fallbackReason})</h3>
                  <pre className={styles.code}>{json(data.requestedScenario)}</pre>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}

export default ScenarioSheet
