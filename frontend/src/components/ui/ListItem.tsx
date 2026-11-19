import type { ReactNode } from 'react'
import { Link } from 'react-router'
import styles from './ListItem.module.scss'

type ListItemProps = {
  leading: ReactNode
  children: ReactNode
  strong?: boolean
  // 오른쪽 끝. 없으면 화살표를 보여준다.
  trailing?: ReactNode
} & ({ to: string; onClick?: never } | { to?: never; onClick: () => void })

// 왼쪽 아이콘·이미지, 가운데 글, 오른쪽 화살표로 된 눌러서 이동하는 카드
function ListItem({ leading, children, to, onClick, strong = false, trailing }: ListItemProps) {
  const className = strong ? `${styles.item} ${styles.strong}` : styles.item
  const content = (
    <>
      {leading}
      <div className={styles.body}>{children}</div>
      {trailing ?? <img className={styles.chevron} src="/assets/icons/chevron-right.svg" alt="" />}
    </>
  )

  // 화면 이동 없이 이 자리에서 무언가를 하는 카드 (스위치, 팝업 열기)
  if (to === undefined) {
    return (
      <button type="button" className={className} onClick={onClick}>
        {content}
      </button>
    )
  }

  // 전화 걸기처럼 앱 밖으로 나가는 주소는 일반 링크로 연다.
  return to.startsWith('/') ? (
    <Link className={className} to={to}>
      {content}
    </Link>
  ) : (
    <a className={className} href={to}>
      {content}
    </a>
  )
}

export default ListItem
