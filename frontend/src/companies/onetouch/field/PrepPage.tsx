// 도면·코일: 시작하기 전에 이번 주문의 기준을 확인한다(PRC-01, INB-02).
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useJobRequest } from '../../../field/api'
import { ChecksDialog, DrawingApproveDialog, DrawingDialog, MaterialDialog, WorkStandardDialog } from '../../../field/dialogs'
import { numberText } from '../../../field/format'
import { BigButton, Card, FieldScreen, useDirectSave } from '../../../field/ui'
import type { JobPageProps } from '../../index'
import { useEquipment } from './equipment'
import { jobSub, lengthText } from './words'

type Open = 'drawing' | 'approve' | 'coil' | 'checks' | 'standard' | null

export function PrepPage({ job, setup }: JobPageProps) {
  const navigate = useNavigate()
  const request = useJobRequest(job.id)
  const { saver, save, failed } = useDirectSave()
  const equipment = useEquipment(job)
  const [open, setOpen] = useState<Open>(null)
  const close = () => setOpen(null)
  const left = job.remaining_start
  const checks = job.checks.filter((c) => c.stage === 'start')
  const start = () =>
    save(async () => {
      await request('POST', '/start')
      void navigate(`/pop/jobs/${job.id}/work`)
    })
  return (
    <FieldScreen
      name="작업 준비"
      title="이번 주문의 기준을 확인하세요"
      sub={`${job.card.product_name} · ${jobSub(job)} · ${job.card.process_name}`}
      actions={<BigButton onClick={() => void navigate(`/pop?process=${job.card.process_code}`)}>← 오늘 작업</BigButton>}
      bodyColumns="1.67fr 1fr"
      failed={failed}
      notice={left.length > 0 && `남은 확인 ${left.length}건: ${left.map((r) => r.label).join(', ')}`}
      footerColumns="1fr 1fr 2.2fr"
      footer={
        <>
          <BigButton onClick={() => setOpen('standard')}>작업표준 보기</BigButton>
          <BigButton disabled={!setup.can_write || checks.length === 0} onClick={() => setOpen('checks')}>
            준비 체크
          </BigButton>
          {job.card.started ? (
            <BigButton kind="main" onClick={() => void navigate(`/pop/jobs/${job.id}/work`)}>
              공정 작업으로 →
            </BigButton>
          ) : (
            <BigButton kind="main" disabled={left.length > 0 || saver.saving || !setup.can_write} onClick={start}>
              {saver.saving ? '저장하는 중…' : left.length > 0 ? `확인 필요 ${left.length}건` : '작업 시작'}
            </BigButton>
          )}
        </>
      }
    >
      <Card title="승인 도면">
        {job.drawing ? (
          <>
            <div className="pop-big">
              {job.drawing.drawing_no} / {job.drawing.revision}
            </div>
            <div className="pop-muted">승인 {job.drawing.approved_by}</div>
          </>
        ) : (
          <>
            <div className="pop-big">{job.suggested_drawing_no ?? '도면번호 없음'}</div>
            <div className="pop-warn">승인된 도면이 없습니다.</div>
          </>
        )}
        <BigButton wide onClick={() => setOpen('drawing')}>
          원본 도면 크게 보기
        </BigButton>
        {setup.can_approve_drawing && (
          <BigButton wide kind="plain" onClick={() => setOpen('approve')}>
            {job.drawing ? '다른 도면 · 개정으로 바꾸기' : '이번 주문에 쓸 도면 승인'}
          </BigButton>
        )}
        <div>절단 길이 {lengthText(job)}</div>
        {/* 도면에서 읽은 값은 담당자가 확정한 부재 목록의 것만 온다 */}
        <div>{job.is_punched === null ? '타공은 승인 도면에서 확인하세요' : job.is_punched ? '타공 있음 · 패턴과 방향은 승인 도면에서 확인하세요' : '타공 없음'}</div>
        {checks.map((c) => (
          <div key={c.code} className={c.result === null ? 'pop-warn' : ''}>
            {c.label} · {c.result === null ? '확인 필요' : '확인함'}
          </div>
        ))}
      </Card>
      <Card tint title="투입 코일">
        {job.materials.length === 0 && <div className={job.needs_material ? 'pop-warn' : 'pop-muted'}>{job.needs_material ? '코일 LOT을 고르세요' : '고른 코일이 없습니다'}</div>}
        {job.materials.map((m) => (
          <div key={m.lot_no}>
            <b>{m.lot_no}</b>
            <br />
            {m.material_grade} · {m.spec}
          </div>
        ))}
        {job.spec && (
          <div className="pop-muted">
            지시값 {job.spec.spec_code} · 두께 {numberText(job.spec.thickness, 'mm')}
          </div>
        )}
        {equipment.line?.coil_code && (
          <div data-testid="equipment-coil">
            설비 값 · 코일 {equipment.line.coil_code}
            {equipment.line.material_lot_no && ` (LOT ${equipment.line.material_lot_no})`}
          </div>
        )}
        <BigButton kind="plain" wide className="pop-end" disabled={!setup.can_write} onClick={() => setOpen('coil')}>
          코일 LOT 스캔
        </BigButton>
      </Card>
      {open === 'drawing' && <DrawingDialog job={job} title="원본 도면" onClose={close} />}
      {open === 'approve' && <DrawingApproveDialog job={job} onClose={close} />}
      {open === 'coil' && <MaterialDialog job={job} title="코일 LOT 스캔" onClose={close} />}
      {open === 'checks' && <ChecksDialog job={job} stage="start" title="준비 체크" onClose={close} />}
      {open === 'standard' && <WorkStandardDialog job={job} onClose={close} />}
    </FieldScreen>
  )
}
