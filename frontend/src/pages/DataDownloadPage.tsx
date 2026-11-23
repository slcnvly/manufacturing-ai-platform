// HUB-04 데이터 다운로드: 화면에서 조회하는 자료를 엑셀로 내려받는다.
// 금액 열은 서버가 권한 있는 역할의 파일에만 넣는다. 내려받을 때마다 서버가 기록을 남긴다.
import { DownloadOutlined } from '@ant-design/icons'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { apiFetch, apiFetchBlob, errorMessage } from '../api/client'
import type { ExportInfo, ExportList } from '../api/types'

function saveFile(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export function DataDownloadPage() {
  const { message } = App.useApp()
  const list = useQuery({ queryKey: ['hub', 'exports'], queryFn: () => apiFetch<ExportList>('/hub/exports') })
  const data = list.data
  const download = useMutation({
    mutationFn: async (item: ExportInfo) => {
      const blob = await apiFetchBlob(`/hub/exports/${encodeURIComponent(item.key)}`)
      saveFile(blob, `${data?.data_kind ?? 'data'}_${item.key}.xlsx`)
      return item
    },
    onSuccess: (item) => message.success(`내려받았습니다. ${item.name}`),
  })
  const columns: TableColumnsType<ExportInfo> = [
    { title: '자료', dataIndex: 'name' },
    { title: '보는 메뉴', dataIndex: 'menu_name' },
    { title: '행 수', align: 'right', render: (_, r) => (r.allowed ? r.row_count : '-') },
    {
      title: '금액 열',
      render: (_, r) =>
        !r.has_price_columns ? '없음' : r.price_included ? <Tag color="blue">포함</Tag> : <Tag>권한 없음(열을 빼고 내려받음)</Tag>,
    },
    {
      title: '',
      render: (_, r) =>
        r.allowed ? (
          <Button
            size="small"
            icon={<DownloadOutlined />}
            loading={download.isPending && download.variables?.key === r.key}
            disabled={data !== undefined && r.row_count > data.max_rows}
            onClick={() => download.mutate(r)}
          >
            엑셀 내려받기
          </Button>
        ) : (
          <Tag>이 메뉴를 볼 권한이 없습니다</Tag>
        ),
    },
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        데이터 다운로드
      </Typography.Title>
      {data?.data_kind === 'synthetic' && (
        <Alert
          type="warning"
          showIcon
          title="가상 데이터"
          description="내려받는 파일은 가상 데이터입니다. 파일의 '안내' 시트와 '출처' 열에도 표시됩니다."
        />
      )}
      <Typography.Text type="secondary">
        화면에서 조회하는 자료 전체를 엑셀로 내려받습니다(화면의 검색 조건은 적용되지 않습니다). 금액 열은 단가·금액 열람 권한이 있는 역할의 파일에만
        들어갑니다. 빈 칸은 값이 없다는 뜻입니다. 한 번에 {data?.max_rows.toLocaleString('ko-KR') ?? '-'}행까지이며, 넘으면 잘라서 주지 않습니다.
        내려받은 기록은 로그에 남습니다.
      </Typography.Text>
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      {download.isError && <Alert type="error" showIcon title={errorMessage(download.error)} />}
      <Table<ExportInfo> rowKey="key" size="small" pagination={false} loading={list.isFetching} dataSource={data?.items} columns={columns} />
    </Flex>
  )
}
