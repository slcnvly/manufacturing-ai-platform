// 마감·적재: 수량을 확인하고 마감한다. 묶음·포장을 마감하면 양품 수량으로 제품 LOT이 생긴다(PRC-01, SHP-01).
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { pickCase, useCase, useGo } from '../../../components/currentCase'
import { ChecksDialog, CloseDialog, QuantityDialog } from '../../../field/dialogs'
import { numberText } from '../../../field/format'
import { BigButton, Card, FieldScreen } from '../../../field/ui'
import type { JobPageProps } from '../../index'
import { UNIT, goodLength, jobSub, lengthText } from './words'

export function FinishPage({ job, setup }: JobPageProps) {
  const navigate = useNavigate()
  const [open, setOpen] = useState<'quantity' | 'checks' | 'close' | null>(null)
  const close = () => setOpen(null)
  const closed = job.card.closed_at !== null
  const left = job.remaining_close
  const checks = job.checks.filter((c) => c.stage === 'close')
  const converted = goodLength(job)
  const makesLot = job.card.process_code === setup.lot_process
  const back = `/pop?process=${job.card.process_code}`
  // 마감한 뒤 이 주문에서 이어서 할 일(서버가 정한다). 없거나 권한이 없으면 오늘 작업으로 간다
  const goTo = useGo()
  const go = (link: string) => {
    if (orderCase) pickCase(orderCase.site_id)
    goTo(link)
  }
  const orderNo = job.card.work_order_no
  const orderCase = useCase(closed && orderNo ? { order: orderNo } : null).data
  const next = orderCase?.next
  // 절단을 따로 적지 않고 묶음·포장부터 하는 길(있을 때만)
  const other = orderCase?.also.find((link) => link.can_act)
  const cards = [
    { title: '총생산', value: job.total_qty, note: `${job.card.process_name} 공정 기준` },
    { title: '양품 판정', value: job.good_qty, note: '작업자가 확인한 수량' },
    { title: '불량', value: job.defect_qty, note: job.issue_note ?? '양품과 따로 보관하세요' },
    { title: '검사 대기', value: job.pending_qty, note: '양품에 넣지 않습니다' },
  ]
  return (
    <FieldScreen
      name="작업 마감"
      title="이번 작업의 수량을 확인하세요"
      sub={`${job.card.product_name} · ${jobSub(job)} · 절단 길이 ${lengthText(job)}`}
      actions={
        <>
          {!closed && <BigButton onClick={() => void navigate(`/pop/jobs/${job.id}/work`)}>← 공정 작업</BigButton>}
          <BigButton onClick={() => void navigate(back)}>오늘 작업</BigButton>
        </>
      }
      notice={!closed && left.length > 0 && `마감 전에 할 일 ${left.length}건: ${left.map((r) => r.label).join(', ')}`}
      footerColumns={closed && next?.can_act ? (other ? '1fr 1fr' : '1fr') : '1fr 1fr 2.2fr'}
      footer={
        closed && next?.can_act ? (
          <>
            {other && <BigButton onClick={() => go(other.link)}>{other.label}</BigButton>}
            <BigButton kind="main" onClick={() => go(next.link)}>
              다음: {next.label} →
            </BigButton>
          </>
        ) : (
        <>
          <BigButton disabled={!setup.can_write || closed} onClick={() => setOpen('quantity')}>
            수량 수정
          </BigButton>
          <BigButton disabled={!setup.can_write || closed || checks.length === 0} onClick={() => setOpen('checks')}>
            마킹 확인
          </BigButton>
          {closed ? (
            <BigButton kind="main" onClick={() => void navigate(back)}>
              마감했습니다 · 오늘 작업으로 →
            </BigButton>
          ) : (
            <BigButton kind="main" disabled={!setup.can_write || left.length > 0} onClick={() => setOpen('close')}>
              {left.length > 0 ? `확인 필요 ${left.length}건` : '마감 조건 확인 · 저장 →'}
            </BigButton>
          )}
        </>
        )
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        <div className="pop-body" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
          {cards.map((c) => (
            <Card key={c.title} title={<span className="pop-muted">{c.title}</span>}>
              <div className="pop-huge">{numberText(c.value, UNIT)}</div>
              <div className="pop-muted pop-end">{c.note}</div>
            </Card>
          ))}
        </div>
        <div className="pop-body" style={{ gridTemplateColumns: '1.67fr 1fr' }}>
          <Card tint title="양품 길이 환산" testId="good-length">
            {converted ? (
              <>
                <div className="pop-big">
                  {job.line ? `${numberText(job.good_qty)} × ${lengthText(job)}` : lengthText(job)} = {converted.meters} m
                </div>
                <div className="pop-muted">{converted.kilograms ? `단위중량 ${numberText(job.spec?.unit_weight_kg_per_m, 'kg/m')} → ${converted.kilograms} kg` : '등록된 단위중량이 없어 kg은 내지 않습니다'}</div>
              </>
            ) : (
              <div className="pop-muted">
                {job.line || (job.order_lines.length > 0 && job.good_qty === null)
                  ? '양품 수량을 넣으면 환산합니다'
                  : job.order_lines.length > 0
                    ? '양품이 지시 수량과 달라 길이 합계를 내지 않습니다'
                    : '작업지시에 길이가 없어 환산하지 않습니다'}
</div>
            )}
          </Card>
          <Card title="적재 · 출하" testId="stacking">
            {job.lot ? (
              <>
                <div>
                  제품 LOT <b>{job.lot.product_lot_no}</b>
                </div>
                <div>적재 위치 {job.lot.location_name ?? '기록 없음'}</div>
                <div className="pop-muted">{job.lot.shipped_at ? '출하함' : '출하 전 · 출하 검사 뒤 출하관리에서 확정합니다'}</div>
              </>
            ) : makesLot ? (
              <>
                <div className={setup.locations.length > 0 ? 'pop-warn' : 'pop-muted'}>{setup.locations.length > 0 ? '마감할 때 적재 위치를 고르세요' : '등록된 적재 위치가 없습니다'}</div>
                <div className="pop-muted">마감하면 양품 수량으로 제품 LOT이 생깁니다</div>
              </>
            ) : (
              <div className="pop-muted">제품 LOT은 {setup.processes.find((p) => p.code === setup.lot_process)?.name} 공정을 마감할 때 생깁니다</div>
            )}
            {checks.map((c) => (
              <div key={c.code} className={c.result === null ? 'pop-warn' : ''}>
                {c.label} · {c.result === null ? '확인 필요' : '확인함'}
              </div>
            ))}
          </Card>
        </div>
      </div>
      {open === 'quantity' && <QuantityDialog job={job} unit={UNIT} onClose={close} />}
      {open === 'checks' && <ChecksDialog job={job} stage="close" title="마킹 확인" onClose={close} />}
      {open === 'close' && (
        <CloseDialog
          job={job}
          setup={setup}
          title="마감 조건 확인"
          ask={`이 작업지시의 ${job.card.process_name} 공정이 모두 끝났나요? 만들 것이 남았으면 "아직 남았습니다"를 고르세요.`}
          onClose={close}
          onDone={close}
        >
          <div className="pop-big">
            양품 {numberText(job.good_qty, UNIT)} · 불량 {numberText(job.defect_qty, UNIT)} · 검사 대기 {numberText(job.pending_qty, UNIT)}
          </div>
        </CloseDialog>
      )}
    </FieldScreen>
  )
}
