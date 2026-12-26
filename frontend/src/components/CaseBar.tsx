// 주문 한 건의 진행 띠 (QTE-01~03, HUB-01, PRC-01, SHP-01, SHP-03):
//   도면 → 부재 목록 → 견적 → 수주 → 작업지시 → 생산 → 검사 → 출하
// - 단계를 누르면 그 화면으로 간다. 지금 단계는 파란색, 끝난 단계는 초록색이고 글자도 함께 바뀐다.
// - 다음에 할 일은 큰 단추 하나("다음: ○○")로만 보인다. 할 수 없는 역할에게는 글로만 보인다.
import { Button, Card, Flex, Typography } from 'antd'
import { useLocation } from 'react-router'
import { type CaseStep, type OrderCase, pickCase, useCurrentCase, useGo } from './currentCase'

const LOOK: Record<CaseStep['state'], { color: string; border: string; background: string; word: string }> = {
  done: { color: '#237804', border: '#b7eb8f', background: '#f6ffed', word: '끝남' },
  now: { color: '#0958d9', border: '#1677ff', background: '#e6f4ff', word: '지금' },
  todo: { color: '#595959', border: '#d9d9d9', background: '#fff', word: '' },
  skipped: { color: '#595959', border: '#d9d9d9', background: '#fafafa', word: '' },
}

const STYLE = `
.case-steps { display: grid; grid-template-columns: repeat(8, minmax(0, 1fr)); gap: 6px; }
@media (max-width: 1100px) { .case-steps { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
.case-step { font: inherit; text-align: left; border: 1px solid; border-radius: 6px; padding: 4px 8px; cursor: pointer; min-width: 0; }
.case-step:hover { filter: brightness(0.97); }
.case-step b, .case-step span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.case-step span { font-size: 12px; min-height: 18px; }
@media print { .case-bar { display: none !important; } }`

export function CaseSteps({ data }: { data: OrderCase }) {
  const go = useGo()
  return (
    <>
      <style>{STYLE}</style>
      <div className="case-steps" role="group" aria-label="이 주문의 단계">
        {data.steps.map((step, index) => {
          const look = LOOK[step.state]
          const detail = [look.word, step.detail].filter(Boolean).join(' · ')
          return (
            <button
              key={step.key}
              type="button"
              className="case-step"
              title={detail}
              aria-current={step.state === 'now' ? 'step' : undefined}
              style={{ color: look.color, borderColor: look.border, background: look.background }}
              onClick={() => {
                pickCase(data.site_id)
                go(step.link)
              }}
            >
              <b>
                {step.state === 'done' ? '✓' : index + 1} {step.label}
              </b>
              <span>{detail}</span>
            </button>
          )
        })}
      </div>
    </>
  )
}

// 다음 할 일의 화면에 이미 와 있는가(주소의 값까지 같을 때). 작업지시 만들기는 옆 창을 다시 여는 단추라 늘 보인다
function isHere(link: string, pathname: string, search: string): boolean {
  const target = new URL(link, window.location.origin)
  if (target.pathname !== pathname || target.searchParams.has('todo')) return false
  const now = new URLSearchParams(search)
  return [...target.searchParams].every(([key, value]) => now.get(key) === value)
}

export function CaseNext({ data }: { data: OrderCase }) {
  const go = useGo()
  const { pathname, search } = useLocation()
  const open = (link: string) => {
    pickCase(data.site_id)
    go(link)
  }
  const { next } = data
  return (
    <Flex gap={8} wrap align="center">
      {data.waiting && <Typography.Text role="status">{data.waiting}</Typography.Text>}
      {next && !next.can_act && <Typography.Text type="secondary">다음 할 일: {next.label} (다른 담당의 일입니다)</Typography.Text>}
      {next?.can_act &&
        (isHere(next.link, pathname, search) ? (
          <Typography.Text strong style={{ color: LOOK.now.color }}>
            지금 이 화면에서 할 일: {next.label}
          </Typography.Text>
        ) : (
          <Button type="primary" size="large" onClick={() => open(next.link)}>
            다음: {next.label} →
          </Button>
        ))}
      {next === null && !data.waiting && <Typography.Text strong>출하까지 끝난 주문입니다.</Typography.Text>}
      {data.also
        .filter((link) => link.can_act)
        .map((link) => (
          <Button key={link.link} onClick={() => open(link.link)}>
            {link.label}
          </Button>
        ))}
    </Flex>
  )
}

// 사무실 화면 위쪽에 붙는 띠. 고른 주문이 없으면 아무것도 그리지 않는다
export function CaseBar() {
  const { data, close } = useCurrentCase()
  const { pathname } = useLocation()
  // 첫 화면은 여러 건의 할 일을 보는 곳이라 한 건의 띠를 붙이지 않는다
  if (!data || pathname === '/') return null
  return (
    <Card size="small" className="case-bar" aria-label="이 주문의 진행" style={{ marginBottom: 16 }}>
      <Flex vertical gap={8}>
        <Flex justify="space-between" align="center" gap={8}>
          <Typography.Text ellipsis>
            <Typography.Text strong>{data.title}</Typography.Text> · {data.customer_name} · {data.site_no}
          </Typography.Text>
          <Button size="small" type="text" onClick={close}>
            이 주문 닫기
          </Button>
        </Flex>
        <CaseSteps data={data} />
        <CaseNext data={data} />
      </Flex>
    </Card>
  )
}
