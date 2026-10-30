import styles from './StatusBar.module.scss'

// 시안과 같은 고정 값을 보여준다.
function StatusBar() {
  return (
    <div className={styles.statusBar}>
      <span className={styles.time}>10:07</span>
      <div className={styles.icons}>
        <img className={styles.wifi} src="/assets/icons/status-wifi.svg" alt="" />
        <img className={styles.signal} src="/assets/icons/status-signal.svg" alt="" />
        <span className={styles.battery}>26</span>
      </div>
    </div>
  )
}

export default StatusBar
