// 현장 화면(/pop)의 주소. 사무실 화면의 틀(왼쪽 메뉴) 밖에서 전체 화면으로 열린다.
import { Result, Spin } from 'antd'
import type { ComponentType } from 'react'
import { Navigate, Route, Routes, useParams } from 'react-router'
import { errorMessage } from '../api/client'
import { useMe } from '../auth/context'
import { companyScreens, type CompanyFieldScreens, type JobPageProps } from '../companies'
import { useJob, useSetup } from './api'
import { FieldOrder, useRememberJob } from './lastJob'
import { TodayPage } from './TodayPage'
import type { FieldSetup } from './types'
import { BigButton, FieldScreen } from './ui'

function JobScreen({ setup, screens, page }: { setup: FieldSetup; screens: CompanyFieldScreens; page: 'PrepPage' | 'WorkPage' | 'FinishPage' }) {
  const id = Number(useParams().id)
  const query = useJob(id)
  if (query.isPending) return <Spin size="large" style={{ margin: 80 }} />
  if (query.isError) {
    return (
      <FieldScreen
        name="현장 작업"
        title="작업을 불러오지 못했습니다."
        sub={errorMessage(query.error)}
        footerColumns="1fr 1fr"
        footer={
          <>
            <BigButton onClick={() => window.history.back()}>← 뒤로</BigButton>
            <BigButton kind="main" onClick={() => void query.refetch()}>
              다시 불러오기
            </BigButton>
          </>
        }
      >
        <div />
      </FieldScreen>
    )
  }
  // 작업이 바뀌면 창과 입력값을 새로 시작한다
  return <OpenedJob key={id} job={query.data} setup={setup} Page={screens[page]} />
}

function OpenedJob({ job, setup, Page }: JobPageProps & { Page: ComponentType<JobPageProps> }) {
  useRememberJob(job.card)
  return (
    <FieldOrder order={job.card}>
      <Page job={job} setup={setup} />
    </FieldOrder>
  )
}

export function FieldApp() {
  const me = useMe()
  const screens = companyScreens(me.company_code).field
  const allowed = me.field_screens && screens !== undefined && me.permissions.PRC !== undefined
  if (!allowed) {
    return <Result status="403" title="현장 화면을 쓸 수 없습니다." subTitle="이 회사에서 쓰지 않거나 권한이 없습니다." />
  }
  return <FieldPages screens={screens} />
}

function FieldPages({ screens }: { screens: CompanyFieldScreens }) {
  const setup = useSetup()
  if (setup.isPending) return <Spin size="large" style={{ margin: 80 }} />
  if (setup.isError) {
    return <Result status="error" title="현장 화면을 불러오지 못했습니다." subTitle={errorMessage(setup.error)} />
  }
  const common = { setup: setup.data, screens }
  return (
    <Routes>
      <Route index element={<TodayPage {...common} />} />
      <Route path="jobs/:id/prep" element={<JobScreen {...common} page="PrepPage" />} />
      <Route path="jobs/:id/work" element={<JobScreen {...common} page="WorkPage" />} />
      <Route path="jobs/:id/finish" element={<JobScreen {...common} page="FinishPage" />} />
      <Route path="*" element={<Navigate to="/pop" replace />} />
    </Routes>
  )
}
