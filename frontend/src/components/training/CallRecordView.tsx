import { useState } from 'react'
import Button from '../ui/Button.tsx'
import { isNative, saveTrainingJson } from '../../lib/native.ts'
import type { RecordStatus } from '../../lib/callRecording.ts'
import styles from './TrainingResultView.module.scss'

type Props = { recordStatus: RecordStatus; onRetry: () => void; onNext: () => void }

export default function CallRecordView({ recordStatus, onRetry, onNext }: Props) {
  const [message, setMessage] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const ready = recordStatus.status === 'saved' || recordStatus.status === 'partial'
  const download = async () => {
    if (!recordStatus.record || saving) return
    setSaving(true)
    setMessage(null)
    try {
      const json = JSON.stringify(recordStatus.record, null, 2)
      const name = recordStatus.fileName || 'training.json'
      if (isNative) {
        const result = await saveTrainingJson(name, json)
        if (result.saved) setMessage('선택한 위치에 JSON 파일을 저장했어요.')
      } else {
        const url = URL.createObjectURL(new Blob([json], { type: 'application/json;charset=utf-8' }))
        const anchor = document.createElement('a')
        anchor.href = url
        anchor.download = name
        document.body.append(anchor)
        anchor.click()
        anchor.remove()
        setTimeout(() => URL.revokeObjectURL(url), 30_000)
      }
    } catch { setMessage('파일을 저장하지 못했어요. 다시 시도해 주세요.') }
    finally { setSaving(false) }
  }
  return (
    <div className={styles.result}>
      <div className={styles.header}>
        <h1 className={styles.score}>통화를 종료했어요</h1>
        <p role="status">
          {recordStatus.status === 'saved' ? '통화 기록을 서버에 저장했어요.'
            : recordStatus.status === 'partial' ? '통화 기록을 저장했지만 일부 음성·전사는 확인이 필요해요.'
            : recordStatus.status === 'error' ? recordStatus.error
            : recordStatus.status === 'idle' ? '저장할 통화 기록이 없어요.'
            : '대화를 전사하고 통화 기록을 저장하고 있어요. 잠시 기다려 주세요.'}
        </p>
        <p>이번 통화는 점수를 계산하지 않아요.</p>
        {recordStatus.record && <p>
          발언 {Array.isArray(recordStatus.record.turns) ? recordStatus.record.turns.length : 0}개 · 의심 버튼 {Array.isArray(recordStatus.record.buttonPressEvents) ? recordStatus.record.buttonPressEvents.length : 0}회
        </p>}
      </div>
      <div className={styles.cta} style={{ display: 'grid', gap: 12 }}>
        {ready && <Button disabled={saving} onClick={() => void download()}>JSON 파일 저장</Button>}
        {recordStatus.status === 'error' && <Button onClick={onRetry}>기록 저장 다시 시도</Button>}
        <Button variant="secondary" onClick={onNext}>홈으로</Button>
        {message && <p role="status">{message}</p>}
      </div>
    </div>
  )
}
