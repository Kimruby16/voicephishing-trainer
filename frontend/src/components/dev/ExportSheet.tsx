import { useState } from 'react'
import Button from '../ui/Button.tsx'
import type { TrainingRecord } from '../../types/record.ts'
import styles from './ExportSheet.module.scss'

type Props = {
  record: TrainingRecord
  onClose: () => void
}

// 개발자 평가 화면의 내보내기 시트. 기록 전체(GET /api/training/{id} 응답)를 JSON으로 복사한다.
// 파일 저장은 앱 WebView 다운로드 확인 후 정한다 (plan.md S4).
function ExportSheet({ record, onClose }: Props) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(record, null, 2))
      setCopyState('copied')
    } catch {
      setCopyState('failed')
    }
  }

  return (
    <div className={styles.dim} onClick={onClose}>
      <div
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-labelledby="export-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div className={styles.header}>
          <h2 id="export-title" className={styles.title}>
            기록 내보내기
          </h2>
          <button type="button" className={styles.close} onClick={onClose} aria-label="닫기">
            <svg viewBox="0 0 18 18" fill="none" aria-hidden="true">
              <path d="m2 2 14 14M16 2 2 16" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        <p className={styles.text}>통화 기록과 평가 결과 전체를 JSON으로 복사해요.</p>
        <p className={styles.warn}>대화 내용이 들어 있으니 공유에 주의하세요.</p>
        <Button size="medium" onClick={copy}>
          JSON 복사
        </Button>
        {copyState !== 'idle' && (
          <p className={styles.result} role="status">
            {copyState === 'copied' ? '복사했어요.' : '복사하지 못했어요. 다시 시도해 주세요.'}
          </p>
        )}
      </div>
    </div>
  )
}

export default ExportSheet
