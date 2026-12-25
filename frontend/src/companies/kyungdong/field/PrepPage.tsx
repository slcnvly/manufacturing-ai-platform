// 도면·자재: 시작하기 전에 이번 제작의 기준을 확인한다(PRC-01, INB-02).
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useJobRequest } from '../../../field/api'
import { ChecksDialog, DrawingApproveDialog, DrawingDialog, MaterialDialog, WorkStandardDialog } from '../../../field/dialogs'
import { numberText } from '../../../field/format'
import { BigButton, Card, FieldScreen, useDirectSave } from '../../../field/ui'
import type { JobPageProps } from '../../index'
import { jobSub } from './words'

type Open = 'drawing' | 'approve' | 'material' | 'checks' | 'standard' | null

export function PrepPage({ job, setup }: JobPageProps) {
  const navigate = useNavigate()
  const request = useJobRequest(job.id)
  const { saver, save, failed } = useDirectSave()
  const [open, setOpen] = useState<Open>(null)
  const close = () => setOpen(null)
  const left = job.remaining_start
  const checks = job.checks.filter((c) => c.stage === 'start')
  const parts = job.bom.filter((b) => b.part === job.card.part)
  const start = () =>
    save(async () => {
      await request('POST', '/start')
      void navigate(`/pop/jobs/${job.id}/work`)
    })
  return (
    <FieldScreen
      name={job.card.process_name}
      title="이번 제작의 기준을 확인하세요"
      sub={jobSub(job)}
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
              작업 기록으로 →
            </BigButton>
          ) : (
            <BigButton kind="main" disabled={left.length > 0 || saver.saving || !setup.can_write} onClick={start}>
              {saver.saving ? '저장하는 중…' : left.length > 0 ? `확인 필요 ${left.length}건` : '작업 시작'}
            </BigButton>
          )}
        </>
      }
    >
      <Card title="승인 도면 · BOM">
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
          도면과 부위별 BOM 보기
        </BigButton>
        {setup.can_approve_drawing && (
          <BigButton wide kind="plain" onClick={() => setOpen('approve')}>
            {job.drawing ? '다른 도면 · 개정으로 바꾸기' : '이번 제작에 쓸 도면 승인'}
          </BigButton>
        )}
        <div>
          부위 {job.card.part || '구분 없음'}
          {parts.length > 0 && ` · 연결 부품 ${parts.map((b) => `${b.item_name} ${numberText(b.quantity, b.unit)}`).join(', ')}`}
        </div>
        {checks.map((c) => (
          <div key={c.code} className={c.result === null ? 'pop-warn' : ''}>
            {c.label} · {c.result === null ? '확인 필요' : c.result === 'ok' ? '확인함' : `해당 없음 (${c.note})`}
          </div>
        ))}
      </Card>
      <Card tint title="투입 자재">
        {job.materials.length === 0 && <div className={job.needs_material ? 'pop-warn' : 'pop-muted'}>{job.needs_material ? '자재 LOT을 고르세요' : '고른 자재가 없습니다'}</div>}
        {job.materials.map((m) => (
          <div key={m.lot_no}>
            <b>{m.lot_no}</b>
            <br />
            {m.material_grade} · {m.spec}
            <br />
            <span className="pop-muted">
              Heat No. {m.heat_no ?? '기록 없음'} · MTC {m.mill_cert_no ?? '기록 없음'}
            </span>
          </div>
        ))}
        <BigButton kind="plain" wide className="pop-end" disabled={!setup.can_write} onClick={() => setOpen('material')}>
          자재 선택 · 대조
        </BigButton>
        <div className="pop-muted pop-small">잔재를 쓸 때도 원래 LOT 번호로 고르세요.</div>
      </Card>
      {open === 'drawing' && <DrawingDialog job={job} onClose={close} />}
      {open === 'approve' && <DrawingApproveDialog job={job} onClose={close} />}
      {open === 'material' && <MaterialDialog job={job} title="자재 선택 · 대조" onClose={close} />}
      {open === 'checks' && <ChecksDialog job={job} stage="start" title="준비 체크" onClose={close} />}
      {open === 'standard' && <WorkStandardDialog job={job} onClose={close} />}
    </FieldScreen>
  )
}
