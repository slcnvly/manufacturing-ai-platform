import { useMutation, useQuery } from '@tanstack/react-query'
import { Alert, Button, Card, Form, Input, Tag, Typography } from 'antd'
import { Navigate, useLocation, useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type { Environment, Me } from '../api/types'
import { useAuth } from '../auth/context'
import { CompanyBrand } from '../layout/CompanyBrand'

interface LoginForm {
  login_id: string
  password: string
}

function redirectTarget(state: unknown): string {
  if (typeof state === 'object' && state !== null && 'from' in state) {
    const from = state.from
    if (typeof from === 'string' && from.startsWith('/') && from !== '/login') {
      return from
    }
  }
  return '/'
}

export function LoginPage() {
  const { me, setMe } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const target = redirectTarget(location.state)

  const login = useMutation({
    mutationFn: (values: LoginForm) =>
      // 로그인 실패(401)는 정상 응답이므로 전역 401 처리로 보내지 않는다.
      apiFetch<Me>('/auth/login', { method: 'POST', body: values, notifyAuthError: false }),
    onSuccess: (result) => {
      setMe(result)
      void navigate(target, { replace: true })
    },
  })

  // 계정은 회사 × 데이터 종류(DB)마다 따로다. 어느 환경인지 서버에서 받아 크게 보여 준다.
  const environment = useQuery({
    queryKey: ['auth', 'environment'],
    queryFn: () => apiFetch<Environment>('/auth/environment', { notifyAuthError: false }),
    retry: false,
  })

  if (me !== null) {
    return <Navigate to={target} replace />
  }

  return (
    <div
      style={{
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'flex-start',
        boxSizing: 'border-box',
        minHeight: '100vh',
        padding: '15vh 16px 24px',
        background: '#f5f5f5',
      }}
    >
      <Card style={{ width: '100%', maxWidth: 360, boxShadow: '0 4px 24px rgba(0, 0, 0, 0.06)' }}>
        <CompanyBrand name={environment.data?.company_name ?? ''} variant="login" />
        <div style={{ textAlign: 'center', marginBottom: 16 }} data-testid="login-environment">
          {environment.data ? (
            <>
              {/* 2026-12-23 PM 결정: 데이터 종류는 실제 환경에서만 표시한다 */}
              {environment.data.data_kind === 'real' && (
                <Tag color="blue" style={{ fontSize: 16, padding: '4px 12px' }}>
                  실제 데이터
                </Tag>
              )}
              <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
                계정은 환경마다 따로입니다. 다른 환경의 계정으로는 로그인할 수 없습니다.
              </Typography.Paragraph>
            </>
          ) : environment.isError ? (
            <Alert
              type="warning"
              showIcon
              title="서버에 연결할 수 없어 어느 환경인지 확인하지 못했습니다."
            />
          ) : (
            <Typography.Text type="secondary">환경 확인 중…</Typography.Text>
          )}
        </div>
        {login.isError && (
          <Alert type="error" showIcon title={errorMessage(login.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<LoginForm> layout="vertical" onFinish={(values) => login.mutate(values)}>
          <Form.Item
            label="아이디"
            name="login_id"
            rules={[{ required: true, message: '아이디를 입력하세요.' }]}
          >
            <Input autoComplete="username" autoFocus />
          </Form.Item>
          <Form.Item
            label="비밀번호"
            name="password"
            rules={[{ required: true, message: '비밀번호를 입력하세요.' }]}
          >
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={login.isPending}>
            로그인
          </Button>
        </Form>
      </Card>
    </div>
  )
}
