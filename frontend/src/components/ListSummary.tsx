// 목록 화면 맨 위의 요약: 오늘·이번 주 건수, 납기 지남·임박, 단계별 건수, 급한 순서 몇 줄.
// 숫자를 누르면 아래 표가 그 조건으로 걸러진다(조건은 서버가 정한다, /flow/list-summary/<화면>).
// 회사 프로필(list_summaries)에 적힌 화면에서만 나온다. 적히지 않은 회사의 화면은 그대로다.
import { useQuery } from '@tanstack/react-query'
import { Button, Card, Flex, Typography } from 'antd'
import { apiFetch } from '../api/client'
import { useMe } from '../auth/context'
import { LATE_COLOR } from './WorkBoard'

export interface SummaryTile {
  key: string
  label: string
  count: number
  tone: 'plain' | 'warn' | 'danger'
}

export interface SummaryUrgentRow {
  id: number
  title: string
  detail: string
  late: boolean
  q: string
}

interface ListSummaryData {
  screen: string
  today: string
  soon_days: number
  tiles: SummaryTile[]
  urgent_title: string
  urgent_action: string
  urgent: SummaryUrgentRow[]
}

const WARN_COLOR = '#d46b08'

function toneColor(tile: SummaryTile): string | undefined {
  if (tile.count === 0) return undefined
  if (tile.tone === 'danger') return LATE_COLOR
  if (tile.tone === 'warn') return WARN_COLOR
  return undefined
}

interface Props {
  // 서버의 요약 이름(app/list_summary.py SCREENS)
  screen: string
  // 이 화면이 자료를 바꾼 뒤 다시 읽는 묶음 이름(queryKey의 첫 낱말). 요약도 함께 다시 읽는다
  scope: string
  // 지금 걸린 조건(없으면 null)과 바꾸기
  focus: string | null
  onFocus: (focus: string | null) => void
  // 급한 순서의 단추를 눌렀을 때. 없으면 단추가 없다
  onOpen?: (row: SummaryUrgentRow) => void
  // 인쇄할 때 숨기는 등 화면이 붙이는 class
  className?: string
}

export function ListSummary({ screen, scope, focus, onFocus, onOpen, className }: Props) {
  const me = useMe()
  const enabled = me.list_summaries.includes(screen)
  const summary = useQuery({
    queryKey: [scope, 'list-summary', screen],
    queryFn: () => apiFetch<ListSummaryData>(`/flow/list-summary/${screen}`),
    enabled,
  })
  if (!enabled || summary.data === undefined) return null
  const { tiles, urgent, urgent_title: urgentTitle, urgent_action: urgentAction } = summary.data
  const active = tiles.find((tile) => tile.key === focus)

  return (
    <Card size="small" aria-label="요약" data-testid={`list-summary-${screen}`} className={className}>
      <Flex vertical gap={12}>
        <Flex gap={8} wrap role="group" aria-label="요약 숫자">
          {tiles.map((tile) => {
            const on = tile.key === focus
            const color = toneColor(tile)
            return (
              <button
                key={tile.key}
                type="button"
                aria-pressed={on}
                aria-label={`${tile.label} ${tile.count}건`}
                onClick={() => onFocus(on ? null : tile.key)}
                style={{
                  minWidth: 132,
                  padding: '8px 12px',
                  textAlign: 'left',
                  cursor: 'pointer',
                  borderRadius: 8,
                  border: `1px solid ${on ? '#1677ff' : (color ?? '#d9d9d9')}`,
                  background: on ? '#e6f4ff' : '#fff',
                }}
              >
                <div style={{ fontSize: 13, color: 'rgba(0,0,0,0.65)' }}>{tile.label}</div>
                <div style={{ fontSize: 22, fontWeight: 600, lineHeight: 1.3, color }}>
                  {tile.count}
                  <span style={{ fontSize: 13, fontWeight: 400, marginLeft: 2 }}>건</span>
                </div>
              </button>
            )
          })}
        </Flex>
        {active !== undefined && (
          <Flex gap={8} align="center" aria-label="걸린 조건">
            <Typography.Text>
              아래 표: <Typography.Text strong>{active.label}</Typography.Text>만 보는 중
            </Typography.Text>
            <Button size="small" onClick={() => onFocus(null)}>
              전체 보기
            </Button>
          </Flex>
        )}
        {urgent.length > 0 && (
          <div role="group" aria-label="급한 순서">
            <Typography.Text type="secondary">{urgentTitle}</Typography.Text>
            <Flex vertical gap={4} style={{ marginTop: 4 }}>
              {urgent.map((row) => (
                <Flex key={row.id} gap={8} align="center" wrap>
                  {onOpen !== undefined && (
                    <Button size="small" onClick={() => onOpen(row)} aria-label={`${urgentAction} ${row.q}`}>
                      {urgentAction}
                    </Button>
                  )}
                  <Typography.Text strong>{row.title}</Typography.Text>
                  <Typography.Text style={row.late ? { color: LATE_COLOR } : undefined}>{row.detail}</Typography.Text>
                </Flex>
              ))}
            </Flex>
          </div>
        )}
      </Flex>
    </Card>
  )
}
