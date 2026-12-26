// 지금 처리할 것 (HUB-02, PRC-01): 수주(현장 단위 회사는 현장)를 한 줄씩, 상태별·납기별·거래처별로 묶어 보여 준다.
// - 끝난 것은 접어 둔다. 한 줄을 누르면 옆에 그 건의 서류(도면·견적·작업지시·출하)가 모여 열린다.
// - 줄과 단계의 말은 서버(/flow/board)가 준다. 이 화면에는 회사별 값이 없다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Card, Collapse, Drawer, Flex, Input, Segmented, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import { dueDatesHidden } from '../auth/companyWords'
import { CaseNext, CaseSteps } from './CaseBar'
import { CaseChain } from './CaseChain'
import { pickCase, useCase } from './currentCase'

interface BoardItem {
  key: string
  no: string
  title: string
  customer_name: string
  due_date: string | null
  state: string
  next_step: string
  link: string
  estimate_id: number | null
  docs: { label: string; link: string }[]
  // 건을 열었을 때 창에 보이는 사실(견적 합계·확정일·부재 줄 수 등). 금액은 볼 수 있는 역할에게만 온다
  facts: { label: string; value: string }[]
  // 내 역할이 다음 할 일을 할 수 있는가(아니면 단추 대신 글로만)
  can_act: boolean
  // 납기가 지난 끝나지 않은 건
  overdue: boolean
}
// 지난 것(납기 지남, 지난 예정)을 나타내는 빨강
export const LATE_COLOR = '#cf1322'
interface Board {
  kind: 'orders' | 'sites'
  states: { code: string; label: string; done: boolean }[]
  items: BoardItem[]
  // 첫 화면: 위 묶음(납기 지남·납기 임박·진행 중)에 이미 보여서 이 표에서 뺀 건수
  shown_above: number
}
type GroupBy = 'state' | 'due' | 'customer'

const DUE_GROUPS = ['납기 지남', '이번 주', '다음 주 뒤', '납기 없음'] as const

function dueGroup(due: string | null, today: Date): (typeof DUE_GROUPS)[number] {
  if (due === null) return '납기 없음'
  const days = Math.floor((new Date(`${due}T00:00:00`).getTime() - today.getTime()) / 86_400_000)
  if (days < 0) return '납기 지남'
  return days <= 7 ? '이번 주' : '다음 주 뒤'
}

// 아직 견적이 없는 현장도 여덟 단계와 "다음: ○○"을 보인다
function SiteSteps({ site }: { site: number }) {
  const { data } = useCase({ site })
  if (!data) return null
  return (
    <>
      <CaseSteps data={data} />
      <CaseNext data={data} />
    </>
  )
}

// scope="home": 첫 화면용. 서버가 내 역할의 단계만 준다(없으면 표를 그리지 않는다)
export function WorkBoard({ scope }: { scope?: 'home' }) {
  const navigate = useNavigate()
  const [groupBy, setGroupBy] = useState<GroupBy>('state')
  const [keyword, setKeyword] = useState('')
  const [open, setOpen] = useState<BoardItem | null>(null)
  // 오늘(화면을 연 날)
  const [today] = useState(() => new Date(new Date().toDateString()))
  const board = useQuery({
    queryKey: ['flow', 'board', scope ?? 'all'],
    queryFn: () => apiFetch<Board>(scope ? `/flow/board?scope=${scope}` : '/flow/board'),
  })
  if (board.isError) return <Alert type="error" showIcon title={errorMessage(board.error)} />
  const data = board.data
  if (!data || data.states.length === 0) return null
  const unit = data.kind === 'sites' ? '현장' : '수주'
  const doneCodes = new Set(data.states.filter((s) => s.done).map((s) => s.code))
  const labelOf = (code: string) => data.states.find((s) => s.code === code)?.label ?? code
  // 이름 일부만 넣어도 찾는다(번호·건명·거래처)
  const word = keyword.trim().toLowerCase()
  const items = data.items.filter((item) => !word || `${item.no} ${item.title} ${item.customer_name}`.toLowerCase().includes(word))
  const active = items.filter((item) => !doneCodes.has(item.state))
  const done = items.filter((item) => doneCodes.has(item.state))
  const groups: { name: string; rows: BoardItem[] }[] = []
  if (groupBy === 'state') {
    for (const state of data.states.filter((s) => !s.done)) groups.push({ name: state.label, rows: active.filter((item) => item.state === state.code) })
  } else if (groupBy === 'due') {
    for (const name of DUE_GROUPS) groups.push({ name, rows: active.filter((item) => dueGroup(item.due_date, today) === name) })
  } else {
    for (const name of [...new Set(active.map((item) => item.customer_name))].sort()) groups.push({ name, rows: active.filter((item) => item.customer_name === name) })
  }
  const columns: TableColumnsType<BoardItem> = [
    // 긴 번호도 한 줄로(줄바꿈하지 않는다)
    { title: `${unit}번호`, dataIndex: 'no', render: (value: string) => <span style={{ whiteSpace: 'nowrap' }}>{value}</span> },
    // 건명은 낱말 중간에서 줄을 바꾸지 않는다(칸이 좁으면 낱말 사이에서만 바뀐다)
    { title: '건명', dataIndex: 'title', render: (value: string) => <span style={{ wordBreak: 'keep-all', overflowWrap: 'break-word' }}>{value}</span> },
    { title: '거래처', dataIndex: 'customer_name', width: 170 },
    {
      title: '납기',
      key: 'due',
      hidden: dueDatesHidden(),
      width: 150,
      render: (_, r) =>
        r.overdue ? (
          <span style={{ color: LATE_COLOR, whiteSpace: 'nowrap' }}>
            {r.due_date} <Tag color="red">지남</Tag>
          </span>
        ) : (
          (r.due_date ?? '-')
        ),
    },
    { title: '단계', key: 'state', width: 150, render: (_, r) => <Tag color={doneCodes.has(r.state) ? 'green' : 'blue'}>{labelOf(r.state)}</Tag> },
    {
      title: '다음 할 일',
      key: 'next',
      width: 190,
      render: (_, r) =>
        doneCodes.has(r.state) ? (
          '-'
        ) : !r.can_act ? (
          // 내 역할이 할 수 없는 일은 단추 없이 글로만(누가 무엇을 할 차례인지는 보인다)
          <Typography.Text type="secondary">{r.next_step}</Typography.Text>
        ) : (
          <Button
            size="small"
            type="primary"
            ghost
            onClick={(event) => {
              event.stopPropagation()
              // 옮긴 화면의 위쪽에 이 현장의 진행 띠가 이어서 보인다
              if (data.kind === 'sites') pickCase(Number(r.key))
              void navigate(r.link)
            }}
          >
            {r.next_step}
          </Button>
        ),
    },
  ]
  const table = (rows: BoardItem[]) => (
    <Table<BoardItem>
      size="small"
      rowKey="key"
      columns={columns}
      dataSource={rows}
      pagination={{ pageSize: 10, hideOnSinglePage: true }}
      // 좁은 화면에서는 화면 전체가 아니라 이 표만 옆으로 밀린다
      scroll={{ x: 760 }}
      onRow={(row) => ({ onClick: () => setOpen(row), style: { cursor: 'pointer' } })}
    />
  )
  const shown = groups.filter((group) => group.rows.length > 0)
  return (
    <Card
      size="small"
      // 수주 단위 회사의 첫 화면에서는 위에 할 일 묶음이 있으므로 이 표는 늘 "그 밖에 처리할 것"이다
      // (위 묶음에서 뺀 건이 없는 역할, 예: 입고·출하 담당도 같은 제목)
      title={`${data.shown_above > 0 || (scope === 'home' && data.kind === 'orders') ? '그 밖에 처리할 것' : '지금 처리할 것'} ${active.length}건`}
      aria-label="지금 처리할 것"
      extra={
        // 좁은 화면에서는 찾기 칸과 묶는 기준이 두 줄로 접힌다(제목 자리를 남겨 옆으로 넘치지 않게)
        <Flex gap={8} align="center" justify="flex-end" wrap style={{ maxWidth: 'max(210px, calc(100vw - 260px))', paddingBlock: 4 }}>
          <Input.Search allowClear placeholder={`${unit}번호·건명·거래처 일부`} style={{ width: 240, maxWidth: '100%' }} onChange={(event) => setKeyword(event.target.value)} aria-label="처리할 것 찾기" />
          <Segmented<GroupBy>
            value={groupBy}
            onChange={setGroupBy}
            options={[
              { value: 'state', label: '상태별' },
              ...(dueDatesHidden() ? [] : [{ value: 'due' as const, label: '납기별' }]),
              { value: 'customer', label: '거래처별' },
            ]}
          />
        </Flex>
      }
    >
      {data.shown_above > 0 && (
        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }} data-testid="board-shown-above">
          위 묶음(납기 지남·납기 임박·진행 중)에 나온 {data.shown_above}건은 여기에 다시 나오지 않습니다.
        </Typography.Paragraph>
      )}
      {active.length === 0 && (
        <Typography.Paragraph type="secondary">
          {data.shown_above > 0 ? `그 밖에 처리할 ${unit}이(가) 없습니다.` : `지금 처리할 ${unit}이(가) 없습니다.`}
        </Typography.Paragraph>
      )}
      {shown.length > 0 && (
        <Collapse
          size="small"
          defaultActiveKey={shown.map((group) => group.name)}
          key={`${groupBy}:${shown.map((group) => group.name).join('|')}`}
          items={shown.map((group) => ({ key: group.name, label: `${group.name} ${group.rows.length}건`, children: table(group.rows) }))}
        />
      )}
      {done.length > 0 && (
        <Collapse size="small" style={{ marginTop: 8 }} items={[{ key: 'done', label: `끝난 것 ${done.length}건(접어 둠)`, children: table(done) }]} />
      )}
      <Drawer open={open !== null} onClose={() => setOpen(null)} title={open ? `${open.no} · ${open.title}` : ''} size="large" destroyOnHidden>
        {open && (
          <Flex vertical gap={12} aria-label="이 건의 서류">
            <Typography.Text>
              {open.customer_name}
              {!dueDatesHidden() && ` · 납기 ${open.due_date ?? '없음'}`} · <Tag color="blue">{labelOf(open.state)}</Tag>
            </Typography.Text>
            <Typography.Text>
              다음 할 일: <Typography.Text strong>{open.next_step}</Typography.Text>
            </Typography.Text>
            {open.facts.length > 0 && (
              <Flex gap={16} wrap aria-label="이 건의 요약">
                {open.facts.map((fact) => (
                  <Typography.Text key={fact.label} style={{ whiteSpace: 'nowrap' }}>
                    <Typography.Text type="secondary">{fact.label}</Typography.Text> <Typography.Text strong>{fact.value}</Typography.Text>
                  </Typography.Text>
                ))}
              </Flex>
            )}
            <Flex gap={12} wrap>
              {open.docs.map((doc) => (
                <Link key={doc.label} to={doc.link}>
                  {doc.label}
                </Link>
              ))}
            </Flex>
            {open.estimate_id !== null ? <CaseChain estimateId={open.estimate_id} /> : data.kind === 'sites' && <SiteSteps site={Number(open.key)} />}
          </Flex>
        )}
      </Drawer>
    </Card>
  )
}
