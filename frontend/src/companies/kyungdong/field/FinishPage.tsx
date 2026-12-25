// 출하검사: 이 제품에 적용하는 검사만 보여 주고, 필수 검사가 끝나야 출하를 확정한다(SHP-03, SHP-01).
import { useState } from 'react'
import { Navigate, useNavigate } from 'react-router'
import { useJobRequest } from '../../../field/api'
import { ChecksDialog, EvidenceDialog, InspectionDialog, inspectionState } from '../../../field/dialogs'
import { limitText, numberText } from '../../../field/format'
import type { FieldInspection } from '../../../field/types'
import { BigButton, Card, FieldDialog, FieldScreen, useDirectSave } from '../../../field/ui'
import type { JobPageProps } from '../../index'
import { jobSub } from './words'

type Open = 'result' | 'evidence' | 'checks' | 'plan' | null

function standardText(item: FieldInspection): string {
  if (item.applicability === 'undecided') return '적용 여부 확인'
  if (item.standards.length === 0) return '등록된 기준 없음'
  return item.standards.map((s) => `${s.item_name} ${limitText(s)}`).join(', ')
}

function measuredText(item: FieldInspection): string {
  return (item.latest?.measurements ?? []).map((m) => `${m.item_name} ${numberText(m.value, m.unit)}`).join(', ')
}

export function FinishPage({ job, setup }: JobPageProps) {
  const navigate = useNavigate()
  const request = useJobRequest(job.id)
  const { saver, save, failed } = useDirectSave()
  const [open, setOpen] = useState<Open>(null)
  if (job.card.process_code !== setup.inspection_process) {
    return <Navigate to={`/pop/jobs/${job.id}/${job.card.started ? 'work' : 'prep'}`} replace />
  }
  const close = () => setOpen(null)
  const shipped = job.lot?.shipped_at != null
  const left = job.remaining_ship
  const shown = job.inspections.filter((i) => i.applicability !== 'not_applicable')
  const skipped = job.inspections.filter((i) => i.applicability === 'not_applicable')
  const unfinished = shown.filter((i) => i.latest?.result !== 'pass')
  const checks = job.checks.filter((c) => c.stage === 'ship')
  return (
    <FieldScreen
      name="품질검사"
      title={`${job.card.product_name} · 출하검사 확인`}
      sub={jobSub(job)}
      actions={<BigButton onClick={() => void navigate(`/pop?process=${job.card.process_code}`)}>← 오늘 작업</BigButton>}
      bodyColumns="1.78fr 1fr"
      failed={failed}
      notice={!shipped && left.length > 0 && `남은 일 ${left.length}건: ${left.map((r) => r.label).join(', ')}`}
      footerColumns="1fr 1fr 2.2fr"
      footer={
        <>
          <BigButton onClick={() => setOpen('plan')}>검사 기준 보기</BigButton>
          <BigButton disabled={!setup.can_inspect || shipped} onClick={() => setOpen('evidence')}>
            근거자료 첨부
          </BigButton>
          <BigButton kind="main" disabled={shipped || left.length > 0 || !setup.can_ship || saver.saving} onClick={() => save(() => request('POST', '/ship'))}>
            {saver.saving
              ? '저장하는 중…'
              : shipped
                ? '출하 확정함'
                : unfinished.length > 0
                  ? '필수 검사 미완료'
                  : left.length > 0
                    ? `확인 필요 ${left.length}건`
                    : setup.can_ship
                      ? '출하 확정'
                      : '출하 담당이 확정합니다'}
          </BigButton>
        </>
      }
    >
      <Card title="검사항목">
        <table className="pop-table" data-testid="inspection-table">
          <thead>
            <tr>
              <th>구분</th>
              <th>승인 기준</th>
              <th>실측 · 판정</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((i) => (
              <tr key={i.code}>
                <td>{i.name}</td>
                <td className={i.applicability === 'undecided' ? 'pop-warn' : ''}>{standardText(i)}</td>
                <td className={i.latest?.result === 'pass' ? '' : 'pop-warn'}>
                  {[i.applicability === 'undecided' ? '검사 대기' : inspectionState(i), measuredText(i)].filter(Boolean).join(' · ')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {skipped.length > 0 && <div className="pop-muted pop-small">이 제품에 적용하지 않는 검사: {skipped.map((i) => `${i.name}(${i.basis})`).join(', ')}</div>}
      </Card>
      <Card tint title="출하 준비">
        <div className={unfinished.length > 0 ? 'pop-warn' : ''}>{unfinished.length > 0 ? `필수 검사 미완료 ${unfinished.length}건` : '필수 검사를 마쳤습니다'}</div>
        {checks.map((c) => (
          <div key={c.code} className={c.result === null ? 'pop-warn' : ''}>
            {c.label} · {c.result === null ? '확인 필요' : '확인함'}
          </div>
        ))}
        {job.lot && (
          <div>
            출하번호 {job.lot.shipment_no}
            <br />
            제품 LOT {job.lot.product_lot_no}
          </div>
        )}
        <div className="pop-list pop-end">
          <BigButton kind="plain" wide disabled={!setup.can_write || shipped} onClick={() => setOpen('checks')}>
            성적서 · 포장 확인
          </BigButton>
          <BigButton kind="plain" wide disabled={!setup.can_inspect || shipped} onClick={() => setOpen('result')}>
            검사 결과 입력
          </BigButton>
        </div>
      </Card>
      {open === 'result' && <InspectionDialog job={job} onClose={close} />}
      {open === 'evidence' && <EvidenceDialog job={job} onClose={close} />}
      {open === 'checks' && <ChecksDialog job={job} stage="ship" title="성적서 · 포장 확인" onClose={close} />}
      {open === 'plan' && (
        <FieldDialog title="검사 기준" onClose={close}>
          {job.inspections.map((i) => (
            <div key={i.code}>
              <b>{i.name}</b> · {i.applicability === 'not_applicable' ? `해당 없음 (${i.basis})` : i.applicability === 'undecided' ? '적용 여부를 아직 정하지 않았습니다' : (i.basis ?? '늘 하는 검사')}
              {i.standards.length === 0 ? (
                <div className="pop-muted">등록된 기준 없음</div>
              ) : (
                i.standards.map((s) => (
                  <div key={s.item_name}>
                    {s.item_name}: {limitText(s)}
                    {s.criterion && limitText(s) !== s.criterion && ` · ${s.criterion}`}
                    {s.method && <span className="pop-muted"> · {s.method}</span>}
                  </div>
                ))
              )}
            </div>
          ))}
        </FieldDialog>
      )}
    </FieldScreen>
  )
}
