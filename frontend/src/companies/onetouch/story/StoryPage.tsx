// "주문 따라가기": 주문 한 건이 도면에서 출하까지 어떻게 이어졌는지 한 단계씩 크게 보여 준다
// (QTE-01~03, HUB-02, PRC-01, SHP-01~03). 보기만 하는 화면이다(저장·확정·수정 단추가 없다).
// - 이 화면의 모든 줄은 고른 주문 하나의 것이다(거르는 곳은 data.ts).
// - 같은 색은 "같은 값이 그대로 넘어갔다"는 뜻이다. 부재 목록의 수량과 정말 같을 때만 색을 입힌다.
import {
  CalculatorOutlined,
  FileImageOutlined,
  SafetyCertificateOutlined,
  ShoppingCartOutlined,
  SolutionOutlined,
  ToolOutlined,
  TruckOutlined,
  UnorderedListOutlined,
} from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Select, Spin } from 'antd'
import dayjs from 'dayjs'
import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { apiFetch, apiFetchBlob, errorMessage } from '../../../api/client'
import type { CadFileDetail } from '../../../api/types'
import { useMe } from '../../../auth/context'
import { CompanyBrand } from '../../../layout/CompanyBrand'
import {
  type Amounts,
  type Choice,
  type Story,
  estimateLines,
  estimateWeight,
  isFinished,
  kindOf,
  quantities,
  sameLines,
  useChoices,
  useStory,
  workLines,
} from './data'
import { STYLE } from './style'

// 메뉴에서 열면 먼저 보이는 주문(출하까지 끝난 시연 주문). 없으면 끝까지 간 주문 가운데 가장 최근 것
const FIRST = '한여울 조립공장 신축'
const MAX_ROWS = 7

// 이어지는 값의 색: 부재 종류 순서대로, 중량은 따로. 초록(지나온 단계)과 파랑(지금 단계)은 쓰지 않는다
const COLORS = ['#c2410c', '#7c3aed', '#9d174d', '#854d0e']
const WEIGHT_COLOR = '#0f766e'

const num = (value: number | string) => Number(value).toLocaleString('ko-KR')
const won = (value: number | string) => `${num(value)}원`
const day = (value: string | null | undefined) => (value ? dayjs(value).format('M월 D일') : '-')
const fullDay = (value: string | null | undefined) => (value ? dayjs(value).format('YYYY년 M월 D일') : '-')

interface StepText {
  key: string
  // 단계 이름과 서류 이름
  label: string
  doc: string
  icon: ReactNode
  say: string
  // 아직 하지 않은 단계에서 하는 말
  later: string
  who: string
  what: string
}

const STEPS: StepText[] = [
  { key: 'drawing', label: '도면', doc: '거래처 도면', icon: <FileImageOutlined />, say: '거래처가 만들어 달라며 보낸 그림입니다.', later: '거래처가 보낸 그림을 받는 단계입니다.', who: '영업·견적', what: '받은 도면을 올립니다' },
  { key: 'members', label: '부재 목록', doc: '부재 목록', icon: <UnorderedListOutlined />, say: '그림에서 필요한 철재를 뽑은 목록입니다.', later: '그림에서 필요한 철재를 뽑는 단계입니다.', who: '영업·견적', what: '뽑힌 목록을 확인합니다' },
  { key: 'estimate', label: '견적', doc: '견적서', icon: <CalculatorOutlined />, say: '목록의 무게로 계산한 금액입니다.', later: '목록의 무게로 금액을 계산하는 단계입니다.', who: '영업·견적', what: '금액을 확인하고 확정합니다' },
  { key: 'sales', label: '수주', doc: '수주서', icon: <ShoppingCartOutlined />, say: '거래처가 이 금액으로 주문했습니다.', later: '거래처의 주문을 받는 단계입니다.', who: '거래처 → 영업', what: '받은 주문을 올립니다' },
  { key: 'work', label: '작업지시', doc: '작업지시서', icon: <SolutionOutlined />, say: '공장에 무엇을 몇 개 만들지 알렸습니다.', later: '공장에 무엇을 몇 개 만들지 알리는 단계입니다.', who: '생산·품질', what: '작업지시를 만듭니다' },
  { key: 'produce', label: '생산', doc: '생산 기록', icon: <ToolOutlined />, say: '공장에서 만든 기록입니다.', later: '공장에서 만드는 단계입니다.', who: '현장 작업자', what: '현장 화면에서 기록합니다' },
  { key: 'inspect', label: '검사', doc: '검사 기록', icon: <SafetyCertificateOutlined />, say: '이상이 없는지 확인했습니다.', later: '이상이 없는지 확인하는 단계입니다.', who: '생산·품질', what: '검사 결과를 적습니다' },
  { key: 'ship', label: '출하', doc: '출하 기록', icon: <TruckOutlined />, say: '거래처로 보냈습니다.', later: '거래처로 보내는 단계입니다.', who: '입고·출하', what: '출하를 확인합니다' },
]
const SUMMARY = STEPS.length

interface Linked {
  story: Story
  // 부재 목록의 종류별 수량(이어지는 값의 기준)과 서류마다의 수량
  base: Amounts | null
  amounts: (Amounts | null)[]
  weight: number | null
}

function link(story: Story): Linked {
  const amounts = quantities(story)
  // 부재 목록을 볼 수 없는 역할에게는 볼 수 있는 첫 서류의 수량이 기준이다
  return { story, base: amounts.find((a) => a !== null) ?? null, amounts, weight: estimateWeight(story.estimate) }
}

function colorOf(base: Amounts | null, kind: string): string {
  const index = base ? [...base.keys()].indexOf(kind) : -1
  return COLORS[index] ?? '#566879'
}

// 이어지는 수량. 부재 목록과 같으면 그 종류의 색, 다르면 회색 점선으로 다르다고 적는다
function Qty({ at, kind, quantity, big = false }: { at: Linked; kind: string; quantity: number; big?: boolean }) {
  const expected = at.base?.get(kind)
  const same = expected === quantity
  const color = same ? colorOf(at.base, kind) : undefined
  const note = same ? null : expected === undefined ? null : ` (처음에는 ${num(expected)}개)`
  if (big) {
    return (
      <div className="story-val" data-carry={same ? kind : undefined} style={{ color, borderColor: color }}>
        <small>{kind}</small>
        <b>{num(quantity)}개</b>
        {note}
      </div>
    )
  }
  return (
    <span className={same ? 'chip' : 'chip off'} data-carry={same ? kind : undefined} style={{ color, borderColor: color }}>
      {kind} {num(quantity)}개{note}
    </span>
  )
}

function Weight({ value, big = false }: { value: number; big?: boolean }) {
  const style = { color: WEIGHT_COLOR, borderColor: WEIGHT_COLOR }
  return big ? (
    <div className="story-val" data-carry="중량" style={style}>
      <small>총 중량</small>
      <b>{num(value)}kg</b>
    </div>
  ) : (
    <span className="chip" data-carry="중량" style={style}>
      총 중량 {num(value)}kg
    </span>
  )
}

function Value({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="story-val">
      <small>{label}</small>
      <b>{children}</b>
    </div>
  )
}

const Chips = ({ at, amounts }: { at: Linked; amounts: Amounts }) => (
  <span className="chips">
    {[...amounts].slice(0, 3).map(([kind, quantity]) => (
      <Qty key={kind} at={at} kind={kind} quantity={quantity} />
    ))}
    {amounts.size > 3 && <span className="chip off">외 {amounts.size - 3}종</span>}
  </span>
)

// 가장 중요한 값은 셋까지: 종류가 둘 이하면 종류마다, 더 많으면 합친 수량으로
function bigAmounts(at: Linked, amounts: Amounts | null): ReactNode[] {
  if (!amounts) return []
  if (amounts.size <= 2) return [...amounts].map(([kind, quantity]) => <Qty key={kind} at={at} kind={kind} quantity={quantity} big />)
  return [
    <Value key="all" label={`부재 ${amounts.size}종`}>
      {num([...amounts.values()].reduce((sum, q) => sum + q, 0))}개
    </Value>,
  ]
}

// ---- 서류 --------------------------------------------------------------------------------------

function Empty({ children }: { children: ReactNode }) {
  return <p className="story-empty">{children}</p>
}

function More({ total }: { total: number }) {
  return total > MAX_ROWS ? <p className="no">외 {num(total - MAX_ROWS)}줄은 원래 화면에서 볼 수 있습니다.</p> : null
}

function DrawingImage({ fileId }: { fileId: number }) {
  const image = useQuery({
    queryKey: ['story-drawing', fileId],
    // 미리보기가 있는 도면만 부른다. 없으면 null
    queryFn: async () => {
      const file = await apiFetch<CadFileDetail>(`/qte/cad-files/${fileId}`)
      return file.extraction?.has_preview ? apiFetchBlob(`/qte/cad-files/${fileId}/preview`) : null
    },
  })
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!image.data) return
    const made = URL.createObjectURL(image.data)
    setUrl(made)
    return () => URL.revokeObjectURL(made)
  }, [image.data])
  if (image.isError || image.data === null) return <Empty>이 도면은 미리보기 그림이 없습니다.</Empty>
  // SVG는 <img>로만 보여 준다(스크립트가 돌지 않는다)
  return url ? <img src={url} alt="거래처 도면 그림" /> : <Spin style={{ margin: 'auto' }} />
}

function Paper({ title, right, children }: { title: string; right?: ReactNode; children: ReactNode }) {
  return (
    <section className="story-paper" aria-label={`${title} 내용`}>
      <header>
        <span>{title}</span>
        {right && <span className="no">{right}</span>}
      </header>
      {children}
    </section>
  )
}

function paper(index: number, at: Linked): ReactNode {
  const { story } = at
  const { info, drawings, members, estimate, sales, works, traces, shipments } = story
  const doc = STEPS[index].doc
  const workOf = (id: number) => works.find((w) => w.id === id)
  if (index === 0) {
    if (drawings === null) return <Empty>내 역할에서는 도면을 볼 수 없습니다.</Empty>
    if (drawings.length === 0) return <Empty>도면 파일 없이 부재 목록을 직접 넣은 주문입니다.</Empty>
    return (
      <Paper title={doc} right={drawings[0].file_name}>
        <DrawingImage fileId={drawings[0].cad_file_id} />
      </Paper>
    )
  }
  if (index === 1) {
    if (!members || members.length === 0) return <Empty>아직 부재 목록이 없습니다.</Empty>
    return (
      <Paper title={doc} right={`${num(members.length)}줄`}>
        <table>
          <thead>
            <tr>
              <th>이름</th>
              <th>규격</th>
              <th className="num">길이</th>
              <th className="num">수량</th>
            </tr>
          </thead>
          <tbody>
            {members.slice(0, MAX_ROWS).map((l, i) => (
              <tr key={`${l.name}-${i}`}>
                <td>{l.name}</td>
                <td style={{ color: colorOf(at.base, kindOf(l.spec)), fontWeight: 600 }}>
                  {kindOf(l.spec)} <span className="no">{l.spec}</span>
                </td>
                <td className="num">{num(l.length)}mm</td>
                <td className="num">{num(l.quantity)}개</td>
              </tr>
            ))}
          </tbody>
        </table>
        <More total={members.length} />
      </Paper>
    )
  }
  if (index === 2) {
    if (story.estimateHidden) return <Empty>견적 금액은 대표와 견적 담당만 볼 수 있습니다.</Empty>
    if (!estimate) return <Empty>아직 견적서가 없습니다.</Empty>
    const lines = estimateLines(estimate)
    const kinds = [...new Set(lines.map((l) => kindOf(l.spec)))]
    const sum = (values: (number | null)[]) => values.reduce<number>((total, v) => total + (v ?? 0), 0)
    return (
      <Paper title={doc} right={`${info.customer_name} 귀하 · ${fullDay(estimate.quote_date)}`}>
        <table>
          <thead>
            <tr>
              <th>품목</th>
              <th className="num">중량</th>
              <th className="num">금액</th>
            </tr>
          </thead>
          <tbody>
            {kinds.slice(0, 4).map((kind) => {
              const mine = lines.filter((l) => kindOf(l.spec) === kind)
              return (
                <tr key={kind}>
                  <td>
                    <Qty at={at} kind={kind} quantity={sum(mine.map((l) => l.quantity))} />
                  </td>
                  <td className="num">{num(sum(mine.map((l) => l.weight)))}kg</td>
                  <td className="num">{won(sum(mine.map((l) => l.amount)))}</td>
                </tr>
              )
            })}
            {(estimate.summary ?? [])
              // 부재 계는 위의 줄을 더한 값이라 다시 적지 않는다
              .filter((row) => row.key !== 'members')
              .map((row) => (
                <tr key={row.key} className={row.strong ? 'total' : undefined}>
                  <td>{row.label}</td>
                  <td className="num">{row.strong && at.weight !== null ? <span style={{ color: WEIGHT_COLOR }}>{num(at.weight)}kg</span> : ''}</td>
                  <td className="num">{won(row.amount)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </Paper>
    )
  }
  if (index === 3) {
    if (info.steps[3].state === 'skipped') return <Empty>수주 자료를 잇지 않고 작업지시를 만든 주문입니다.</Empty>
    if (sales.length === 0) return <Empty>아직 수주서가 없습니다.</Empty>
    return (
      <Paper title={doc} right={`${info.customer_name} · ${fullDay(sales[0].order_date)}`}>
        <table>
          <thead>
            <tr>
              <th>주문한 것</th>
              <th>도면번호</th>
              <th className="num">납기</th>
            </tr>
          </thead>
          <tbody>
            {sales.slice(0, MAX_ROWS).map((s) => (
              <tr key={s.line_no}>
                <td>
                  <Qty at={at} kind={s.item_name} quantity={Number(s.quantity)} />
                </td>
                <td>{s.drawing_no ?? '-'}</td>
                <td className="num">{day(s.due_date)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <More total={sales.length} />
      </Paper>
    )
  }
  if (works.length === 0) return <Empty>아직 {doc}가 없습니다.</Empty>
  if (index === 4) {
    return (
      <Paper title={doc} right={`${num(works.length)}장 · 납기 ${day(works[0].due_date)}`}>
        <table>
          <thead>
            <tr>
              <th>만들 것</th>
              <th>길이와 개수</th>
            </tr>
          </thead>
          <tbody>
            {works.slice(0, 4).map((w) => (
              <tr key={w.id}>
                <td>
                  <Qty at={at} kind={kindOf(w.spec_code ?? w.product_name)} quantity={w.lines.reduce((sum, l) => sum + Number(l.quantity), 0)} />
                  <div className="no">
                    {w.work_order_no} · {w.spec_code}
                  </div>
                </td>
                <td>
                  {w.lines.slice(0, 3).map((l, i) => (
                    <div key={`${l.name}-${i}`}>
                      {l.name} · {num(l.length_mm)}mm × {num(l.quantity)}개
                    </div>
                  ))}
                  {w.lines.length > 3 && <div className="no">외 {w.lines.length - 3}줄</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {works.length > 4 && <p className="no">외 {works.length - 4}장</p>}
      </Paper>
    )
  }
  if (index === 5) {
    const ends = [...traces.values()].flatMap((t) => t.processes.map((p) => p.ended_at ?? '')).sort()
    if (ends.length === 0) return <Empty>아직 생산 기록이 없습니다.</Empty>
    return (
      <Paper title={doc} right={ends[0] && info.steps[5].state === 'done' ?`${fullDay(ends.at(-1))}에 다 만듦` : `작업지시 ${num(works.length)}건`}>
        <table>
          <thead>
            <tr>
              <th>만든 것</th>
              <th>한 일</th>
              <th>쓴 코일</th>
            </tr>
          </thead>
          <tbody>
            {works.slice(0, 4).map((w) => {
              const trace = traces.get(w.id)
              const made = w.lines.filter((l) => l.is_produced).reduce((sum, l) => sum + Number(l.quantity), 0)
              return (
                <tr key={w.id}>
                  <td>
                    {made > 0 ? <Qty at={at} kind={kindOf(w.spec_code ?? w.product_name)} quantity={made} /> : kindOf(w.spec_code ?? w.product_name)}
                    <div className="no">{w.work_order_no}</div>
                  </td>
                  <td>
                    {(trace?.processes ?? []).map((p) => (
                      <div key={p.process_code} style={{ whiteSpace: 'nowrap' }}>
                        {p.ended_at ? <span className="ok">✓ {p.process_name}</span> : `${p.process_name} ${p.started_at ? '하는 중' : '-'}`}
                      </div>
                    ))}
                  </td>
                  <td>
                    {(trace?.materials ?? []).slice(0, 3).map((m) => (
                      <div key={m.lot_no} style={{ whiteSpace: 'nowrap' }}>
                        {m.lot_no}
                      </div>
                    ))}
                    {(trace?.materials ?? []).length === 0 && '-'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </Paper>
    )
  }
  if (index === 6) {
    if (!info.orders.some((o) => o.checks.some((c) => c.result !== null))) return <Empty>아직 검사 기록이 없습니다.</Empty>
    return (
      <Paper title={doc} right={`작업지시 ${num(works.length)}건`}>
        <table>
          <thead>
            <tr>
              <th>검사한 것</th>
              <th>검사</th>
              <th>결과</th>
            </tr>
          </thead>
          <tbody>
            {info.orders
              .flatMap((o) => o.checks.map((check) => ({ o, check })))
              .slice(0, 6)
              .map(({ o, check }) => {
                const when = traces.get(o.id)?.inspections.filter((i) => i.inspection_type === check.code).at(-1)?.inspected_at
                return (
                  <tr key={`${o.id}-${check.code}`}>
                    <td>
                      <span style={{ color: colorOf(at.base, kindOf(workOf(o.id)?.spec_code ?? '')), fontWeight: 700 }}>{kindOf(workOf(o.id)?.spec_code ?? o.product_name)}</span>{' '}
                      <span className="no">{o.work_order_no}</span>
                    </td>
                    <td>{check.name}</td>
                    <td>
                      {check.result === 'pass' ? <span className="ok">✓ 합격 {day(when)}</span> : check.result === 'fail' ? <span className="bad">불합격 {day(when)}</span> : '아직'}
                    </td>
                  </tr>
                )
              })}
          </tbody>
        </table>
      </Paper>
    )
  }
  if (shipments.length === 0) return <Empty>아직 출하 기록이 없습니다.</Empty>
  return (
    <Paper title={doc} right={info.customer_name}>
      <table>
        <thead>
          <tr>
            <th>보낸 것</th>
            <th>제품 LOT</th>
            <th className="num">출하한 날</th>
          </tr>
        </thead>
        <tbody>
          {shipments.slice(0, MAX_ROWS).map((s) => {
            const kind = kindOf(workOf(s.production_order_id)?.spec_code ?? '')
            return (
              <tr key={s.id}>
                <td>
                  {s.quantity === null ? kind : <Qty at={at} kind={kind} quantity={Number(s.quantity)} />}
                  <div className="no">{s.shipment_no}</div>
                </td>
                <td>{s.product_lot_no}</td>
                <td className="num">{s.shipped_at ? <span className="ok">✓ {day(s.shipped_at)}</span> : '아직'}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </Paper>
  )
}

// ---- 단계마다의 값 ------------------------------------------------------------------------------

// 서류 이름 아래에 작게 적는 번호
function numberOf(index: number, { story }: Linked): string {
  const { info, drawings, estimate, works, shipments } = story
  const range = (values: (string | null)[]) => {
    const found = values.filter((v): v is string => Boolean(v))
    return found.length > 2 ? `${found[0]} 외 ${found.length - 1}건` : found.join(', ')
  }
  if (index === 0 && drawings?.length === 0) return '도면 파일 없음'
  if (index === 0) return drawings?.[0] ?`${drawings[0].file_name}${drawings.length > 1 ? ` 외 ${drawings.length - 1}장` : ''}` : ''
  if (index === 1) return info.site_no
  if (index === 2) return estimate?.estimate_no ?? info.steps[2].detail
  if (index === 3) return info.steps[3].state === 'done' ? info.steps[3].detail : ''
  if (index === 7) return range(shipments.map((s) => s.shipment_no))
  const begun = index === 4 || info.orders.some((o) => (index === 5 ? story.traces.get(o.id)?.processes.length : o.checks.some((c) => c.result !== null)))
  return begun ? range(works.map((w) => w.work_order_no)) : ''
}

function values(index: number, at: Linked): ReactNode[] {
  const { story, amounts, weight } = at
  const { info, drawings, members, estimate, sales, works, traces, shipments } = story
  const sent = shipments.filter((s) => s.shipped_at !== null)
  const lots = [...new Set([...traces.values()].flatMap((t) => t.materials.map((m) => m.lot_no)))]
  const checks = info.orders.flatMap((o) => o.checks)
  switch (index) {
    case 0:
      if (!drawings || drawings.length === 0) return []
      return [
        <Value key="n" label="받은 도면">
          {num(drawings.length)}장
        </Value>,
        drawings.some((d) => d.member_line_count !== null) && (
          <Value key="l" label="도면에서 읽은 철재">
            {num(drawings.reduce((sum, d) => sum + (d.member_line_count ?? 0), 0))}줄
          </Value>
        ),
      ]
    case 1:
      return [...bigAmounts(at, amounts[1]), weight !== null && sameLines(estimate, members) && <Weight key="w" value={weight} big />]
    case 2:
      return estimate
        ? [
            <Value key="a" label="견적 금액(부가세 별도)">
              {won(estimate.total_amount)}
            </Value>,
            weight !== null && <Weight key="w" value={weight} big />,
          ]
        : []
    case 3:
      return sales.length > 0
        ? [
            ...bigAmounts(at, amounts[3]),
            <Value key="d" label="납기">
              {day(sales[0].due_date)}
            </Value>,
          ]
        : []
    case 4:
      return works.length > 0
        ? [
            ...bigAmounts(at, amounts[4]),
            weight !== null && sameLines(estimate, workLines(works)) ? (
              <Weight key="w" value={weight} big />
            ) : (
              <Value key="d" label="납기">
                {day(works[0].due_date)}
              </Value>
            ),
          ]
        : []
    case 5:
      return [
        ...bigAmounts(at, amounts[5]),
        lots.length > 0 && (
          <Value key="l" label="쓴 코일">
            {lots.length === 1 ? lots[0] : `${lots.length}개`}
          </Value>
        ),
      ]
    case 6:
      return checks.some((c) => c.result !== null)
        ? [
            <Value key="n" label="검사">
              {num(checks.length)}건
            </Value>,
            <Value key="p" label="합격">
              <span style={{ color: '#237804' }}>{num(checks.filter((c) => c.result === 'pass').length)}건</span>
            </Value>,
          ]
        : []
    default:
      return sent.length > 0
        ? [
            ...bigAmounts(at, amounts[7]),
            <Value key="d" label="출하한 날">
              {day(sent.at(-1)?.shipped_at)}
            </Value>,
          ]
        : []
  }
}

// 앞 서류에서 뒤 서류로 넘어간 값. 두 서류에 같은 값이 적혀 있을 때만 적는다
function carried(from: number, at: Linked): ReactNode {
  const { story, amounts, weight } = at
  const { info, members, drawings, estimate, works } = story
  const [left, right] = [amounts[from], amounts[from + 1]]
  const checks = info.orders.flatMap((o) => o.checks)
  if (from === 0) return drawings?.length && members?.length ? <span>철재 {num(members.length)}줄</span> : null
  if (from === 5) return right === null && checks.some((c) => c.result !== null) ? <span>만든 작업지시 {num(works.length)}건</span> : null
  if (from === 6) {
    const passed = checks.filter((c) => c.result === 'pass').length
    return passed > 0 && passed === checks.length ? <span className="ok">검사 {num(passed)}건 모두 합격</span> : null
  }
  if (!left || !right) return null
  const same: Amounts = new Map([...left].filter(([kind, quantity]) => right.get(kind) === quantity))
  const heavy = weight !== null && from === 1 && sameLines(estimate, members)
  return (
    <span className="chips">
      {same.size > 0 && <Chips at={at} amounts={same} />}
      {heavy && <Weight value={weight} />}
      {same.size < Math.max(left.size, right.size) && <span className="chip off">수량이 다른 것이 있습니다</span>}
    </span>
  )
}

function Side({ title, index, at, value, onGo }: { title: string; index: number; at: Linked; value: ReactNode; onGo: (index: number) => void }) {
  const state = at.story.info.steps[index].state
  return (
    <div className="story-side">
      <button type="button" onClick={() => onGo(index)} aria-label={`${title} ${STEPS[index].doc}`}>
        <h3>{title}</h3>
        <strong>{STEPS[index].doc}</strong>
        <span className="no">{numberOf(index, at) || (state === 'skipped' ? '잇지 않음' : state === 'done' ? '' : '아직 없음')}</span>
        {value && (
          <>
            <span className="no">넘어간 값</span>
            {value}
          </>
        )}
      </button>
    </div>
  )
}

function StepView({ index, at, onGo }: { index: number; at: Linked; onGo: (index: number) => void }) {
  const { info } = at.story
  const navigate = useNavigate()
  const text = STEPS[index]
  const state = info.steps[index].state
  // 도면 파일 없이 시작한 주문은 도면을 받았다고 말하지 않는다
  const done = state === 'done' && !(index === 0 && at.story.drawings?.length === 0)
  const todo = info.next
  return (
    <main className="story-main">
      {index === 0 ? (
        <div className="story-side">
          <div>
            <h3>어디서 왔나요</h3>
            <strong>{info.customer_name}</strong>
            <span className="no">거래처가 보냈습니다</span>
          </div>
        </div>
      ) : (
        <Side title="어디서 왔나요" index={index - 1} at={at} value={carried(index - 1, at)} onGo={onGo} />
      )}
      <article className={index === 0 ? 'story-card wide' : 'story-card'} aria-label={`${text.label} 단계`}>
        <div className="story-say">
          <h2>
            {text.doc}
            <span className="no">{numberOf(index, at)}</span>
          </h2>
          <p className="say">{done ? text.say : text.later}</p>
          <p className="who">
            <b>{text.who}</b>
            {text.what}
          </p>
          <div className="story-vals">{values(index, at)}</div>
          {state === 'now' && (
            <div className="story-todo" aria-label="지금 할 일">
              <strong>지금 할 일: {info.waiting ?? todo?.label ?? '-'}</strong>
              {!info.waiting && todo?.can_act && (
                <Button type="primary" size="large" onClick={() => void navigate(todo.link)}>
                  추천 · 그 화면으로 가기 →
                </Button>
              )}
              {!info.waiting && todo && !todo.can_act && <span className="no">다른 담당이 하는 일입니다.</span>}
            </div>
          )}
        </div>
        {paper(index, at)}
      </article>
      {index === SUMMARY - 1 ? (
        <div className="story-side">
          <div>
            <h3>어디로 이어지나요</h3>
            <strong>{info.customer_name}</strong>
            <span className="no">{done ? '거래처가 받습니다' : '출하하면 거래처로 갑니다'}</span>
          </div>
        </div>
      ) : (
        <Side title="어디로 이어지나요" index={index + 1} at={at} value={carried(index, at)} onGo={onGo} />
      )}
    </main>
  )
}

function Summary({ at, onGo }: { at: Linked; onGo: (index: number) => void }) {
  const me = useMe()
  const navigate = useNavigate()
  const { info, traces, shipments } = at.story
  const lots = new Map([...traces.values()].flatMap((t) => t.materials.map((m) => [m.lot_no, m] as const)))
  const sent = shipments.filter((s) => s.shipped_at !== null)
  const ask = info.also.find((l) => l.link.startsWith('/agt-01'))
  return (
    <section className="story-sum" aria-label="한 장 요약">
      <h2>도면에서 출하까지 이렇게 이어졌습니다</h2>
      <ol className="story-chain">
        {STEPS.map((step, index) => {
          const amounts = at.amounts[index]
          return (
            <li key={step.key}>
              <button type="button" onClick={() => onGo(index)}>
                <span className="icon">{step.icon}</span>
                <strong>{step.doc}</strong>
                <span className="no">{numberOf(index, at) || info.steps[index].detail}</span>
                {amounts && <Chips at={at} amounts={amounts} />}
              </button>
            </li>
          )
        })}
      </ol>
      <div className="story-facts">
        <div>
          <h3>어느 코일로 만들었나요</h3>
          {[...lots.values()].slice(0, 2).map((m) => (
            <div key={m.lot_no}>
              <b>{m.lot_no}</b>
              <div>
                {m.supplier_name} · {m.material_grade} {m.spec}
              </div>
              <div className="no">
                {fullDay(m.received_on)} 입고{m.latest_inspection === 'pass' ? ' · 입고검사 합격' : ''}
              </div>
            </div>
          ))}
          {lots.size === 0 && <span>코일 기록이 없습니다.</span>}
          {lots.size > 2 && <span className="no">외 {lots.size - 2}개</span>}
        </div>
        <div>
          <h3>언제 출하했나요</h3>
          <b>{fullDay(sent.at(-1)?.shipped_at)}</b>
          <div>{info.customer_name}에 보냈습니다</div>
          <div className="no">납기 {day(info.orders[0]?.due_date)}</div>
        </div>
        <div>
          <h3>더 궁금한 것은</h3>
          {ask && me.permissions.AGT !== undefined && (
            <button type="button" className="story-go main" onClick={() => void navigate(ask.link)}>
              AI에게 이 주문 물어보기
            </button>
          )}
        </div>
      </div>
    </section>
  )
}

// 모든 단계에서 똑같이 보이는 한 줄
function OrderLine({ at }: { at: Linked }) {
  const { info } = at.story
  const now = info.steps.find((s) => s.state === 'now')
  return (
    <section className="story-order" aria-label="지금 보는 주문">
      <div>
        <small>거래처</small>
        <b>{info.customer_name}</b>
      </div>
      <div className="site">
        <small>현장</small>
        <b title={info.title}>{info.title}</b>
      </div>
      <div>
        <small>무엇을 몇 개</small>
        {at.base ? <Chips at={at} amounts={at.base} /> : <b>아직 모름</b>}
      </div>
      <div>
        <small>총 중량</small>
        {at.weight === null ? (
          <b>-</b>
        ) : (
          <span className="chip" data-carry="중량" style={{ color: WEIGHT_COLOR, borderColor: WEIGHT_COLOR }}>
            {num(at.weight)}kg
          </span>
        )}
      </div>
      <div>
        <small>지금 상태</small>
        <b>{isFinished(info) ? '✓ 출하 끝남' : now ? `${now.label} 차례` : '-'}</b>
      </div>
    </section>
  )
}

const named = (choice: Choice) => `${choice.title} · ${choice.customer}`

export function StoryPage() {
  const me = useMe()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const { choices, loading, failed } = useChoices()
  const finished = [...choices.filter((c) => c.finished)].sort((a, b) => Number(b.title === FIRST) - Number(a.title === FIRST))
  const going = choices.filter((c) => !c.finished)

  // 주소의 주문과 단계. 새로 고쳐도 같은 곳이 열린다. 없으면 추천 주문의 첫 단계
  const wanted = Number(params.get('site'))
  const site = Number.isInteger(wanted) && wanted > 0 ? wanted : loading ? null : ((finished[0] ?? going[0])?.site ?? null)
  // 거래처 코드는 수주를 빨리 찾는 데만 쓴다. 목록을 읽은 뒤에 불러 두 번 읽지 않는다
  const story = useStory(loading ? null : site, choices.find((c) => c.site === site)?.customerCode)
  const info = story.data?.info
  const over = info !== undefined && isFinished(info)
  const last = over ? SUMMARY : SUMMARY - 1
  const nowIndex = info?.steps.findIndex((s) => s.state === 'now') ?? -1
  const asked = params.get('step')
  const step = Math.min(asked !== null && /^[1-9]$/.test(asked) ? Number(asked) - 1 : Math.max(nowIndex, 0), last)

  // 키를 빨리 눌러도 빠지지 않게, 화면이 다시 그려지기 전의 단계도 기억한다
  // (누르는 도중에 늦게 그려진 옛 단계로 되돌아가지 않게, 가려던 단계가 그려질 때까지는 덮어쓰지 않는다)
  const latest = useRef(step)
  const moving = useRef(false)
  useEffect(() => {
    if (moving.current && step !== latest.current) return
    moving.current = false
    latest.current = step
  }, [step])
  const go = useCallback(
    (index: number) => {
      if (site === null) return
      latest.current = Math.min(Math.max(index, 0), last)
      moving.current = true
      setParams({ site: String(site), step: String(latest.current + 1) }, { replace: true })
    },
    [site, last, setParams],
  )
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
      if (event.target instanceof HTMLInputElement) return
      if (event.key === 'ArrowRight') go(latest.current + 1)
      else if (event.key === 'ArrowLeft') go(latest.current - 1)
      else return
      event.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [go])

  const at = story.data ? link(story.data) : null
  const option = (c: Choice) => ({ value: c.site, label: c.finished ? `추천 · ${named(c)}` : `${named(c)} (${c.now} 차례)` })
  return (
    <div className="story">
      <style>{STYLE}</style>
      <header className="story-top">
        <CompanyBrand code={me.company_code} name={me.company_name} variant="header" />
        <h1>주문 따라가기</h1>
        <Select<number>
          className="pick"
          aria-label="주문 고르기"
          placeholder="주문 고르기"
          loading={loading}
          value={loading ? undefined : (site ?? undefined)}
          options={[
            ...(finished.length > 0 ? [{ label: '끝까지 간 주문', options: finished.map(option) }] : []),
            ...(going.length > 0 ? [{ label: '진행 중인 주문', options: going.map(option) }] : []),
          ]}
          onChange={(value) => {
            moving.current = false
            setParams({ site: String(value) })
            // 고른 뒤에는 화살표 키가 바로 단계를 넘기게 초점을 뗀다
            if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
          }}
        />
        <Button onClick={() => void navigate('/')}>첫 화면</Button>
      </header>
      {failed && <Alert type="error" showIcon title="주문 목록을 다 읽지 못했습니다. 새로 고쳐 주세요." />}
      {story.isError && <Alert type="error" showIcon title={errorMessage(story.error)} />}
      {!at && !story.isError && (loading || story.isLoading) && <Spin size="large" style={{ margin: 'auto' }} />}
      {!loading && site === null && <Empty>아직 볼 주문이 없습니다.</Empty>}
      {at && info && (
        <>
          <OrderLine at={at} />
          {step < SUMMARY && (
            <ol className="story-rail" aria-label="여덟 단계">
              {STEPS.map((s, index) => {
                const past = index < step && info.steps[index].state === 'done'
                return (
                  <li key={s.key} className={index === step ? 'here' : undefined}>
                    <button
                      type="button"
                      className={index === step ? 'here' : past ? 'past' : undefined}
                      aria-current={index === step ? 'step' : undefined}
                      onClick={() => go(index)}
                    >
                      {index === step ? s.icon : past ? '✓' : index + 1} {s.label}
                    </button>
                  </li>
                )
              })}
            </ol>
          )}
          {step === SUMMARY ? <Summary at={at} onGo={go} /> : <StepView key={`${site}-${step}`} index={step} at={at} onGo={go} />}
          <footer className="story-foot">
            <button type="button" className="story-go" disabled={step === 0} onClick={() => go(step - 1)}>
              ← 이전
            </button>
            {step < SUMMARY && (
              <a className="open" href={info.steps[step].link} target="_blank" rel="noopener">
                원래 화면 열기
              </a>
            )}
            <button type="button" className="story-go main" disabled={step === last} onClick={() => go(step + 1)}>
              {step === SUMMARY - 1 && over ? '한 장 요약 →' : '다음 →'}
            </button>
          </footer>
        </>
      )}
    </div>
  )
}
