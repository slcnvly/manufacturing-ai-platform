// 작업 한 건에 쓰는 입력 창(회사 화면이 골라 쓴다). 저장이 실패하면 창과 입력값이 그대로 남는다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Spin } from 'antd'
import { useEffect, useState, type ReactNode } from 'react'
import { apiFetchBlob, errorMessage } from '../api/client'
import { fieldFetch, useJobRequest } from './api'
import { limitText, microText, numberText, toMicro } from './format'
import type { CheckStage, FieldInspection, FieldMaterial, FieldSetup, JobDetail } from './types'
import { BigButton, FieldDialog, NumberPad, TextField, useDirectSave } from './ui'

interface Props {
  job: JobDetail
  onClose: () => void
}

const INCOMING: Record<string, string> = { pass: '입고검사 합격', fail: '입고검사 불합격' }

// ---- 도면과 부위 --------------------------------------------------------------------------

export function DrawingApproveDialog({ job, onClose }: Props) {
  const client = useQueryClient()
  const [no, setNo] = useState(job.drawing?.drawing_no ?? job.suggested_drawing_no ?? '')
  const [revision, setRevision] = useState(job.drawing?.revision ?? '')
  const [file, setFile] = useState<number | null>(job.drawing?.cad_file_id ?? (job.drawing_files.length === 1 ? job.drawing_files[0].cad_file_id : null))
  return (
    <FieldDialog
      title="이번 제작에 쓸 도면 승인"
      onClose={onClose}
      values={[no, revision, file]}
      save={{
        label: '이 도면으로 승인',
        disabled: no.trim() === '' || revision.trim() === '',
        action: async () => {
          await fieldFetch(`/field/orders/${job.card.order_id}/drawing`, {
            method: 'POST',
            body: { drawing_no: no.trim(), revision: revision.trim(), cad_file_id: file },
          })
          // 승인은 제작 건에 붙는다. 열려 있는 작업의 내용을 다시 읽는다
          await client.invalidateQueries({ queryKey: ['field'] })
        },
      }}
    >
      <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 16 }}>
        <TextField label="도면번호" value={no} onChange={setNo} />
        <TextField label="개정" value={revision} onChange={setRevision} maxLength={50} autoFocus />
      </div>
      {job.drawing_files.length > 0 && (
        <>
          <div className="pop-muted">도면 파일</div>
          <div className="pop-list" style={{ maxHeight: 260, overflowY: 'auto', padding: 3 }}>
            {job.drawing_files.map((f) => (
              <BigButton key={f.cad_file_id} wide selected={file === f.cad_file_id} onClick={() => setFile(file === f.cad_file_id ? null : f.cad_file_id)}>
                {f.file_name}
              </BigButton>
            ))}
          </div>
        </>
      )}
    </FieldDialog>
  )
}

function Preview({ fileId }: { fileId: number }) {
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  useEffect(() => {
    let made: string | null = null
    let gone = false
    apiFetchBlob(`/qte/cad-files/${fileId}/preview`)
      .then((blob) => {
        if (gone) return
        made = URL.createObjectURL(blob)
        setUrl(made)
      })
      .catch((error: unknown) => !gone && setFailed(errorMessage(error)))
    return () => {
      gone = true
      if (made !== null) URL.revokeObjectURL(made)
    }
  }, [fileId])
  if (failed !== null) return <div className="pop-muted">{failed}</div>
  if (url === null) return <Spin />
  return <img src={url} alt="도면 미리보기" style={{ width: '100%', maxHeight: '56vh', objectFit: 'contain', background: '#fff', border: '1px solid #e4ecef' }} />
}

export function DrawingDialog({ job, onClose, title = '도면과 부위별 BOM' }: Props & { title?: string }) {
  return (
    <FieldDialog title={title} onClose={onClose} width={1160}>
      <div>
        {job.drawing ? (
          <b>
            {job.drawing.drawing_no} / {job.drawing.revision}
          </b>
        ) : (
          <span className="pop-warn">승인된 도면이 없습니다.</span>
        )}
      </div>
      {job.drawing?.cad_file_id != null ? <Preview fileId={job.drawing.cad_file_id} /> : <div className="pop-muted">이 도면에 이어진 파일이 없습니다.</div>}
      {job.bom.length > 0 && (
        <div style={{ maxHeight: 280, overflowY: 'auto' }}>
          <table className="pop-table">
            <thead>
              <tr>
                <th>부위</th>
                <th>부품</th>
                <th>수량</th>
              </tr>
            </thead>
            <tbody>
              {job.bom.map((row, index) => (
                <tr key={index} style={row.part === job.card.part && row.part !== '' ? { fontWeight: 700 } : undefined}>
                  <td>{row.part || '-'}</td>
                  <td>{row.item_name}</td>
                  <td>{numberText(row.quantity, row.unit)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </FieldDialog>
  )
}

interface WorkStandardRow {
  id: number
  model_code: string
  step_no: number
  title: string
  procedure: string
  caution: string | null
}

// 이 공정의 작업표준(사무실의 작업표준관리에 등록한 것). 모델 이름이 붙은 줄은 그 모델에만 쓴다
export function WorkStandardDialog({ job, onClose }: Props) {
  const rows = useQuery({
    queryKey: ['field', 'work-standards', job.card.process_code],
    queryFn: () => fieldFetch<{ items: WorkStandardRow[] }>('/mst/work-standards', { query: { process_code: job.card.process_code } }),
  })
  return (
    <FieldDialog title={`${job.card.process_name} · 작업표준`} onClose={onClose}>
      {rows.isPending && <Spin />}
      {rows.isError && <div className="pop-fail">{errorMessage(rows.error)}</div>}
      {rows.data?.items.length === 0 && <div className="pop-muted">등록된 작업표준이 없습니다.</div>}
      <div className="pop-list" style={{ maxHeight: 480, overflowY: 'auto' }}>
        {rows.data?.items.map((row) => (
          <div key={row.id}>
            <b>
              {row.step_no}. {row.title}
              {row.model_code && ` (${row.model_code})`}
            </b>
            <div style={{ whiteSpace: 'pre-wrap' }}>{row.procedure}</div>
            {row.caution && <div className="pop-warn">주의: {row.caution}</div>}
          </div>
        ))}
      </div>
    </FieldDialog>
  )
}

// ---- 투입 자재 ----------------------------------------------------------------------------

function materialText(m: FieldMaterial): string {
  return [m.material_grade, m.spec, m.heat_no ? `Heat ${m.heat_no}` : '', m.mill_cert_no ? `MTC ${m.mill_cert_no}` : ''].filter(Boolean).join(' · ')
}

export function MaterialDialog({ job, onClose, title }: Props & { title: string }) {
  const request = useJobRequest(job.id)
  const [text, setText] = useState('')
  const [asked, setAsked] = useState('')
  const [picked, setPicked] = useState<FieldMaterial | null>(null)
  const [drop, setDrop] = useState<string | null>(null)
  const found = useQuery({
    queryKey: ['field', 'lots', asked],
    queryFn: () => fieldFetch<FieldMaterial[]>('/field/lots', { query: { q: asked } }),
  })
  const search = () => {
    setPicked(null)
    setAsked(text.trim())
  }
  // 번호를 찾기 전에는 최근에 들어온 자재를 보여 준다. 그때는 하나뿐이어도 저절로 고르지 않는다
  const lots = found.data ?? []
  const lot = picked ?? (asked !== '' && lots.length === 1 ? lots[0] : null)
  return (
    <FieldDialog
      title={title}
      onClose={onClose}
      values={[picked?.lot_no, drop]}
      save={{
        label: drop !== null ? `${drop} 빼기` : '이 자재로 투입',
        disabled: drop === null && (lot === null || lot.incoming_result === 'fail'),
        action: () =>
          drop !== null ? request('DELETE', `/materials/${encodeURIComponent(drop)}`) : request('POST', '/materials', { lot_no: lot?.lot_no }),
      }}
    >
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 160px', gap: 14, alignItems: 'end' }}>
        <TextField label="LOT 번호 (스캔하거나 입력하세요)" value={text} onChange={setText} autoFocus maxLength={50} onEnter={search} />
        <BigButton kind="main" disabled={text.trim() === ''} onClick={search}>
          찾기
        </BigButton>
      </div>
      {found.isFetching && <Spin />}
      {found.isError && <div className="pop-fail">{errorMessage(found.error)}</div>}
      {asked === '' && lots.length > 0 && <div className="pop-muted">최근에 들어온 자재(눌러서 고르세요)</div>}
      {asked !== '' && found.data?.length === 0 && <div className="pop-muted">같은 번호의 자재가 없습니다.</div>}
      <div className="pop-list" style={{ maxHeight: 300, overflowY: 'auto', padding: 3 }}>
        {lots.map((m) => (
          <button
            key={m.lot_no}
            type="button"
            className={`pop-pick${drop === null && lot?.lot_no === m.lot_no ? ' is-selected' : ''}`}
            onClick={() => {
              setPicked(m)
              setDrop(null)
            }}
          >
            <span>
              <b>{m.lot_no}</b>
              <br />
              <span className="pop-muted">{materialText(m)}</span>
            </span>
            <span className={m.incoming_result === 'fail' ? 'pop-warn' : 'pop-muted'}>{INCOMING[m.incoming_result ?? ''] ?? '입고검사 기록 없음'}</span>
          </button>
        ))}
      </div>
      {job.materials.length > 0 && (
        <>
          <div className="pop-muted">투입한 자재 (누르면 뺄 수 있습니다)</div>
          <div className="pop-row">
            {job.materials.map((m) => (
              <BigButton key={m.lot_no} selected={drop === m.lot_no} onClick={() => setDrop(drop === m.lot_no ? null : m.lot_no)}>
                {m.lot_no}
              </BigButton>
            ))}
          </div>
        </>
      )}
    </FieldDialog>
  )
}

// ---- 확인 항목 ----------------------------------------------------------------------------

export function ChecksDialog({ job, stage, title, onClose }: Props & { stage: CheckStage; title: string }) {
  const request = useJobRequest(job.id)
  const rows = job.checks.filter((c) => c.stage === stage)
  const [answers, setAnswers] = useState<Record<string, 'ok' | 'not_applicable'>>({})
  const [notes, setNotes] = useState<Record<string, string>>({})
  const changed = rows.filter((c) => answers[c.code] !== undefined)
  const missing = changed.some((c) => answers[c.code] === 'not_applicable' && !notes[c.code]?.trim())
  const pick = (code: string, value: 'ok' | 'not_applicable') => setAnswers((now) => ({ ...now, [code]: value }))
  return (
    <FieldDialog
      title={title}
      onClose={onClose}
      values={[answers, notes]}
      save={{
        label: '확인 저장',
        disabled: changed.length === 0 || missing,
        action: async () => {
          for (const c of changed) {
            await request('PUT', `/checks/${c.code}`, { result: answers[c.code], note: notes[c.code]?.trim() || null })
          }
        },
      }}
    >
      <div className="pop-list">
        {rows.map((c) => {
          const now = answers[c.code] ?? c.result
          return (
            <div key={c.code} style={{ display: 'grid', gap: 8 }}>
              <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                <span style={{ flex: 1 }}>
                  <b>{c.label}</b>
                  {c.checked_by && <span className="pop-muted pop-small"> · {c.checked_by}</span>}
                </span>
                <BigButton selected={now === 'ok'} onClick={() => pick(c.code, 'ok')}>
                  {now === 'ok' ? '☑' : '☐'} 확인
                </BigButton>
                {c.allow_not_applicable && (
                  <BigButton selected={now === 'not_applicable'} onClick={() => pick(c.code, 'not_applicable')}>
                    {now === 'not_applicable' ? '☑' : '☐'} 해당 없음
                  </BigButton>
                )}
              </div>
              {now === 'not_applicable' && (
                <TextField label="해당 없는 이유" value={notes[c.code] ?? c.note ?? ''} onChange={(value) => {
                  setNotes((old) => ({ ...old, [c.code]: value }))
                  pick(c.code, 'not_applicable')
                }} maxLength={500} />
              )}
            </div>
          )
        })}
      </div>
    </FieldDialog>
  )
}

// 확인 항목을 화면에서 바로 누른다: 한 번 누르면 "확인"으로 저장한다(창을 열지 않는다).
// 해당 없음으로 넘기거나 고치는 것은 창(ChecksDialog)에서 한다
export function CheckRows({ job, stage, canWrite }: { job: JobDetail; stage: CheckStage; canWrite: boolean }) {
  const request = useJobRequest(job.id)
  const { saver, save, failed } = useDirectSave()
  const closed = job.card.closed_at !== null
  return (
    <>
      {job.checks
        .filter((c) => c.stage === stage)
        .map((c) =>
          c.result === null && canWrite && !closed ? (
            <BigButton key={c.code} wide kind="plain" disabled={saver.saving} onClick={() => save(() => request('PUT', `/checks/${c.code}`, { result: 'ok', note: null }))}>
              ☐ {c.label} · 누르면 확인
            </BigButton>
          ) : (
            <div key={c.code} className={c.result === null ? 'pop-warn' : ''}>
              {c.result === null ? '' : '☑ '}
              {c.label} · {c.result === null ? '확인 필요' : c.result === 'ok' ? '확인함' : `해당 없음 (${c.note ?? ''})`}
            </div>
          ),
        )}
      {failed && (
        <div className="pop-fail" role="alert">
          <span>저장하지 못했습니다. {failed.message}</span>
        </div>
      )}
    </>
  )
}

// ---- 시간과 작업 내용 ---------------------------------------------------------------------

export function PauseDialog({ job, setup, onClose }: Props & { setup: FieldSetup }) {
  const request = useJobRequest(job.id)
  const [reason, setReason] = useState<string | null>(null)
  return (
    <FieldDialog
      title="왜 멈추나요?"
      onClose={onClose}
      values={reason}
      save={{ label: '중지 기록', disabled: reason === null, action: () => request('POST', '/pause', { reason_code: reason }) }}
    >
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 12 }}>
        {setup.pause_reasons.map((r) => (
          <BigButton key={r.code} selected={reason === r.code} onClick={() => setReason(r.code)}>
            {r.name}
          </BigButton>
        ))}
      </div>
    </FieldDialog>
  )
}

export function IssueDialog({ job, title, onClose }: Props & { title: string }) {
  const request = useJobRequest(job.id)
  const [note, setNote] = useState(job.issue_note ?? '')
  return (
    <FieldDialog title={title} onClose={onClose} values={note} save={{ label: '기록 저장', disabled: note.trim() === '', action: () => request('PATCH', '', { issue_note: note.trim() }) }}>
      <TextField label="무슨 일이 있었나요?" value={note} onChange={setNote} long autoFocus maxLength={500} />
    </FieldDialog>
  )
}

// 공수를 나중에 견적 기준으로 쓸 수 있게 함께 남기는 것: 설비 종류, 용량, 작업 종류, 완료 범위
export function WorkInfoDialog({ job, setup, onClose }: Props & { setup: FieldSetup }) {
  const request = useJobRequest(job.id)
  const [family, setFamily] = useState(job.product_family ?? '')
  const [size, setSize] = useState<Record<string, string>>({ size: job.size_value ? numberText(job.size_value).replace(/,/g, '') : '' })
  const [type, setType] = useState(job.work_type)
  const [scope, setScope] = useState(job.completed_scope)
  const body: Record<string, unknown> = {}
  if (family.trim() !== '' && family.trim() !== job.product_family) body.product_family = family.trim()
  if (toMicro(size.size) !== null && toMicro(size.size) !== toMicro(job.size_value)) body.size_value = size.size
  if (type !== null && type !== job.work_type) body.work_type = type
  if (scope !== null && scope !== job.completed_scope) body.completed_scope = scope
  return (
    <FieldDialog title="작업 내용 · 완료 범위" onClose={onClose} values={body} width={1040} save={{ label: '저장', disabled: Object.keys(body).length === 0, action: () => request('PATCH', '', body) }}>
      <NumberPad fields={[{ key: 'size', label: '용량', unit: job.size_unit ?? setup.size_unit }]} values={size} onChange={setSize}>
        <TextField label="설비 종류" value={family} onChange={setFamily} />
        {setup.work_types.length > 0 && (
          <div className="pop-field">
            <span>작업 종류</span>
            <div className="pop-row">
              {setup.work_types.map((t) => (
                <BigButton key={t.code} selected={type === t.code} onClick={() => setType(t.code)}>
                  {t.name}
                </BigButton>
              ))}
            </div>
          </div>
        )}
        {setup.completed_scopes.length > 0 && (
          <div className="pop-field">
            <span>완료 범위</span>
            <div className="pop-row">
              {setup.completed_scopes.map((name) => (
                <BigButton key={name} selected={scope === name} onClick={() => setScope(name)}>
                  {name}
                </BigButton>
              ))}
            </div>
          </div>
        )}
      </NumberPad>
    </FieldDialog>
  )
}

// ---- 수량과 측정 --------------------------------------------------------------------------

export interface EquipmentValue {
  equipment_code: string
  quantity: string
  collected_at: string
}

// 총생산 = 양품 + 불량 + 검사 대기. 맞지 않으면 저장할 수 없고 차이를 보여 준다.
// equipment가 있으면 설비가 센 수량을 총생산 칸에 미리 넣는다. 저장은 작업자가 누를 때만 한다.
export function QuantityDialog({ job, onClose, equipment, unit = '개' }: Props & { equipment?: EquipmentValue | null; unit?: string }) {
  const request = useJobRequest(job.id)
  const plain = (text: string | null) => (text === null ? '' : numberText(text).replace(/,/g, ''))
  const [values, setValues] = useState<Record<string, string>>({
    total: equipment ? plain(equipment.quantity) : plain(job.total_qty),
    good: plain(job.good_qty),
    defect: plain(job.defect_qty) || '0',
    pending: plain(job.pending_qty) || '0',
  })
  const parts = ['total', 'good', 'defect', 'pending'].map((key) => toMicro(values[key]))
  const filled = parts.every((value) => value !== null)
  const [total, good, defect, pending] = parts.map((value) => value ?? 0n)
  const gap = total - good - defect - pending
  return (
    <FieldDialog
      title="생산 · 불량 수량"
      onClose={onClose}
      values={values}
      width={1040}
      save={{
        label: '수량 저장',
        disabled: !filled || gap !== 0n,
        action: () =>
          request('PUT', '/quantity', {
            total_qty: values.total,
            good_qty: values.good,
            defect_qty: values.defect,
            pending_qty: values.pending,
            ...(equipment ? { equipment_code: equipment.equipment_code, equipment_collected_at: equipment.collected_at } : {}),
          }),
      }}
    >
      <NumberPad
        fields={[
          { key: 'total', label: '총생산', unit, hint: equipment ? '설비 값을 넣었습니다. 확인하거나 고친 뒤 저장하세요.' : undefined },
          { key: 'good', label: '양품', unit },
          { key: 'defect', label: '불량', unit },
          { key: 'pending', label: '검사 대기', unit },
        ]}
        values={values}
        onChange={setValues}
      >
        {/* 센 수량이 지시와 같을 때 숫자를 하나씩 누르지 않게 한다. 저장은 작업자가 누른다 */}
        {job.target_quantity !== null && !equipment && (
          <BigButton
            wide
            onClick={() => {
              const target = plain(job.target_quantity)
              setValues({ total: target, good: target, defect: '0', pending: '0' })
            }}
          >
            지시 수량 {numberText(job.target_quantity)}
            {unit} 모두 양품
          </BigButton>
        )}
      </NumberPad>
      {filled && gap !== 0n && (
        <div className="pop-notice" role="status" data-testid="quantity-gap">
          양품 + 불량 + 검사 대기가 총생산보다 {microText(gap < 0n ? -gap : gap)}
          {unit} {gap > 0n ? '모자랍니다' : '많습니다'}.
        </div>
      )}
    </FieldDialog>
  )
}

export function MeasureDialog({ job, onClose, title, item, unit, hint }: Props & { title: string; item: string; unit: string; hint?: string }) {
  const request = useJobRequest(job.id)
  const [values, setValues] = useState<Record<string, string>>({ value: '' })
  return (
    <FieldDialog
      title={title}
      onClose={onClose}
      values={values}
      width={980}
      save={{
        label: '측정값 저장',
        disabled: toMicro(values.value) === null,
        action: () => request('POST', '/first-article', { item_name: item, value: values.value, unit }),
      }}
    >
      <NumberPad fields={[{ key: 'value', label: item, unit, hint }]} values={values} onChange={setValues} />
    </FieldDialog>
  )
}

// ---- 검사 ---------------------------------------------------------------------------------

export function InspectionDialog({ job, onClose }: Props) {
  const request = useJobRequest(job.id)
  const [code, setCode] = useState<string | null>(null)
  const item = job.inspections.find((i) => i.code === code)
  if (item === undefined) {
    return (
      <FieldDialog title="어느 검사인가요?" onClose={onClose}>
        <div className="pop-list">
          {job.inspections.map((i) => (
            <button key={i.code} type="button" className="pop-pick" onClick={() => setCode(i.code)}>
              <span>
                <b>{i.name}</b>
              </span>
              <span className={i.applicability === 'undecided' ? 'pop-warn' : 'pop-muted'}>{inspectionState(i)}</span>
            </button>
          ))}
        </div>
      </FieldDialog>
    )
  }
  if (item.applicability === 'undecided' || item.applicability === 'not_applicable') {
    return <RequirementDialog item={item} onClose={onClose} save={(body) => request('PUT', `/requirements/${item.code}`, body)} />
  }
  return <ResultDialog key={item.code} item={item} onClose={onClose} save={(body) => request('POST', '/inspections', body)} />
}

export function inspectionState(item: FieldInspection): string {
  if (item.applicability === 'undecided') return '적용 여부 확인 필요'
  if (item.applicability === 'not_applicable') return '해당 없음'
  if (item.latest === null) return '검사 결과 입력 대기'
  return item.latest.result === 'pass' ? '합격' : '불합격'
}

// 이 제품에 적용하는 검사인지 먼저 정한다. 근거를 함께 남긴다
function RequirementDialog({ item, onClose, save }: { item: FieldInspection; onClose: () => void; save: (body: unknown) => Promise<unknown> }) {
  const [applies, setApplies] = useState<boolean | null>(null)
  const [basis, setBasis] = useState(item.basis ?? '')
  return (
    <FieldDialog
      title={`${item.name} · 이 제품에 적용하나요?`}
      onClose={onClose}
      values={[applies, basis]}
      save={{ label: '적용 여부 저장', disabled: applies === null || basis.trim() === '', action: () => save({ is_applicable: applies, basis: basis.trim() }) }}
    >
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        <BigButton selected={applies === true} onClick={() => setApplies(true)}>
          적용합니다
        </BigButton>
        <BigButton selected={applies === false} onClick={() => setApplies(false)}>
          해당 없습니다
        </BigButton>
      </div>
      <TextField label="근거 (검사계획·도면 번호 등)" value={basis} onChange={setBasis} maxLength={500} />
    </FieldDialog>
  )
}

function ResultDialog({ item, onClose, save }: { item: FieldInspection; onClose: () => void; save: (body: unknown) => Promise<unknown> }) {
  const [values, setValues] = useState<Record<string, string>>({})
  const [result, setResult] = useState<'pass' | 'fail' | null>(null)
  const [instrument, setInstrument] = useState(item.latest?.instrument ?? '')
  const [details, setDetails] = useState('')
  // 기준에 상한·하한이 있는 항목은 숫자로, 나머지는 기준 글을 보고 판정한다
  const measured = item.standards.filter((s) => s.lower_limit !== null || s.upper_limit !== null)
  const texts = item.standards.filter((s) => s.lower_limit === null && s.upper_limit === null)
  const body = {
    inspection_type: item.code,
    result,
    instrument: instrument.trim() || null,
    details: details.trim() || null,
    measurements: measured.filter((s) => toMicro(values[s.item_name]) !== null).map((s) => ({ item_name: s.item_name, value: values[s.item_name] })),
  }
  const missing = result === 'pass' && measured.some((s) => toMicro(values[s.item_name]) === null)
  const rest = (
    <>
      <TextField label="측정기" value={instrument} onChange={setInstrument} />
      <TextField label="메모" value={details} onChange={setDetails} maxLength={500} />
    </>
  )
  return (
    <FieldDialog title={`${item.name} · 검사 결과`} onClose={onClose} values={[values, result, instrument, details]} width={1040} save={{ label: '검사 결과 저장', disabled: result === null || missing, action: () => save(body) }}>
      {item.standards.length === 0 && <div className="pop-warn">등록된 승인 기준이 없습니다.</div>}
      {texts.map((s) => (
        <div key={s.item_name}>
          <b>{s.item_name}</b> · {s.criterion}
        </div>
      ))}
      {measured.length > 0 ? (
        <NumberPad allowMinus fields={measured.map((s) => ({ key: s.item_name, label: s.item_name, unit: s.unit, hint: `기준 ${limitText(s)}` }))} values={values} onChange={setValues}>
          {rest}
        </NumberPad>
      ) : (
        rest
      )}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        <BigButton selected={result === 'pass'} onClick={() => setResult('pass')}>
          합격
        </BigButton>
        <BigButton selected={result === 'fail'} onClick={() => setResult('fail')}>
          불합격
        </BigButton>
      </div>
      {missing && <div className="pop-warn">합격으로 저장하려면 기준이 있는 항목의 측정값을 모두 넣으세요.</div>}
    </FieldDialog>
  )
}

export function EvidenceDialog({ job, onClose }: Props) {
  const request = useJobRequest(job.id)
  const done = job.inspections.filter((i) => i.latest !== null)
  const [code, setCode] = useState<string | null>(done.length === 1 ? done[0].code : null)
  const [file, setFile] = useState<File | null>(null)
  return (
    <FieldDialog
      title="근거자료 첨부"
      onClose={onClose}
      values={file?.name}
      save={{
        label: '첨부',
        disabled: file === null || code === null,
        action: () => {
          const form = new FormData()
          form.append('file', file as File)
          form.append('inspection_type', code as string)
          return request('POST', '/evidence', form)
        },
      }}
    >
      {done.length === 0 && <div className="pop-warn">검사 결과를 먼저 저장한 뒤 근거자료를 붙이세요.</div>}
      <div className="pop-row">
        {done.map((i) => (
          <BigButton key={i.code} selected={code === i.code} onClick={() => setCode(i.code)}>
            {i.name}
          </BigButton>
        ))}
      </div>
      <label className="pop-field">
        <span>사진이나 성적서 (PDF, JPG, PNG)</span>
        <input className="pop-input" type="file" accept=".pdf,.jpg,.jpeg,.png" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
      </label>
      {done.flatMap((i) =>
        (i.latest?.files ?? []).map((f) => (
          <a key={f.id} href={`/api/field/evidence/${f.id}`} className="pop-pick" style={{ boxSizing: 'border-box', textDecoration: 'none' }}>
            <span>
              {i.name} · {f.file_name}
            </span>
            <span>내려받기</span>
          </a>
        )),
      )}
    </FieldDialog>
  )
}

// ---- 마감 ---------------------------------------------------------------------------------

export function CloseDialog({ job, setup, onClose, onDone, title, ask, children }: Props & {
  setup: FieldSetup
  onDone: () => void
  title: string
  // "이 공정이 모두 끝났나요?"의 설명
  ask: string
  children?: ReactNode
}) {
  const request = useJobRequest(job.id)
  // 작업지시 전체를 한 번에 한 작업의 양품이 지시 수량만큼 나왔으면 "모두 끝났습니다"를 미리 골라 둔다.
  // 모자라거나, 줄이나 부위로 나눈 작업이면 작업자가 고른다. 저장은 늘 작업자가 누른다
  const [good, target] = [toMicro(job.good_qty), toMicro(job.target_quantity)]
  const whole = job.line === null && job.card.part === ''
  const [processDone, setProcessDone] = useState<boolean | null>(whole && good !== null && target !== null && target > 0n && good >= target ? true : null)
  // 쌓는 곳이 하나뿐이면 고를 것이 없다
  const [location, setLocation] = useState<number | null>(setup.locations.length === 1 ? setup.locations[0].id : null)
  // 이 공정을 마감하면 제품 LOT이 생긴다: 적재 위치가 등록돼 있으면 하나를 골라야 한다
  const needsPlace = setup.lot_process !== '' && job.card.process_code === setup.lot_process && setup.locations.length > 0
  return (
    <FieldDialog
      title={title}
      onClose={onClose}
      values={[processDone, location]}
      save={{
        label: '마감 저장',
        disabled: processDone === null || (needsPlace && location === null),
        action: () => request('POST', '/close', { process_done: processDone, location_id: location }),
        done: onDone,
      }}
    >
      {children}
      {needsPlace && (
        <>
          <div>어디에 쌓았나요?</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12, maxHeight: 240, overflowY: 'auto', padding: 3 }}>
            {setup.locations.map((l) => (
              <BigButton key={l.id} selected={location === l.id} onClick={() => setLocation(l.id)}>
                {l.name}
              </BigButton>
            ))}
          </div>
        </>
      )}
      <div>{ask}</div>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        <BigButton selected={processDone === true} onClick={() => setProcessDone(true)}>
          모두 끝났습니다
        </BigButton>
        <BigButton selected={processDone === false} onClick={() => setProcessDone(false)}>
          아직 남았습니다
        </BigButton>
      </div>
    </FieldDialog>
  )
}
