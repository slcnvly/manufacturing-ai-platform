// 공정·초품: 초품 길이를 재서 적고, 이 공정의 생산·불량 수량을 넣는다(PRC-01).
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useJobRequest, useTicking } from '../../../field/api'
import { IssueDialog, MeasureDialog, PauseDialog, QuantityDialog, type EquipmentValue } from '../../../field/dialogs'
import { clock, duration, limitText, numberText, toMicro } from '../../../field/format'
import { BigButton, Card, FieldScreen, useDirectSave } from '../../../field/ui'
import type { JobPageProps } from '../../index'
import { useEquipment } from './equipment'
import { UNIT, jobSub, lengthText } from './words'

const FIRST_ITEM = '길이'

export function WorkPage({ job, setup }: JobPageProps) {
  const navigate = useNavigate()
  const request = useJobRequest(job.id)
  const { saver, save, failed } = useDirectSave()
  const equipment = useEquipment(job)
  const [open, setOpen] = useState<'pause' | 'issue' | 'measure' | 'quantity' | null>(null)
  // 수량 창에 미리 넣을 설비 값. 손으로 넣을 때는 null
  const [taken, setTaken] = useState<EquipmentValue | null>(null)
  const extra = useTicking(job.server_time)
  const close = () => setOpen(null)
  const closed = job.card.closed_at !== null
  const canWork = setup.can_write && !closed && !saver.saving
  const mine = job.people.find((p) => p.is_me)
  const measured = job.first_article.filter((m) => m.item_name === FIRST_ITEM).at(-1)
  const line = equipment.line
  const counted = line && line.quantity !== null && toMicro(line.quantity) !== null ? line : null
  const act = (name: string) => save(() => request('POST', `/${name}`))
  const byHand = () => {
    setTaken(null)
    setOpen('quantity')
  }
  // 누른 순간의 설비 값을 다시 읽어 창에 넣는다. 그 사이 끊겼으면 손 입력 창이 열린다
  const fromEquipment = async () => {
    const now = await equipment.reload()
    const value = now !== null && toMicro(now.quantity) !== null && now.collected_at !== null ? now : null
    setTaken(value ? { equipment_code: value.equipment_code, quantity: value.quantity as string, collected_at: value.collected_at as string } : null)
    setOpen('quantity')
  }
  const finish = () =>
    save(async () => {
      if (job.my_state === 'work' || job.my_state === 'pause') await request('POST', '/stop')
      void navigate(`/pop/jobs/${job.id}/finish`)
    })
  const limits = measured ? limitText({ ...measured, criterion: measured.criterion }) : ''
  const todo = [job.total_qty === null ? '생산 · 불량 수량 입력' : '', measured || (!job.line && job.order_lines.length === 0) ? '' : '초품 길이 측정'].filter(Boolean)
  return (
    <FieldScreen
      name={job.card.process_name}
      title={`${job.card.product_name} · ${job.card.process_name} 작업`}
      sub={`${jobSub(job)}${job.drawing ? ` · 도면 ${job.drawing.drawing_no} / ${job.drawing.revision}` : ''}`}
      actions={<BigButton onClick={() => void navigate(`/pop?process=${job.card.process_code}`)}>← 오늘 작업</BigButton>}
      failed={failed}
      notice={!closed && todo.length > 0 && `할 일: ${todo.join(', ')}`}
      footerColumns="1fr 1fr 2.2fr"
      footer={
        <>
          {job.my_state === 'pause' ? (
            <BigButton disabled={!canWork} onClick={() => act('resume')}>
              작업 재개
            </BigButton>
          ) : job.my_state === 'work' ? (
            <BigButton disabled={!canWork} onClick={() => setOpen('pause')}>
              일시중지 기록
            </BigButton>
          ) : (
            <BigButton disabled={!canWork} onClick={() => act('start')}>
              {job.my_state === 'none' ? '나도 이 작업 시작' : '작업 다시 시작'}
            </BigButton>
          )}
          <BigButton disabled={!setup.can_write || closed} onClick={() => setOpen('issue')}>
            불량 · 이상 기록
          </BigButton>
          {closed ? (
            <BigButton kind="main" onClick={() => void navigate(`/pop/jobs/${job.id}/finish`)}>
              마감한 작업입니다 · 결과 보기 →
            </BigButton>
          ) : (
            <BigButton kind="main" disabled={!canWork || job.total_qty === null} onClick={finish}>
              {saver.saving ? '저장하는 중…' : '현재 공정 실적 저장'}
            </BigButton>
          )}
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
        <Card tint testId="process-strip">
          <div>
            {setup.processes.filter((p) => job.process_codes.includes(p.code)).map((p, i) => (
              <span key={p.code} className={p.code === job.card.process_code ? '' : 'pop-muted'}>
                {i > 0 && ' → '}
                {p.code === job.card.process_code ? <b aria-current="step">{p.name}</b> : p.name}
              </span>
            ))}
          </div>
        </Card>
        <div className="pop-body" style={{ gridTemplateColumns: '1fr 1.03fr' }}>
          <Card title="초품 길이 확인" testId="first-article">
            <div className="pop-big">지시 길이 {lengthText(job)}</div>
            <div className="pop-muted">{limits ? `허용공차 ${limits}` : '등록된 허용공차 없음 · 승인 도면에서 확인하세요'}</div>
            <div className={measured ? 'pop-big' : 'pop-warn pop-big'}>{measured ? `실측 ${numberText(measured.value, measured.unit)}` : '실측값 입력 대기'}</div>
            <BigButton wide className="pop-end" disabled={!setup.can_write || closed} onClick={() => setOpen('measure')}>
              초품 측정값 입력
            </BigButton>
          </Card>
          <Card title="현재 공정 수량" testId="quantity">
            <div className="pop-big">작업 목표 {numberText(job.target_quantity, UNIT)}</div>
            {job.total_qty === null ? (
              <div>현재 수량 입력 대기</div>
            ) : (
              <div>
                총생산 {numberText(job.total_qty)} · 양품 {numberText(job.good_qty)} · 불량 {numberText(job.defect_qty)} · 검사 대기 {numberText(job.pending_qty)}
              </div>
            )}
            {line ? (
              <div data-testid="equipment-value">
                설비 값 · 수량 {numberText(line.quantity, UNIT)} · 속도 {line.speed ?? '-'} · 코일 {line.coil_code ?? '-'}
                <span className="pop-muted"> ({line.collected_at && clock(line.collected_at)})</span>
              </div>
            ) : (
              <div className="pop-muted">설비 값이 없습니다. 센 수량을 입력하세요.</div>
            )}
            <div className="pop-foot pop-end" style={{ gridTemplateColumns: counted ? '1fr 1fr' : '1fr' }}>
              {counted && (
                <BigButton wide kind="plain" disabled={!setup.can_write || closed || equipment.loading} onClick={() => void fromEquipment()}>
                  설비 값 확인하고 입력
                </BigButton>
              )}
              <BigButton wide disabled={!setup.can_write || closed} onClick={byHand}>
                생산 · 불량 수량 입력
              </BigButton>
            </div>
          </Card>
        </div>
        <div className="pop-muted pop-small">
          {mine ? `${mine.name} ${clock(mine.first_started_at)} 시작 · 작업 ${duration(mine.net_seconds + (mine.state === 'work' ? extra : 0))} · 중지 ${duration(mine.pause_seconds + (mine.state === 'pause' ? extra : 0))}` : '내 작업 기록이 없습니다.'}
          {mine?.state === 'pause' && <b className="pop-warn"> 중지 중 · {mine.pause_reason}</b>}
          {job.issue_note && ` · 기록: ${job.issue_note}`}
        </div>
      </div>
      {open === 'pause' && <PauseDialog job={job} setup={setup} onClose={close} />}
      {open === 'issue' && <IssueDialog job={job} title="불량 · 이상 기록" onClose={close} />}
      {open === 'measure' && <MeasureDialog job={job} title="초품 측정값 입력" item={FIRST_ITEM} unit="mm" hint={`지시 길이 ${lengthText(job)}`} onClose={close} />}
      {open === 'quantity' && <QuantityDialog job={job} equipment={taken} unit={UNIT} onClose={close} />}
    </FieldScreen>
  )
}
