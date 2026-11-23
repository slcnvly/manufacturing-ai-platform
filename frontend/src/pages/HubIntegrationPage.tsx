// HUB-01 데이터통합관리: 수주 엑셀 업로드(V0.5), 기초데이터 양식 업로드(KD-1), Agent 문서(문서 검색)를 탭으로 나눈다.
import { Tabs } from 'antd'
import { AgentDocumentsPage } from './AgentDocumentsPage'
import { BaselineImportPage } from './BaselineImportPage'
import { OrderImportPage } from './OrderImportPage'

export function HubIntegrationPage() {
  return (
    <Tabs
      destroyOnHidden
      items={[
        { key: 'orders', label: '수주 엑셀 업로드', children: <OrderImportPage /> },
        { key: 'baseline', label: '기초데이터 양식 업로드', children: <BaselineImportPage /> },
        { key: 'documents', label: 'Agent 문서', children: <AgentDocumentsPage /> },
      ]}
    />
  )
}
