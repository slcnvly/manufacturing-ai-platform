import { useMutation } from '@tanstack/react-query'
import { Alert, Button, Card, Form, Input, Typography } from 'antd'
import { Navigate, useLocation, useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type { Me } from '../api/types'
import { useAuth } from '../auth/context'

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

  if (me !== null) {
    return <Navigate to={target} replace />
  }

  return (
    <div style={{ display: 'flex', justifyContent: 'center', paddingTop: '15vh' }}>
      <Card style={{ width: 360 }}>
        <Typography.Title level={3} style={{ textAlign: 'center' }}>
          제조 업무 시스템
        </Typography.Title>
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
