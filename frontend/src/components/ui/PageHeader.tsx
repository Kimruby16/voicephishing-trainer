import styles from './PageHeader.module.scss'

type PageHeaderProps = {
  title: string
  sub?: string
}

// 탭 화면 위쪽의 큰 제목과 설명
function PageHeader({ title, sub }: PageHeaderProps) {
  return (
    <div className={styles.header}>
      <h1 className={styles.title}>{title}</h1>
      {sub && <p className={styles.sub}>{sub}</p>}
    </div>
  )
}

export default PageHeader
