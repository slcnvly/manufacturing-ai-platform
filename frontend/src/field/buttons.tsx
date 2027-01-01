// 현장 화면의 큰 단추
import type { ButtonHTMLAttributes } from 'react'

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  kind?: 'main' | 'panel' | 'plain'
  wide?: boolean
  selected?: boolean
}

export function BigButton({ kind = 'panel', wide = false, selected = false, className = '', ...rest }: ButtonProps) {
  const names = ['pop-btn', kind === 'panel' ? '' : `is-${kind}`, wide ? 'is-wide' : '', selected ? 'is-selected' : '', className]
  return <button type="button" className={names.filter(Boolean).join(' ')} aria-pressed={selected || undefined} {...rest} />
}
