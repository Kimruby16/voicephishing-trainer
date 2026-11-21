import styles from './TrainingAnalyzing.module.scss'

// 통화가 끝나고 서버 평가를 기다리는 화면 (기록 저장 최대 45초 + 평가 2번, 1~3분 걸릴 수 있다)
function TrainingAnalyzing() {
  return (
    <div className={styles.analyzing} role="status">
      <h1 className={styles.title}>
        통화 내용을
        <br />
        <em>분석하고 있어요</em>
      </h1>
      <p className={styles.sub}>1~3분 정도 걸릴 수 있어요</p>
      <span className={styles.spinner} aria-hidden="true" />
    </div>
  )
}

export default TrainingAnalyzing
