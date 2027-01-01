// 현장 화면의 공통 부품: 화면 틀, 단추, 저장 창, 숫자판.
import { Modal } from 'antd'
import { useState, type CSSProperties, type ReactNode } from 'react'
import { useAuth, useMe } from '../auth/context'
import { companyScreens } from '../companies'
import { LeaveDialog, useLeaveGuard } from '../components/leaveGuard'
import { CompanyBrand } from '../layout/CompanyBrand'
import { useLink, useSaver, type Saver } from './api'
import { BigButton } from './buttons'
import { clock } from './format'
import { useShownOrder } from './lastJob'
import './pop.css'

export { BigButton }

function useColors(): CSSProperties {
  const colors = companyScreens(useMe().company_code).field?.colors
  if (!colors) return {}
  return {
    '--pop-main': colors.main,
    '--pop-panel': colors.panel,
    '--pop-disabled': colors.disabled,
    '--pop-disabled-text': colors.disabledText,
    '--pop-title': colors.title,
    '--pop-text': colors.text,
  } as CSSProperties
}

export function Card({ tint = false, title, children, testId }: { tint?: boolean; title?: ReactNode; children: ReactNode; testId?: string }) {
  return (
    <section className={`pop-card${tint ? ' is-tint' : ''}`} data-testid={testId}>
      {title !== undefined && <h2>{title}</h2>}
      {children}
    </section>
  )
}

interface ScreenProps {
  // 위쪽 띠의 화면 이름(회사 로고 뒤)
  name: string
  title: ReactNode
  sub?: ReactNode
  actions?: ReactNode
  children: ReactNode
  bodyColumns?: string
  // 작업자가 지금 할 일이 있을 때만 넣는다. 없으면 노란 줄이 없다
  notice?: ReactNode
  // 창 없이 바로 저장하는 단추의 실패 이유와 다시 저장
  failed?: { message: string; retry: () => void; saving: boolean } | null
  footer: ReactNode
  footerColumns: string
}

export function FieldScreen(props: ScreenProps) {
  const me = useMe()
  const { logout } = useAuth()
  const link = useLink()
  const colors = useColors()
  const order = useShownOrder()
  return (
    <div className="pop" style={colors} data-testid="pop">
      <header className="pop-header">
        <CompanyBrand code={me.company_code} name={me.company_name} variant="header" />
        <div className="pop-header-name">{props.name}</div>
        <button type="button" onClick={() => void logout()} aria-label={`작업자 ${me.display_name} 변경`}>
          {me.display_name} · 변경
        </button>
        <span className={`pop-link${link.ok ? '' : ' is-off'}`} data-testid="pop-link">
          {link.ok ? '연결됨' : '연결 끊김'} {link.at ? clock(link.at) : ''}
        </span>
      </header>
      <main className="pop-main">
        <div className="pop-title-row">
          <div>
            {order.line}
            <h1>{props.title}</h1>
            {props.sub && <p className="pop-sub">{props.sub}</p>}
          </div>
          {(props.actions || order.back) && (
            <div className="pop-row">
              {order.back}
              {props.actions}
            </div>
          )}
        </div>
        <div className="pop-body" style={{ gridTemplateColumns: props.bodyColumns ?? '1fr' }}>
          {props.children}
        </div>
        {props.failed && (
          <div className="pop-fail" role="alert">
            <span>저장하지 못했습니다. {props.failed.message}</span>
            <BigButton kind="plain" disabled={props.failed.saving} onClick={props.failed.retry}>
              다시 저장
            </BigButton>
          </div>
        )}
        {props.notice && (
          <div className="pop-notice" role="status" data-testid="pop-notice">
            {props.notice}
          </div>
        )}
        <div className="pop-foot" style={{ gridTemplateColumns: props.footerColumns }}>
          {props.footer}
        </div>
      </main>
    </div>
  )
}

// 창 없이 단추 한 번으로 저장하는 일. 실패하면 화면에 이유와 "다시 저장"이 나온다.
export function useDirectSave(): { saver: Saver; save: (action: () => Promise<unknown>) => void; failed: ScreenProps['failed'] } {
  const saver = useSaver()
  const [last, setLast] = useState<(() => Promise<unknown>) | null>(null)
  const save = (action: () => Promise<unknown>) => {
    setLast(() => action)
    void saver.run(action)
  }
  const failed = saver.failed && last ? { message: saver.failed, saving: saver.saving, retry: () => void saver.run(last) } : null
  return { saver, save, failed }
}

interface DialogProps {
  title: string
  onClose: () => void
  children: ReactNode
  // 저장이 있는 창. 실패하면 창과 입력값이 그대로 남는다
  save?: { label: string; disabled?: boolean; action: () => Promise<unknown>; done?: () => void }
  // 창에서 넣은 값. 처음과 달라졌으면 저장하지 않고 나갈 때 묻는다
  values?: unknown
  extra?: ReactNode
  width?: number
}

export function FieldDialog({ title, onClose, children, save, values, extra, width = 920 }: DialogProps) {
  const saver = useSaver()
  const colors = useColors()
  const now = JSON.stringify(values)
  const [first] = useState(now)
  const [leaving, setLeaving] = useState(false)
  const changed = save !== undefined && now !== first
  useLeaveGuard(() => changed && !saver.saving)
  const close = () => {
    if (saver.saving) return
    if (changed) setLeaving(true)
    else onClose()
  }
  return (
    <Modal
      open
      centered
      width={width}
      title={<span style={{ fontSize: 24 }}>{title}</span>}
      onCancel={close}
      closable={false}
      mask={{ closable: false }}
      footer={null}
    >
      <div className="pop-dialog" style={colors}>
        {children}
        {saver.failed && (
          <div className="pop-fail" role="alert">
            <span>저장하지 못했습니다. {saver.failed}</span>
          </div>
        )}
        <div className="pop-foot" style={{ gridTemplateColumns: save ? '200px 1fr' : '200px' }}>
          <BigButton onClick={close} disabled={saver.saving}>
            {save ? '취소' : '닫기'}
          </BigButton>
          {save && (
            <BigButton
              kind="main"
              disabled={saver.saving || save.disabled}
              onClick={() =>
                void saver.run(save.action).then((ok) => {
                  if (ok) (save.done ?? onClose)()
                })
              }
            >
              {saver.saving ? '저장하는 중…' : saver.failed ? '다시 저장' : save.label}
            </BigButton>
          )}
        </div>
        {extra}
      </div>
      <LeaveDialog open={leaving} onStay={() => setLeaving(false)} onLeave={onClose} />
    </Modal>
  )
}

export interface NumberField {
  key: string
  label: string
  unit?: string | null
  // 입력칸 아래의 설명(기준 등)
  hint?: ReactNode
}

const KEYS = ['7', '8', '9', '4', '5', '6', '1', '2', '3', '0', '.', '지움']

// 큰 숫자판. 누른 칸에 숫자가 들어간다. PC에서는 자판으로도 넣을 수 있다.
export function NumberPad({ fields, values, onChange, children, allowMinus = false }: {
  fields: NumberField[]
  values: Record<string, string>
  onChange: (values: Record<string, string>) => void
  children?: ReactNode
  allowMinus?: boolean
}) {
  const [active, setActive] = useState(fields[0]?.key ?? '')
  const pattern = allowMinus ? /^-?\d{0,12}(\.\d{0,6})?$/ : /^\d{0,12}(\.\d{0,6})?$/
  const put = (key: string, text: string) => {
    if (pattern.test(text)) onChange({ ...values, [key]: text })
  }
  const press = (key: string) => {
    const now = values[active] ?? ''
    if (key === '지움') put(active, now.slice(0, -1))
    else if (key === '.') put(active, now.includes('.') ? now : `${now || '0'}.`)
    else put(active, now === '0' ? key : now + key)
  }
  return (
    <div className="pop-number">
      <div className="pop-number-fields">
        {fields.map((field) => (
          <label key={field.key} className="pop-field">
            <span>
              {field.label}
              {field.unit ? ` (${field.unit})` : ''}
            </span>
            <input
              className={`pop-input${active === field.key ? ' is-active' : ''}`}
              inputMode="none"
              autoComplete="off"
              aria-label={field.label}
              value={values[field.key] ?? ''}
              onFocus={() => setActive(field.key)}
              onChange={(event) => put(field.key, event.target.value.replace(/,/g, ''))}
            />
            {field.hint && <span className="pop-small">{field.hint}</span>}
          </label>
        ))}
        {children}
      </div>
      <div className="pop-pad" role="group" aria-label="숫자판">
        {KEYS.map((key) => (
          // 누른 칸의 초점을 뺏지 않는다
          <button key={key} type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => press(key)} disabled={!active}>
            {key}
          </button>
        ))}
        {allowMinus && (
          <button
            type="button"
            style={{ gridColumn: '1 / -1' }}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => put(active, (values[active] ?? '').startsWith('-') ? (values[active] ?? '').slice(1) : `-${values[active] ?? ''}`)}
          >
            + / −
          </button>
        )}
      </div>
    </div>
  )
}

export function TextField({ label, value, onChange, long = false, autoFocus = false, maxLength = 100, onEnter }: {
  label: string
  value: string
  onChange: (value: string) => void
  long?: boolean
  autoFocus?: boolean
  maxLength?: number
  onEnter?: () => void
}) {
  return (
    <label className="pop-field">
      <span>{label}</span>
      {long ? (
        <textarea className="pop-input" aria-label={label} value={value} maxLength={maxLength} onChange={(event) => onChange(event.target.value)} />
      ) : (
        <input
          className="pop-input"
          aria-label={label}
          autoFocus={autoFocus}
          autoComplete="off"
          value={value}
          maxLength={maxLength}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            // 바코드 스캐너는 글자 뒤에 Enter를 보낸다. 한글 조합 중의 Enter는 뺀다
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) onEnter?.()
          }}
        />
      )}
    </label>
  )
}