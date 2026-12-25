// ADM-01 사용자 관리: 목록, 추가, 수정(이름·역할·활성), 비밀번호 재설정. 삭제 대신 비활성화.
import { PlusOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Switch,
  Table,
  Tag,
} from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { accountName } from '../api/account'
import { apiFetch, errorMessage } from '../api/client'
import type { Role, UserRow } from '../api/types'
import { useMe } from '../auth/context'
import { PageTitle } from '../components/PageTitle'
import { PASSWORD_HINT, passwordLengthRule } from './passwordRules'

const USERS_KEY = ['admin', 'users'] as const
const ROLES_KEY = ['admin', 'roles'] as const

interface CreateForm {
  login_id: string
  display_name: string
  role: string
  password: string
}

interface EditForm {
  display_name: string
  role: string
  is_active: boolean
}

interface ResetForm {
  new_password: string
}

type Dialog = { kind: 'create' } | { kind: 'edit'; user: UserRow } | { kind: 'reset'; user: UserRow }

export function UsersPage() {
  const me = useMe()
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [dialog, setDialog] = useState<Dialog | null>(null)

  const users = useQuery({ queryKey: USERS_KEY, queryFn: () => apiFetch<UserRow[]>('/admin/users') })
  const roles = useQuery({ queryKey: ROLES_KEY, queryFn: () => apiFetch<Role[]>('/admin/roles') })
  const roleName = (code: string) => roles.data?.find((r) => r.code === code)?.name ?? code
  const roleOptions = (roles.data ?? []).map((r) => ({ value: r.code, label: r.name }))

  const close = () => setDialog(null)
  const done = (text: string) => {
    message.success(text)
    close()
    void queryClient.invalidateQueries({ queryKey: USERS_KEY })
  }

  const create = useMutation({
    mutationFn: (values: CreateForm) => apiFetch<UserRow>('/admin/users', { method: 'POST', body: values }),
    onSuccess: () => done('사용자를 추가했습니다. 첫 로그인 때 비밀번호를 바꾸게 됩니다.'),
  })
  const edit = useMutation({
    mutationFn: ({ id, values }: { id: number; values: EditForm }) =>
      apiFetch<UserRow>(`/admin/users/${id}`, { method: 'PATCH', body: values }),
    onSuccess: () => done('사용자 정보를 저장했습니다.'),
  })
  const reset = useMutation({
    mutationFn: ({ id, values }: { id: number; values: ResetForm }) =>
      apiFetch<void>(`/admin/users/${id}/reset-password`, { method: 'POST', body: values }),
    onSuccess: () => done('임시 비밀번호를 설정했습니다. 해당 사용자의 기존 로그인은 모두 종료되었습니다.'),
  })
  const unlock = useMutation({
    mutationFn: (id: number) => apiFetch<void>(`/admin/users/${id}/unlock-login`, { method: 'POST' }),
    onSuccess: () => done('로그인 잠금을 풀었습니다. 비밀번호는 그대로입니다.'),
    onError: (error) => {
      message.error(errorMessage(error))
      void queryClient.invalidateQueries({ queryKey: USERS_KEY })
    },
  })

  const columns: TableColumnsType<UserRow> = [
    { title: '아이디', dataIndex: 'login_id', render: (loginId: string) => accountName(loginId) },
    { title: '이름', dataIndex: 'display_name' },
    { title: '역할', dataIndex: 'role', render: (role: string) => roleName(role) },
    {
      title: '상태',
      key: 'status',
      render: (_, u) => (
        <Space size={4} wrap>
          {u.is_active ? <Tag color="green">활성</Tag> : <Tag>비활성</Tag>}
          {u.must_change_password && <Tag color="orange">비밀번호 변경 필요</Tag>}
          {u.login_locked && <Tag color="red">로그인 잠김</Tag>}
        </Space>
      ),
    },
    {
      title: '수정 시각',
      dataIndex: 'updated_at',
      render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm'),
    },
    {
      title: '',
      key: 'actions',
      render: (_, u) => (
        <Space>
          <Button size="small" onClick={() => setDialog({ kind: 'edit', user: u })}>
            수정
          </Button>
          <Button
            size="small"
            disabled={u.id === me.id}
            title={u.id === me.id ? '본인 비밀번호는 비밀번호 변경 화면에서 바꿉니다.' : undefined}
            onClick={() => setDialog({ kind: 'reset', user: u })}
          >
            비밀번호 재설정
          </Button>
          {u.login_locked && (
            <Button
              size="small"
              loading={unlock.isPending && unlock.variables === u.id}
              onClick={() => unlock.mutate(u.id)}
            >
              잠금 해제
            </Button>
          )}
        </Space>
      ),
    },
  ]

  const activeMutation = dialog?.kind === 'create' ? create : dialog?.kind === 'edit' ? edit : reset

  return (
    <>
      <Space style={{ width: '100%', justifyContent: 'space-between', marginBottom: 16 }}>
        <PageTitle />
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setDialog({ kind: 'create' })}>
          사용자 추가
        </Button>
      </Space>
      {users.isError && <Alert type="error" showIcon title={errorMessage(users.error)} />}
      <Table<UserRow>
        rowKey="id"
        columns={columns}
        dataSource={users.data}
        loading={users.isPending}
        pagination={false}
      />

      <Modal
        open={dialog !== null}
        title={
          dialog?.kind === 'create'
            ? '사용자 추가'
            : dialog?.kind === 'edit'
              ? `사용자 수정 — ${accountName(dialog.user.login_id)}`
              : `비밀번호 재설정 — ${accountName(dialog?.user.login_id ?? '')}`
        }
        footer={null}
        onCancel={close}
        destroyOnHidden
        afterClose={() => {
          create.reset()
          edit.reset()
          reset.reset()
        }}
      >
        {activeMutation.isError && (
          <Alert type="error" showIcon title={errorMessage(activeMutation.error)} style={{ marginBottom: 16 }} />
        )}

        {dialog?.kind === 'create' && (
          <Form<CreateForm> layout="vertical" onFinish={(values) => create.mutate(values)}>
            <Form.Item
              label="아이디"
              name="login_id"
              extra="영문 소문자·숫자·마침표·밑줄·하이픈, 3~64자"
              rules={[
                { required: true, message: '아이디를 입력하세요.' },
                { pattern: /^[a-z0-9][a-z0-9._-]{2,63}$/, message: '아이디 형식이 올바르지 않습니다.' },
              ]}
            >
              <Input autoComplete="off" />
            </Form.Item>
            <Form.Item label="이름" name="display_name" rules={[{ required: true, whitespace: true, max: 100 }]}>
              <Input />
            </Form.Item>
            <Form.Item label="역할" name="role" rules={[{ required: true, message: '역할을 선택하세요.' }]}>
              <Select options={roleOptions} loading={roles.isPending} />
            </Form.Item>
            <Form.Item
              label="임시 비밀번호"
              name="password"
              extra={`${PASSWORD_HINT} 사용자는 첫 로그인 때 비밀번호를 바꿔야 합니다.`}
              rules={[{ required: true, message: '임시 비밀번호를 입력하세요.' }, passwordLengthRule]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={create.isPending}>
              추가
            </Button>
          </Form>
        )}

        {dialog?.kind === 'edit' && (
          <Form<EditForm>
            layout="vertical"
            initialValues={{
              display_name: dialog.user.display_name,
              role: dialog.user.role,
              is_active: dialog.user.is_active,
            }}
            onFinish={(values) => edit.mutate({ id: dialog.user.id, values })}
          >
            {dialog.user.id === me.id && (
              <Alert
                type="info"
                showIcon
                title="본인 계정은 비활성화하거나 관리자 역할을 해제할 수 없습니다."
                style={{ marginBottom: 16 }}
              />
            )}
            <Form.Item label="이름" name="display_name" rules={[{ required: true, whitespace: true, max: 100 }]}>
              <Input />
            </Form.Item>
            <Form.Item label="역할" name="role" rules={[{ required: true }]}>
              <Select options={roleOptions} disabled={dialog.user.id === me.id} />
            </Form.Item>
            <Form.Item label="활성" name="is_active" valuePropName="checked">
              <Switch disabled={dialog.user.id === me.id} />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={edit.isPending}>
              저장
            </Button>
          </Form>
        )}

        {dialog?.kind === 'reset' && (
          <Form<ResetForm> layout="vertical" onFinish={(values) => reset.mutate({ id: dialog.user.id, values })}>
            <Alert
              type="warning"
              showIcon
              title="해당 사용자의 기존 로그인이 모두 종료되고, 다음 로그인 때 비밀번호를 바꿔야 합니다."
              style={{ marginBottom: 16 }}
            />
            <Form.Item
              label="임시 비밀번호"
              name="new_password"
              extra={PASSWORD_HINT}
              rules={[{ required: true, message: '임시 비밀번호를 입력하세요.' }, passwordLengthRule]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Button type="primary" danger htmlType="submit" loading={reset.isPending}>
              재설정
            </Button>
          </Form>
        )}
      </Modal>
    </>
  )
}
