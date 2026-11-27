import { useState } from 'react'
import { Navigate, useNavigate, useParams } from 'react-router'
import DiagnosisTab from '../components/dev/DiagnosisTab.tsx'
import ExportSheet from '../components/dev/ExportSheet.tsx'
import LogTab from '../components/dev/LogTab.tsx'
import SummaryTab from '../components/dev/SummaryTab.tsx'
import BackButton from '../components/ui/BackButton.tsx'
import { isDevMode } from '../lib/devMode.ts'
import { devRecords } from '../mocks/devRecords.ts'
import type { EndReason } from '../types/record.ts'
import styles from './DevEvaluationPage.module.scss'

type Tab = 'summary' | 'log' | 'diagnosis'

const tabs: { id: Tab; label: string }[] = [
  { id: 'summary', label: '요약' },
  { id: 'log', label: '대화 로그' },
  { id: 'diagnosis', label: '진단' },
]

// 서버 scenarios/cases.json의 사칭 대상 분류(caseType)별 이름. 예전 기록은 prompts.json의 수법 ID 앞부분이다.
const caseTypeLabels: Record<string, string> = {
  prosecutor: '검찰 사칭형',
  police: '경찰 사칭형',
  fss: '금융감독원 사칭형',
  customs: '관세청 사칭형',
  nts: '국세청 사칭형',
  nhis: '국민건강보험공단 사칭형',
  nps: '국민연금공단 사칭형',
  bank: '은행 사칭형',
  card: '카드사 사칭형',
  other: '기타 기관 사칭형',
}

const endReasonLabels: Record<EndReason, string> = {
  completed: '끝까지 통화',
  trainee_hangup: '사용자가 끊음',
  interrupted: '중단',
  error: '오류로 종료',
}

const pad = (value: number) => String(value).padStart(2, '0')

const formatDateTime = (iso: string) => {
  const date = new Date(iso)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const formatDuration = (startIso: string, endIso: string) => {
  const seconds = Math.round((new Date(endIso).getTime() - new Date(startIso).getTime()) / 1000)
  return `${Math.floor(seconds / 60)}분 ${pad(seconds % 60)}초`
}

// 오답노트 통화 상세 → "개발자 평가 보기". 한 통화의 서버 기록과 평가 결과를 확인한다.
function DevEvaluationPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [tab, setTab] = useState<Tab>('summary')
  // 요약 탭에서 누른 발언. 대화 로그 탭이 이 발언으로 스크롤한다.
  const [focusSeq, setFocusSeq] = useState<number | null>(null)
  const [exportOpen, setExportOpen] = useState(false)

  if (!isDevMode()) return <Navigate to={`/wrong-notes/${id}`} replace />

  const record = id ? devRecords[id] : undefined

  return (
    <div className={styles.dev}>
      <div className={styles.back}>
        <BackButton onClick={() => navigate(`/wrong-notes/${id}`)} />
        <h1 className={styles.title}>개발자 평가</h1>
        {record && (
          <button type="button" className={styles.export} onClick={() => setExportOpen(true)}>
            내보내기
          </button>
        )}
      </div>

      <div className={styles.content}>
        {!record ? (
          <p className={styles.empty}>
            이 회차에는 서버 기록이 없어요.
            <br />
            목데이터는 오답노트 초기 3회차에만 있어요.
          </p>
        ) : (
          <>
            <section className={styles.summary}>
              <p className={styles.scenario}>{caseTypeLabels[record.scenario.caseType] ?? record.scenario.caseType}</p>
              <p className={styles.meta}>
                {formatDateTime(record.call.startedAt)} · 통화 {formatDuration(record.call.startedAt, record.call.endedAt)}
              </p>
              <p className={styles.meta}>종료 사유 {endReasonLabels[record.call.endReason]}</p>
              <p className={styles.meta}>
                기록 상태 {record.capture.status === 'complete' ? '정상' : '일부 문제'} ({record.capture.status})
              </p>
            </section>

            <div className={styles.tabs} role="tablist">
              {tabs.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === item.id}
                  className={tab === item.id ? `${styles.tab} ${styles.active}` : styles.tab}
                  onClick={() => {
                    setFocusSeq(null)
                    setTab(item.id)
                  }}
                >
                  {item.label}
                </button>
              ))}
            </div>

            {tab === 'summary' && (
              <SummaryTab
                record={record}
                onSelectSeq={(seq) => {
                  setFocusSeq(seq)
                  setTab('log')
                }}
              />
            )}
            {tab === 'log' && <LogTab record={record} focusSeq={focusSeq} />}
            {tab === 'diagnosis' && <DiagnosisTab record={record} />}
          </>
        )}
      </div>

      {record && exportOpen && <ExportSheet record={record} onClose={() => setExportOpen(false)} />}
    </div>
  )
}

export default DevEvaluationPage
