// 현장 화면 첫 장: 오늘 작업(PRC-01). 공정 하나를 골라 진행 중·대기·오늘 완료를 본다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Spin } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router'
import { errorMessage } from '../api/client'
import type { CompanyFieldScreens } from '../companies'
import { fieldFetch, useStoreJob } from './api'
import { dateText, numberText } from './format'
import { FieldOrder, useLastJob } from './lastJob'
import type { FieldLine, FieldSetup, JobDetail, OrderCard, OrderChoices, Today } from './types'
import { BigButton, Card, FieldDialog, FieldScreen, TextField } from './ui'

type Tab = 'in_progress' | 'waiting' | 'done'
const TABS: { key: Tab; label: string }[] = [
  { key: 'in_progress', label: '진행 중' },
  { key: 'waiting', label: '대기' },
  { key: 'done', label: '완료' },
]

// 고른 작업을 어느 화면으로 열까: 검사 공정은 검사 화면, 시작했으면 기록 화면, 아니면 확인 화면
export function jobPath(card: { job_id: number | null; process_code: string; started: boolean }, setup: FieldSetup): string {
  const page = card.process_code === setup.inspection_process ? 'finish' : card.started ? 'work' : 'prep'
  return `/pop/jobs/${card.job_id}/${page}`
}

function placeOf(card: OrderCard): string {
  const parts = [card.part ? `부위 ${card.part}` : '', card.line_name ?? '', card.rework_seq > 0 ? `재작업 ${card.rework_seq}차` : '']
  return parts.filter(Boolean).join(' · ')
}

function cardTitle(card: OrderCard, words: CompanyFieldScreens['words']): string {
  return `${card.product_name} / ${words.jobNo} ${card.work_order_no ?? card.order_no}`
}

function cardDetail(card: OrderCard): string {
  const parts = [`수주 ${card.order_no}`, placeOf(card)]
  if (card.planned_quantity !== null) parts.push(`지시 ${numberText(card.planned_quantity)}`)
  if (card.due_date !== null) parts.push(`납기 ${dateText(card.due_date)}`)
  return parts.filter(Boolean).join(' · ')
}

export function TodayPage({ setup, screens }: { setup: FieldSetup; screens: CompanyFieldScreens }) {
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const process = setup.processes.find((p) => p.code === params.get('process'))?.code ?? setup.default_process
  const processName = setup.processes.find((p) => p.code === process)?.name ?? process
  const [picked, setPicked] = useState<Tab | null>(null)
  const [dialog, setDialog] = useState<'process' | 'search' | 'more' | null>(null)
  const [picking, setChoosing] = useState<OrderCard | null>(null)
  const last = useLastJob()
  // 주문의 진행 띠("다음: 현장 화면 ○○")로 오면 주소의 order(작업지시번호)의 작업을 연다.
  // 이미 열어 둔 작업이 있으면 그 화면으로 바로 가고, 없으면 고르는 창을 연다. 이 주소는 지나가는
  // 자리라 방문 기록에 남기지 않는다(뒤로 가면 온 곳으로 돌아간다)
  const wanted = params.get('order')
  const linked = useQuery({
    queryKey: ['field', 'linked', process, wanted],
    queryFn: () => fieldFetch<OrderCard[]>('/field/lookup', { query: { no: wanted ?? '', process_code: process } }),
    enabled: wanted !== null,
    // 다시 오면 그때의 작업을 새로 읽는다
    gcTime: 0,
    staleTime: Infinity,
  })
  const found = wanted === null ? undefined : linked.data
  const sameOrder = found !== undefined && found.length > 0 && found.every((c) => c.order_id === found[0].order_id)
  const choosing = picking ?? (sameOrder ? found[0] : null)
  const closeChoosing = () => {
    setChoosing(null)
    // 작업을 열어 이미 그 작업의 화면으로 옮겨 간 뒤에도 불린다. 그때 주소를 고치면 이 화면으로 되돌아온다
    if (wanted !== null && window.location.pathname === '/pop') setParams({ process }, { replace: true })
  }
  const query = useQuery({
    queryKey: ['field', 'today', process],
    queryFn: () => fieldFetch<Today>('/field/today', { query: { process_code: process } }),
    refetchOnWindowFocus: true,
  })
  const today = query.data
  const counts: Record<Tab, number> = {
    in_progress: today?.in_progress.length ?? 0,
    waiting: today?.waiting_total ?? 0,
    done: today?.done.length ?? 0,
  }
  // 하던 작업(없으면 하던 주문의 이 공정 작업)을 먼저 크게 보인다
  const left = [...(today?.in_progress ?? []), ...(today?.waiting ?? [])]
  const mine = last ? (left.find((c) => c.job_id !== null && c.job_id === last.job_id) ?? left.find((c) => c.order_id === last.order_id)) : undefined
  const working = mine !== undefined && (today?.in_progress.includes(mine) ?? false)
  // 고르지 않았으면 하던 작업이 있는 쪽을, 그것도 없으면 할 일이 있는 쪽을 먼저 연다
  const tab = picked ?? (mine ? (working ? 'in_progress' : 'waiting') : counts.in_progress > 0 ? 'in_progress' : 'waiting')
  const cards = today?.[tab] ?? []
  const current = mine && cards.includes(mine) ? mine : tab === 'in_progress' ? cards[0] : undefined
  const next = today?.waiting.find((c) => c !== current)
  const open = (card: OrderCard) => {
    if (card.job_id === null) setChoosing(card)
    else void navigate(jobPath(card, setup))
  }
  const first = (mine && mine.remaining.length > 0 ? mine : undefined) ?? today?.in_progress.find((c) => c.remaining.length > 0) ?? today?.waiting.find((c) => c.job_id !== null && c.remaining.length > 0)
  const row = (card: OrderCard) => (
    <button key={card.job_id ?? `o${card.order_id}`} type="button" className="pop-pick" onClick={() => open(card)}>
      <span>
        <b>{cardTitle(card, screens.words)}</b>
        <br />
        <span className="pop-muted">{cardDetail(card)}</span>
      </span>
      {card.job_id !== null && card.remaining.length > 0 && <span className="pop-warn">확인 필요 {card.remaining.length}건</span>}
      <span>{tab === 'done' ? '보기' : '열기'} →</span>
    </button>
  )
  // 주소의 번호로 이미 열어 둔 작업을 찾았다: 그 화면으로 바로 간다
  if (sameOrder && picking === null && found[0].job_id !== null) return <Navigate to={jobPath(found[0], setup)} replace />
  return (
    <FieldOrder order={last}>
    <FieldScreen
      name="현장 작업"
      title="오늘 할 일"
      sub={today ? `작업일 ${dateText(today.work_date)} · ${processName}` : processName}
      actions={
        <>
          <BigButton onClick={() => setDialog('process')}>공정 변경</BigButton>
          <BigButton onClick={() => setDialog('search')}>{screens.words.search}</BigButton>
        </>
      }
      notice={first && `확인할 일 ${first.remaining.length}건: ${first.work_order_no ?? first.order_no} · ${first.remaining.join(', ')}`}
      footerColumns="repeat(4, 1fr)"
      footer={
        <>
          <BigButton selected onClick={() => void query.refetch()}>
            오늘 작업
          </BigButton>
          <BigButton kind="plain" onClick={() => setDialog('process')}>
            공정 현황
          </BigButton>
          <BigButton kind="plain" onClick={() => setDialog('search')}>
            {screens.words.find}
          </BigButton>
          <BigButton kind="plain" onClick={() => setDialog('more')}>
            더 보기
          </BigButton>
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 18, minHeight: 0 }}>
        <div className="pop-row" role="tablist" aria-label="작업 상태">
          {TABS.map((t) => (
            <BigButton key={t.key} role="tab" aria-selected={tab === t.key} kind={tab === t.key ? 'main' : 'panel'} style={{ minWidth: 190 }} onClick={() => setPicked(t.key)}>
              {t.label} {counts[t.key]}
            </BigButton>
          ))}
        </div>
        {query.isPending && <Spin size="large" />}
        {query.isError && (
          <div className="pop-fail" role="alert">
            <span>불러오지 못했습니다. {errorMessage(query.error)}</span>
            <BigButton kind="plain" onClick={() => void query.refetch()}>
              다시 불러오기
            </BigButton>
          </div>
        )}
        {today && (
          <div className="pop-body" style={{ gridTemplateColumns: current ? '1.78fr 1fr' : '1fr' }}>
            {current ? (
              <>
                <div className="pop-list">
                  <Card title={`${tab === 'in_progress' ? '진행 중' : '하던 주문'} · ${current.process_name}`} testId="current-job">
                    <div className="pop-big">{cardTitle(current, screens.words)}</div>
                    <div>{cardDetail(current)}</div>
                    <BigButton kind="main" wide className="pop-end" onClick={() => open(current)}>
                      현재 작업 이어하기 →
                    </BigButton>
                  </Card>
                  {cards.filter((c) => c !== current).map(row)}
                </div>
                <Card tint title={<span className="pop-muted">다음 작업</span>} testId="next-job">
                  {next ? (
                    <>
                      <div className="pop-big">{next.product_name}</div>
                      <div>
                        {screens.words.jobNo} {next.work_order_no ?? next.order_no}
                      </div>
                      <div>{cardDetail(next)}</div>
                      <BigButton kind="plain" wide className="pop-end" onClick={() => open(next)}>
                        작업 내용 보기
                      </BigButton>
                    </>
                  ) : (
                    <div className="pop-muted">기다리는 작업이 없습니다.</div>
                  )}
                </Card>
              </>
            ) : cards.length > 0 ? (
              <div className="pop-list">{cards.map(row)}</div>
            ) : (
              <Card>
                <div className="pop-muted">{tab === 'done' ? '오늘 마친 작업이 없습니다.' : `${processName} 공정에 ${tab === 'waiting' ? '기다리는' : '진행 중인'} 작업이 없습니다.`}</div>
              </Card>
            )}
          </div>
        )}
      </div>
      {dialog === 'process' && (
        <ProcessDialog
          setup={setup}
          now={process}
          onClose={() => setDialog(null)}
          onPick={(code) => {
            setParams({ process: code })
            setPicked(null)
            setDialog(null)
          }}
        />
      )}
      {dialog === 'search' && (
        <SearchDialog
          title={screens.words.search}
          process={process}
          words={screens.words}
          onClose={() => setDialog(null)}
          onPick={(card) => {
            setDialog(null)
            open(card)
          }}
        />
      )}
      {/* 주소의 번호에 작업지시가 여럿이거나 하나도 없으면 찾기 창에 그대로 보인다 */}
      {found !== undefined && !sameOrder && picking === null && (
        <SearchDialog title={screens.words.search} process={process} words={screens.words} initial={wanted ?? ''} onClose={closeChoosing} onPick={open} />
      )}
      {dialog === 'more' && (
        <FieldDialog title="더 보기" onClose={() => setDialog(null)} width={560}>
          <BigButton wide onClick={() => void navigate('/')}>
            사무실 화면으로
          </BigButton>
        </FieldDialog>
      )}
      {choosing && <OpenDialog key={choosing.order_id} card={choosing} setup={setup} words={screens.words} passing={wanted !== null} onClose={closeChoosing} />}
    </FieldScreen>
    </FieldOrder>
  )
}

function ProcessDialog({ setup, now, onPick, onClose }: { setup: FieldSetup; now: string; onPick: (code: string) => void; onClose: () => void }) {
  // 공정마다 지금 몇 건인지도 함께 본다(공정 현황)
  const counts = useQuery({
    queryKey: ['field', 'today', 'all'],
    queryFn: async () => {
      const rows = await Promise.all(
        setup.processes.filter((p) => !p.outsourced).map((p) => fieldFetch<Today>('/field/today', { query: { process_code: p.code } })),
      )
      return Object.fromEntries(rows.map((t) => [t.process_code, t]))
    },
  })
  return (
    <FieldDialog title="공정 고르기" onClose={onClose}>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        {setup.processes
          .filter((p) => !p.outsourced)
          .map((p) => {
            const row = counts.data?.[p.code]
            return (
              <BigButton key={p.code} selected={p.code === now} onClick={() => onPick(p.code)} style={{ justifyContent: 'space-between' }}>
                <span>{p.name}</span>
                {row && (
                  <span className="pop-small pop-muted">
                    진행 {row.in_progress.length} · 대기 {row.waiting_total}
                  </span>
                )}
              </BigButton>
            )
          })}
      </div>
    </FieldDialog>
  )
}

// 번호 입력칸. 바코드 스캐너는 이 칸에 글자를 넣고 Enter를 보낸다.
function SearchDialog({ title, process, words, initial = '', onPick, onClose }: {
  title: string
  process: string
  words: CompanyFieldScreens['words']
  initial?: string
  onPick: (card: OrderCard) => void
  onClose: () => void
}) {
  const [text, setText] = useState(initial)
  const [asked, setAsked] = useState(initial)
  const found = useQuery({
    queryKey: ['field', 'lookup', process, asked],
    queryFn: () => fieldFetch<OrderCard[]>('/field/lookup', { query: { no: asked, process_code: process } }),
    enabled: asked !== '',
  })
  return (
    <FieldDialog title={title} onClose={onClose}>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 160px', gap: 14, alignItems: 'end' }}>
        <TextField label="번호 (스캔하거나 입력하세요)" value={text} onChange={setText} autoFocus maxLength={50} onEnter={() => setAsked(text.trim())} />
        <BigButton kind="main" disabled={text.trim() === ''} onClick={() => setAsked(text.trim())}>
          찾기
        </BigButton>
      </div>
      {found.isFetching && <Spin />}
      {found.isError && (
        <div className="pop-fail" role="alert">
          {errorMessage(found.error)}
        </div>
      )}
      {found.data?.length === 0 && <div className="pop-muted">같은 번호의 작업이 없습니다.</div>}
      <div className="pop-list">
        {found.data?.map((card) => (
          <button key={card.job_id ?? `o${card.order_id}`} type="button" className="pop-pick" onClick={() => onPick(card)}>
            <span>
              <b>{cardTitle(card, words)}</b>
              <br />
              <span className="pop-muted">{cardDetail(card)}</span>
            </span>
            <span>{card.job_id === null ? '고르기' : '이어하기'} →</span>
          </button>
        ))}
      </div>
    </FieldDialog>
  )
}

// 작업 고르기: 부위(BOM)나 작업지시 줄이 있으면 하나를 고른다. 고르면 확인 화면이 열린다.
// 고를 것이 없으면 창을 보이지 않고 바로 연다. passing = 지나가는 주소에서 열었다(방문 기록에 남기지 않는다)
function OpenDialog({ card, setup, words, passing, onClose }: {
  card: OrderCard
  setup: FieldSetup
  words: CompanyFieldScreens['words']
  passing: boolean
  onClose: () => void
}) {
  const navigate = useNavigate()
  const store = useStoreJob()
  const client = useQueryClient()
  const [part, setPart] = useState<string | null>(null)
  const [line, setLine] = useState<FieldLine | null>(null)
  const [rework, setRework] = useState(false)
  const inspecting = card.process_code === setup.inspection_process
  const choices = useQuery({
    queryKey: ['field', 'order', card.order_id, card.process_code],
    queryFn: () => fieldFetch<OrderChoices>(`/field/orders/${card.order_id}`, { query: { process_code: card.process_code } }),
  })
  const parts = choices.data?.parts ?? []
  const lines = inspecting ? [] : (choices.data?.lines ?? [])
  // 줄이 여럿이어도 고르지 않으면 작업지시 전체를 한 번에 하는 작업이다
  const ready = choices.isSuccess && (parts.length === 0 || part !== null)
  const openJob = async () => {
    const job = await fieldFetch<JobDetail>('/field/jobs', {
      method: 'POST',
      body: {
        production_order_id: card.order_id,
        process_code: card.process_code,
        part: part ?? '',
        work_order_line_id: line?.id ?? null,
        rework,
      },
    })
    store(job)
    await client.invalidateQueries({ queryKey: ['field', 'today'] })
    void navigate(jobPath(job.card, setup), { replace: passing })
  }
  const atOnce = setup.can_write && choices.data?.no_choice === true
  const started = useRef(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!atOnce || started.current) return
    started.current = true
    // 열지 못하면 창을 보인다. 다시 누르면 까닭이 나온다
    openJob().catch(() => setFailed(true))
  })
  if (choices.isPending || (atOnce && !failed)) return <Spin fullscreen description="작업을 여는 중…" />
  return (
    <FieldDialog
      title={`${card.process_name} · 작업 고르기`}
      onClose={onClose}
      save={setup.can_write ? { label: '이 작업 열기 →', disabled: !ready, action: openJob } : undefined}
    >
      <div className="pop-big">{cardTitle(card, words)}</div>
      <div className="pop-muted">{cardDetail(card)}</div>
      {choices.isError && (
        <div className="pop-fail" role="alert">
          {errorMessage(choices.error)}
        </div>
      )}
      {parts.length > 0 && (
        <>
          <div>어느 부위인가요?</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
            {parts.map((name) => (
              <BigButton key={name} selected={part === name} onClick={() => setPart(name)}>
                {name}
              </BigButton>
            ))}
          </div>
        </>
      )}
      {lines.length > 0 && (
        <>
          <BigButton wide selected={line === null} onClick={() => setLine(null)}>
            전체 {lines.length}줄을 한 번에 · {numberText(card.planned_quantity)}개
          </BigButton>
          <div className="pop-muted">한 줄씩 나누어 하려면 줄을 고르세요</div>
          <div className="pop-list" style={{ maxHeight: 300, overflowY: 'auto', padding: 3 }}>
            {lines.map((l) => (
              <button key={l.id} type="button" className={`pop-pick${line?.id === l.id ? ' is-selected' : ''}`} aria-pressed={line?.id === l.id} onClick={() => setLine(l)}>
                <span>
                  <b>{l.name}</b> · 길이 {numberText(l.length_mm, 'mm')} · {numberText(l.quantity)}개
                </span>
                {l.is_produced && <span className="pop-muted">생산 끝남</span>}
              </button>
            ))}
          </div>
        </>
      )}
      {!inspecting && setup.can_write && (
        <BigButton selected={rework} onClick={() => setRework((value) => !value)}>
          {rework ? '☑' : '☐'} 마감한 작업을 다시 합니다(재작업)
        </BigButton>
      )}
      {!setup.can_write && <div className="pop-warn">작업을 여는 권한이 없습니다.</div>}
    </FieldDialog>
  )
}
