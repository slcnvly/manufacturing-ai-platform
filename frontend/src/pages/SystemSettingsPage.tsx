// ADM-04 시스템 설정: 실행 환경과 한도 조회, 업무 설정 일부 변경(관리자).
// 비밀값(API 키, DB 접속 정보)은 서버가 보내지 않는다. 한도는 읽기 전용이다(환경변수로만 정한다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Descriptions, Flex, Form, Input, Modal, Radio, Spin, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { EditableSetting, SystemLimit, SystemSettings } from '../api/types'
import { useMe } from '../auth/context'
import { HelpNote } from '../components/HelpNote'
import { PageTitle } from '../components/PageTitle'

const LIMIT_COLUMNS: TableColumnsType<SystemLimit> = [
  { title: '묶음', dataIndex: 'group' },
  { title: '항목', dataIndex: 'name' },
  { title: '값', render: (_, r) => (r.value === '' ? '-' : `${r.value}${r.unit ? ` ${r.unit}` : ''}`) },
]

// 켜고 끄는 설정은 "1"과 "0" 대신 글자로 보인다
function shown(row: EditableSetting, value: string): string {
  if (row.kind === 'bool') return value === '1' ? '켜짐' : '꺼짐'
  return `${value} ${row.unit}`
}

export function SystemSettingsPage() {
  const me = useMe()
  const canWrite = me.permissions.ADM === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [editing, setEditing] = useState<EditableSetting | null>(null)
  const query = useQuery({
    queryKey: ['adm', 'system-settings'],
    queryFn: () => apiFetch<SystemSettings>('/adm/system-settings'),
  })
  const save = useMutation({
    mutationFn: (value: string | null) =>
      apiFetch<EditableSetting>(`/adm/system-settings/${editing?.key ?? ''}`, { method: 'PATCH', body: { value } }),
    onSuccess: (row) => {
      message.success(`저장했습니다. ${row.label} ${row.kind === 'bool' ? shown(row, row.value) : `${row.value}${row.unit}`}`)
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['adm', 'system-settings'] })
    },
  })
  const data = query.data
  const columns: TableColumnsType<EditableSetting> = [
    { title: '설정', dataIndex: 'label' },
    {
      title: '지금 값',
      render: (_, r) => (
        <Flex gap={6} align="center">
          <Typography.Text strong>{shown(r, r.value)}</Typography.Text>
          {r.overridden ? <Tag color="blue">화면에서 바꿈</Tag> : <Tag>기본값</Tag>}
        </Flex>
      ),
    },
    { title: '기본값', render: (_, r) => shown(r, r.default) },
    { title: '범위', render: (_, r) => (r.kind === 'bool' ? '켜짐 / 꺼짐' : `${r.minimum} ~ ${r.maximum}`) },
    { title: '설명', dataIndex: 'description' },
    { title: '쓰는 곳', dataIndex: 'used_by' },
    {
      title: '바꾼 사람·시각',
      render: (_, r) =>
        r.updated_at === null ? '-' : `${r.updated_by ?? '-'} · ${new Date(r.updated_at).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })}`,
    },
    ...(canWrite
      ? [
          {
            title: '',
            render: (_: unknown, r: EditableSetting) => (
              <Button size="small" onClick={() => setEditing(r)}>
                바꾸기
              </Button>
            ),
          },
        ]
      : []),
  ]
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {query.isPending && <Spin />}
      {data && (
        <>
          <Card size="small" title="실행 환경">
            <Descriptions size="small" column={{ xs: 1, md: 4 }}>
              <Descriptions.Item label="회사">{data.company_name}</Descriptions.Item>
              {/* 2026-12-23 PM 결정: 데이터 종류 항목은 실제 환경에서만 낸다 */}
              {data.data_kind === 'real' && (
                <Descriptions.Item label="데이터 종류">
                  <Tag color="green">실제 데이터</Tag>
                </Descriptions.Item>
              )}
              <Descriptions.Item label="프로그램 버전">{data.app_version}</Descriptions.Item>
              <Descriptions.Item label="DB 구조 버전">{data.db_revision ?? '-'}</Descriptions.Item>
            </Descriptions>
          </Card>
          <Card size="small" title="업무 설정 (화면에서 바꿀 수 있음)">
            <div style={{ marginBottom: 8 }}>
              <HelpNote>[가정] 바꿀 수 있는 것은 아래 설정뿐입니다. 바꾼 내용은 로그 관리에 남습니다. 값을 비워 저장하면 기본값으로 돌아갑니다.</HelpNote>
            </div>
            <Table<EditableSetting> rowKey="key" size="small" pagination={false} dataSource={data.editable} columns={columns} scroll={{ x: 'max-content' }} />
          </Card>
          <Card size="small" title="한도와 번호 접두어 (읽기 전용)">
            <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
              배포할 때 환경변수로 정하는 값입니다. 화면에서 바꾸지 않습니다. API 키·DB 접속 정보 같은 비밀값은 이 화면에 표시하지 않습니다.
            </Typography.Paragraph>
            <Table<SystemLimit>
              rowKey={(r) => `${r.group}-${r.name}`}
              size="small"
              pagination={false}
              dataSource={data.limits}
              columns={LIMIT_COLUMNS}
            />
          </Card>
        </>
      )}
      <Modal
        open={editing !== null}
        title={editing ? `${editing.label} 바꾸기` : ''}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        {editing && (
          <Form<{ value?: string }>
            layout="vertical"
            initialValues={{ value: editing.value }}
            onFinish={(values) => save.mutate(values.value?.trim() ? values.value.trim() : null)}
          >
            {editing.kind === 'bool' ? (
              <Form.Item label="값" name="value" extra={`${editing.description}. 기본값 ${shown(editing, editing.default)}.`}>
                <Radio.Group
                  options={[
                    { value: '1', label: '켜짐' },
                    { value: '0', label: '꺼짐' },
                  ]}
                />
              </Form.Item>
            ) : (
              <Form.Item
                label={`값(${editing.unit})`}
                name="value"
                extra={`${editing.description}. 범위 ${editing.minimum} ~ ${editing.maximum}, 기본값 ${editing.default}. 비워 두면 기본값으로 돌아갑니다.`}
              >
                <Input inputMode="decimal" autoComplete="off" />
              </Form.Item>
            )}
            <Button type="primary" htmlType="submit" loading={save.isPending}>
              저장
            </Button>
          </Form>
        )}
      </Modal>
    </Flex>
  )
}
