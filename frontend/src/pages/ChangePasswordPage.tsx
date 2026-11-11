import { useMutation } from '@tanstack/react-query'
import { Alert, App, Button, Card, Form, Input, Space, Typography } from 'antd'
import { useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import { useAuth, useMe } from '../auth/context'
import { DataEnvironmentBanner } from '../layout/DataEnvironmentBanner'
import { PASSWORD_HINT, passwordLengthRule } from './passwordRules'

interface ChangePasswordForm {
  current_password: string
  new_password: string
  confirm: string
}

export function ChangePasswordPage() {
  const me = useMe()
  const { refresh, logout } = useAuth()
  const navigate = useNavigate()
  const { message } = App.useApp()

  const change = useMutation({
    mutationFn: (values: ChangePasswordForm) =>
      apiFetch<void>('/auth/password', {
        method: 'POST',
        body: { current_password: values.current_password, new_password: values.new_password },
      }),
    onSuccess: async () => {
      message.success('비밀번호를 변경했습니다. 다른 기기의 로그인은 모두 종료되었습니다.')
      await refresh()
      void navigate('/', { replace: true })
    },
  })

  return (
    <>
      <DataEnvironmentBanner environment={me.data_environment} label={me.data_environment_label} />
      <div style={{ display: 'flex', justifyContent: 'center', paddingTop: '10vh' }}>
        <Card style={{ width: 420 }}>
          <Typography.Title level={4}>비밀번호 변경</Typography.Title>
          {me.must_change_password && (
            <Alert
              type="info"
              showIcon
              title="임시 비밀번호로 로그인했습니다. 계속하려면 새 비밀번호를 설정하세요."
              style={{ marginBottom: 16 }}
            />
          )}
          {change.isError && (
            <Alert type="error" showIcon title={errorMessage(change.error)} style={{ marginBottom: 16 }} />
          )}
          <Form<ChangePasswordForm> layout="vertical" onFinish={(values) => change.mutate(values)}>
            <Form.Item
              label="현재 비밀번호"
              name="current_password"
              rules={[{ required: true, message: '현재 비밀번호를 입력하세요.' }]}
            >
              <Input.Password autoComplete="current-password" />
            </Form.Item>
            <Form.Item
              label="새 비밀번호"
              name="new_password"
              extra={PASSWORD_HINT}
              rules={[{ required: true, message: '새 비밀번호를 입력하세요.' }, passwordLengthRule]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Form.Item
              label="새 비밀번호 확인"
              name="confirm"
              dependencies={['new_password']}
              rules={[
                { required: true, message: '새 비밀번호를 한 번 더 입력하세요.' },
                ({ getFieldValue }) => ({
                  validator: (_, value) =>
                    value === getFieldValue('new_password')
                      ? Promise.resolve()
                      : Promise.reject(new Error('새 비밀번호와 일치하지 않습니다.')),
                }),
              ]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Space>
              <Button type="primary" htmlType="submit" loading={change.isPending}>
                변경
              </Button>
              {me.must_change_password ? (
                <Button onClick={() => void logout()}>로그아웃</Button>
              ) : (
                <Button onClick={() => void navigate(-1)}>취소</Button>
              )}
            </Space>
          </Form>
        </Card>
      </div>
    </>
  )
}
