// 현장 화면의 숫자·시간 글. 수량은 서버가 준 글자를 소수 오차 없이 다룬다(정수 백만분의 일로 계산).
import dayjs from 'dayjs'

const SCALE = 6
const UNIT = 10n ** BigInt(SCALE)

// "12.50" → 12500000n. 숫자가 아니면 null
export function toMicro(text: string | null | undefined): bigint | null {
  const match = /^(-?)(\d+)(?:\.(\d*))?$/.exec((text ?? '').trim())
  if (match === null) return null
  const fraction = (match[3] ?? '').slice(0, SCALE).padEnd(SCALE, '0')
  const value = BigInt(match[2]) * UNIT + BigInt(fraction)
  return match[1] ? -value : value
}

// 천 단위 쉼표를 넣고 뒤의 0을 뺀다
export function microText(value: bigint): string {
  const negative = value < 0n
  const size = negative ? -value : value
  const whole = (size / UNIT).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const fraction = (size % UNIT).toString().padStart(SCALE, '0').replace(/0+$/, '')
  return `${negative ? '-' : ''}${whole}${fraction ? `.${fraction}` : ''}`
}

export function numberText(text: string | null | undefined, unit?: string | null): string {
  const value = toMicro(text)
  if (value === null) return '-'
  return unit ? `${microText(value)} ${unit}` : microText(value)
}

export function clock(value: string | Date): string {
  return dayjs(value).format('HH:mm')
}

export function dateText(value: string): string {
  return dayjs(value).format('YYYY.MM.DD')
}

// 초 → "2시간 30분"(분 아래는 버린다)
export function duration(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  const hours = Math.floor(minutes / 60)
  if (hours === 0) return `${minutes}분`
  return minutes % 60 === 0 ? `${hours}시간` : `${hours}시간 ${minutes % 60}분`
}

// 초 → 인시(소수 둘째 자리, 반올림). 화면 표시용이고 저장하는 값은 시작·종료 시각이다
export function manHours(seconds: number): string {
  return (Math.round(seconds / 36) / 100).toString()
}

export function limitText(row: { criterion?: string | null; lower_limit: string | null; upper_limit: string | null; unit: string | null }): string {
  const unit = row.unit ? ` ${row.unit}` : ''
  if (row.lower_limit !== null && row.upper_limit !== null) {
    return `${numberText(row.lower_limit)} ~ ${numberText(row.upper_limit)}${unit}`
  }
  if (row.lower_limit !== null) return `${numberText(row.lower_limit)}${unit} 이상`
  if (row.upper_limit !== null) return `${numberText(row.upper_limit)}${unit} 이하`
  return row.criterion ?? ''
}
