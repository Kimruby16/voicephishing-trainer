import type { ButtonHTMLAttributes } from 'react'
import styles from './Button.module.scss'

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary'
  size?: 'large' | 'medium'
  icon?: string
}

function Button({ variant = 'primary', size = 'large', icon, className, children, ...rest }: ButtonProps) {
  const classNames = [styles.button, styles[variant], styles[size], className].filter(Boolean).join(' ')

  return (
    <button type="button" className={classNames} {...rest}>
      {icon && <img className={styles.icon} src={icon} alt="" />}
      {children}
    </button>
  )
}

export default Button
