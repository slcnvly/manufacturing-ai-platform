// 역할별 첫 화면: 로그인하면 내 역할이 지금 할 일이 묶음으로 보인다. 줄마다 바로 처리하러 가는 단추가 있다.
// 묶음과 줄은 서버(/flow/home)가 역할에 맞게 준다. 이 화면에는 회사별 값이 없다.
import { PlayCircleFilled } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Card, Col, Flex, Row, Typography } from 'antd'
import { Fragment } from 'react'
import { useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import { useMe } from '../auth/context'
import { LATE_COLOR, WorkBoard } from '../components/WorkBoard'
import { ORDER_STORY_PATH, orderStoryFor } from '../companies'

interface HomeRow {
  key: string
  label: string
  detail: string
  link: string
  action: string
  // 예정일이 지난 줄
  late: boolean
}
interface HomeSection {
  key: string
  title: string
  // 'danger' = 묶음 전체가 지난 것(납기 지남)
  tone: string
  empty: string
  total: number
  rows: HomeRow[]
  button_label: string
  button_link: string
  // 무엇을 센 것인지(다른 화면의 숫자와 단위가 다를 때만)
  note: string
}
interface Home {
  today: string
  sections: HomeSection[]
}

export function HomePage() {
  const me = useMe()
  const navigate = useNavigate()
  const home = useQuery({ queryKey: ['flow', 'home'], queryFn: () => apiFetch<Home>('/flow/home') })
  const sections = home.data?.sections ?? []
  const story = orderStoryFor(me)
  return (
    <Flex vertical gap={12}>
      {story && (
        <Button type="primary" size="large" icon={<PlayCircleFilled />} style={{ alignSelf: 'flex-start', height: 52, fontSize: 20, fontWeight: 700 }} onClick={() => void navigate(ORDER_STORY_PATH)}>
          {story.label}
        </Button>
      )}
      <Flex justify="space-between" align="baseline" wrap gap={8}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          {me.display_name} 님이 지금 할 일
        </Typography.Title>
        <Typography.Text type="secondary">
          {me.role_name}
          {home.data ? ` · ${home.data.today}` : ''}
        </Typography.Text>
      </Flex>
      {home.isError && <Alert type="error" showIcon title={errorMessage(home.error)} />}
      <Row gutter={[12, 12]}>
        {sections.map((section) => (
          <Col key={section.key} xs={24} xl={sections.length > 2 ? 12 : 24 / Math.max(sections.length, 1)}>
            <Card
              size="small"
              title={
                <span style={section.tone === 'danger' && section.total > 0 ? { color: LATE_COLOR } : undefined}>
                  {section.title} {section.total}건
                </span>
              }
              aria-label={section.title}
              style={{ height: '100%', ...(section.tone === 'danger' && section.total > 0 ? { borderColor: LATE_COLOR } : {}) }}
              extra={
                section.button_label ? (
                  <Button size="small" type="primary" onClick={() => void navigate(section.button_link)}>
                    {section.button_label}
                  </Button>
                ) : null
              }
            >
              {section.rows.length === 0 && <Typography.Text type="secondary">{section.empty}</Typography.Text>}
              <Flex vertical gap={6}>
                {section.note && section.rows.length > 0 && <Typography.Text type="secondary">{section.note}</Typography.Text>}
                {/* 지난 줄은 "지난 예정"으로 따로 묶어 맨 위에 빨간색으로(묶음 전체가 지난 것이면 제목이 이미 말한다) */}
                {section.tone !== 'danger' && section.rows.some((row) => row.late) && (
                  <Typography.Text strong style={{ color: LATE_COLOR }} aria-label={`${section.title} 지난 예정`}>
                    지난 예정 {section.rows.filter((row) => row.late).length}건
                  </Typography.Text>
                )}
                {[...section.rows.filter((row) => row.late), ...section.rows.filter((row) => !row.late)].map((row, index, all) => (
                  <Fragment key={row.key}>
                    {section.tone !== 'danger' && !row.late && index > 0 && all[index - 1].late && <Typography.Text strong>오늘</Typography.Text>}
                    <Flex justify="space-between" align="center" gap={8} style={{ borderBottom: '1px solid #f5f5f5', paddingBottom: 6 }}>
                      <div style={{ minWidth: 0 }}>
                        <Typography.Text style={{ wordBreak: 'keep-all', ...(row.late ? { color: LATE_COLOR } : {}) }}>{row.label}</Typography.Text>
                        {row.detail && (
                          <>
                            <br />
                            <Typography.Text type="secondary" style={row.late ? { color: LATE_COLOR } : undefined}>
                              {row.detail}
                            </Typography.Text>
                          </>
                        )}
                      </div>
                      <Button size="small" type={row.action === '보기' ? 'default' : 'primary'} ghost={row.action !== '보기'} onClick={() => void navigate(row.link)}>
                        {row.action}
                      </Button>
                    </Flex>
                  </Fragment>
                ))}
                {section.total > section.rows.length && <Typography.Text type="secondary">… 외 {section.total - section.rows.length}건</Typography.Text>}
              </Flex>
            </Card>
          </Col>
        ))}
      </Row>
      {/* 첫 화면에서는 내 역할의 단계만 나온다(서버가 가른다). 단계가 없는 역할에게는 표를 그리지 않는다 */}
      <WorkBoard scope="home" />
    </Flex>
  )
}
