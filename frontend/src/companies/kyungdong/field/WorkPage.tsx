// 공수 기록: 사람마다 시작·중지·재개·종료를 남기고, 끝나면 작업 실적을 저장한다(PRC-01).
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useJobRequest, useTicking } from '../../../field/api'
import { CloseDialog, IssueDialog, PauseDialog, WorkInfoDialog } from '../../../field/dialogs'
import { clock, duration, manHours, numberText } from '../../../field/format'
import type { FieldPerson } from '../../../field/types'
import { BigButton, Card, FieldDialog, FieldScreen, useDirectSave } from '../../../field/ui'
import type { JobPageProps } from '../../index'
import { jobSub } from './words'

type Open = 'pause' | 'issue' | 'info' | 'close' | 'people' | null
const STATE = { work: '작업 중', pause: '중지', stopped: '종료' }

export function WorkPage({ job, setup }: JobPageProps) {
  const navigate = useNavigate()
  const request = useJobRequest(job.id)
  const { saver, save, failed } = useDirectSave()
  const [open, setOpen] = useState<Open>(null)
  const extra = useTicking(job.server_time)
  const close = () => setOpen(null)
  const closed = job.card.closed_at !== null
  // 일하는 중이면 경과·순작업이, 중지 중이면 경과·중지가 흐른다
  const shown = (p: FieldPerson) => ({
    elapsed: p.elapsed_seconds + (p.state === 'stopped' ? 0 : extra),
    pause: p.pause_seconds + (p.state === 'pause' ? extra : 0),
    net: p.net_seconds + (p.state === 'work' ? extra : 0),
  })
  const mine = job.people.find((p) => p.is_me)
  const me = mine ?? job.people[0]
  const times = me ? shown(me) : { elapsed: 0, pause: 0, net: 0 }
  const total = job.people.reduce((sum, p) => sum + shown(p).net, 0)
  const left = job.remaining_close
  const act = (name: string) => save(() => request('POST', `/${name}`))
  const canWork = setup.can_write && !closed && !saver.saving
  const needScope = !closed && job.completed_scope === null
  const type = setup.work_types.find((t) => t.code === job.work_type)?.name
  const facts = [job.product_family, job.size_value ? numberText(job.size_value, job.size_unit) : null, type].filter(Boolean).join(' · ')
  const todo = [...left.map((r) => r.label), ...(needScope ? ['완료 범위 고르기'] : [])]
  return (
    <FieldScreen
      name={job.card.process_name}
      title={`${job.card.part || job.card.product_name} ${job.card.process_name} · 작업 기록`}
      sub={`${jobSub(job)}${job.drawing ? ` · ${job.drawing.drawing_no} / ${job.drawing.revision}` : ''}`}
      actions={<BigButton onClick={() => void navigate(`/pop?process=${job.card.process_code}`)}>← 오늘 작업</BigButton>}
      failed={failed}
      notice={!closed && todo.length > 0 && `실적 저장 전에 할 일: ${todo.join(', ')}`}
      footerColumns="1fr 1fr 2.2fr"
      footer={
        <>
          {job.my_state === 'pause' ? (
            <BigButton disabled={!canWork} onClick={() => act('resume')}>
              작업 재개
            </BigButton>
          ) : (
            <BigButton disabled={!canWork || job.my_state !== 'work'} onClick={() => setOpen('pause')}>
              중지 기록
            </BigButton>
          )}
          <BigButton disabled={!setup.can_write || closed} onClick={() => setOpen('issue')}>
            불량 · 재작업
          </BigButton>
          {closed ? (
            <BigButton kind="main" onClick={() => void navigate(`/pop?process=${job.card.process_code}`)}>
              저장한 작업입니다 · 오늘 작업으로 →
            </BigButton>
          ) : job.my_state === 'work' || job.my_state === 'pause' ? (
            <BigButton kind="main" disabled={!canWork} onClick={() => act('stop')}>
              {saver.saving ? '저장하는 중…' : '내 작업 종료'}
            </BigButton>
          ) : (
            <BigButton kind="main" disabled={!canWork || todo.length > 0} onClick={() => setOpen('close')}>
              공수 확인 · 작업 실적 저장
            </BigButton>
          )}
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        <div className="pop-body" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
          <Card title={<span className="pop-muted">{mine || !me ? '경과 시간' : `경과 시간 · ${me.name}`}</span>} testId="elapsed">
            <div className="pop-huge">{duration(times.elapsed)}</div>
            <div className="pop-muted pop-end">
              {me ? `시작 ${clock(me.first_started_at)}${me.last_ended_at && me.state === 'stopped' ? ` · 종료 ${clock(me.last_ended_at)}` : ` · ${STATE[me.state]}`}` : '시작 기록이 없습니다'}
            </div>
          </Card>
          <Card title={<span className="pop-muted">중지 시간</span>} testId="paused">
            <div className="pop-huge">{duration(times.pause)}</div>
            <div className={`pop-end ${me?.state === 'pause' ? 'pop-warn' : 'pop-muted'}`}>{me?.state === 'pause' ? `중지 중 · ${me.pause_reason}` : '중지 기록의 합'}</div>
          </Card>
          <Card title={<span className="pop-muted">순작업 시간</span>} testId="net">
            <div className="pop-huge">{duration(times.net)}</div>
            <div className="pop-muted pop-end">경과 시간 − 중지 시간</div>
          </Card>
        </div>
        <div className="pop-body" style={{ gridTemplateColumns: '1.67fr 1fr' }}>
          <Card tint title="투입 공수" testId="man-hours">
            <div className="pop-big">
              {job.people.length}명 · {manHours(total)} 인시
            </div>
            <div className="pop-muted">{job.people.map((p) => `${p.name} ${duration(shown(p).net)}`).join(' + ') || '아직 시작한 사람이 없습니다'}</div>
            {job.standard_hours !== null && <div>표준 공수 {numberText(job.standard_hours, '시간')}</div>}
            <div className="pop-row pop-end">
              {(job.my_state === 'none' || job.my_state === 'stopped') && !closed && (
                <BigButton kind="plain" disabled={!canWork} onClick={() => act('start')}>
                  {job.my_state === 'none' ? '나도 이 작업 시작' : '작업 다시 시작'}
                </BigButton>
              )}
              <BigButton kind="plain" onClick={() => setOpen('people')}>
                사람별 기록 보기
              </BigButton>
            </div>
          </Card>
          <Card title="완료 범위">
            <div className={needScope ? 'pop-warn' : 'pop-big'}>{job.completed_scope ?? '완료 범위를 고르세요'}</div>
            <div className="pop-muted">{facts || '설비 종류 · 용량 · 작업 종류 없음'}</div>
            {job.issue_note && <div>기록: {job.issue_note}</div>}
            {!closed && (
              <BigButton wide className="pop-end" disabled={!setup.can_write} onClick={() => setOpen('info')}>
                작업 내용 · 완료 범위 고르기
              </BigButton>
            )}
          </Card>
        </div>
      </div>
      {open === 'pause' && <PauseDialog job={job} setup={setup} onClose={close} />}
      {open === 'issue' && <IssueDialog job={job} title="불량 · 재작업 기록" onClose={close} />}
      {open === 'info' && <WorkInfoDialog job={job} setup={setup} onClose={close} />}
      {open === 'people' && (
        <FieldDialog title="사람별 기록" onClose={close}>
          <table className="pop-table">
            <thead>
              <tr>
                <th>작업자</th>
                <th>시작</th>
                <th>경과</th>
                <th>중지</th>
                <th>순작업</th>
                <th>상태</th>
              </tr>
            </thead>
            <tbody>
              {job.people.map((p) => (
                <tr key={p.user_id}>
                  <td>{p.name}</td>
                  <td>{clock(p.first_started_at)}</td>
                  <td>{duration(shown(p).elapsed)}</td>
                  <td>{duration(shown(p).pause)}</td>
                  <td>{duration(shown(p).net)}</td>
                  <td>{STATE[p.state]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </FieldDialog>
      )}
      {open === 'close' && (
        <CloseDialog
          job={job}
          setup={setup}
          title="공수 확인 · 작업 실적 저장"
          ask={`이 제작번호의 ${job.card.process_name} 공정이 모두 끝났나요? 다른 부위가 남았으면 "아직 남았습니다"를 고르세요.`}
          onClose={close}
          onDone={() => void navigate(`/pop?process=${job.card.process_code}`)}
        >
          <div className="pop-big">
            투입 공수 {manHours(job.total_net_seconds)} 인시 ({job.people.length}명)
          </div>
          <div>
            {job.completed_scope}
            {facts && ` · ${facts}`}
          </div>
        </CloseDialog>
      )}
    </FieldScreen>
  )
}
