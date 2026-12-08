// 역할별 첫 화면: 로그인하면 내 역할이 지금 할 일이 묶음으로 보인다. 줄마다 바로 처리하러 가는 단추가 있다.
// 묶음과 줄은 서버(/flow/home)가 역할에 맞게 준다. 이 화면에는 회사별 값이 없다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Card, Col, Flex, Row, Typography } from 'antd'
import { useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import { useMe } from '../auth/context'
import { WorkBoard } from '../components/WorkBoard'

interface HomeRow {
  key: string
  label: string
  detail: string
  link: string
  action: string
}
interface HomeSection {
  key: string
  title: string
  empty: string
  total: number
  rows: HomeRow[]
  button_label: string
  button_link: string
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
  return (
    <Flex vertical gap={12}>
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
              title={`${section.title} ${section.total}건`}
              aria-label={section.title}
              style={{ height: '100%' }}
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
                {section.rows.map((row) => (
                  <Flex key={row.key} justify="space-between" align="center" gap={8} style={{ borderBottom: '1px solid #f5f5f5', paddingBottom: 6 }}>
                    <div style={{ minWidth: 0 }}>
                      <Typography.Text style={{ wordBreak: 'keep-all' }}>{row.label}</Typography.Text>
                      {row.detail && (
                        <>
                          <br />
                          <Typography.Text type="secondary">{row.detail}</Typography.Text>
                        </>
                      )}
                    </div>
                    <Button size="small" type={row.action === '보기' ? 'default' : 'primary'} ghost={row.action !== '보기'} onClick={() => void navigate(row.link)}>
                      {row.action}
                    </Button>
                  </Flex>
                ))}
                {section.total > section.rows.length && <Typography.Text type="secondary">… 외 {section.total - section.rows.length}건</Typography.Text>}
              </Flex>
            </Card>
          </Col>
        ))}
      </Row>
      <WorkBoard />
    </Flex>
  )
}
