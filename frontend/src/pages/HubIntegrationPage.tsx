// HUB-01 데이터통합관리: 수주 엑셀 업로드(V0.5), 회사 전용 양식 가져오기(기초데이터 양식, 자료 요청 표),
// Agent 문서(문서 검색)를 탭으로 나눈다. 회사 전용 양식 탭은 그 회사 프로필에 있을 때만 보인다(API도 404).
import { Tabs } from 'antd'
import { hasImportForm } from '../auth/companyWords'
import { AgentDocumentsPage } from './AgentDocumentsPage'
import { BaselineImportPage, RequestImportPage } from './BaselineImportPage'
import { OrderImportPage } from './OrderImportPage'

export function HubIntegrationPage() {
  return (
    <Tabs
      destroyOnHidden
      items={[
        { key: 'orders', label: '수주 엑셀 업로드', children: <OrderImportPage /> },
        ...(hasImportForm('baseline') ? [{ key: 'baseline', label: '기초데이터 양식 업로드', children: <BaselineImportPage /> }] : []),
        ...(hasImportForm('request_table') ? [{ key: 'request', label: '자료 요청 표 가져오기', children: <RequestImportPage /> }] : []),
        { key: 'documents', label: 'Agent 문서', children: <AgentDocumentsPage /> },
      ]}
    />
  )
}
