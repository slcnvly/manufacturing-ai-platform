import { Result } from 'antd'
import type { ComponentType } from 'react'
import { Navigate, Route, Routes } from 'react-router'
import { CHANGE_PASSWORD_PATH, RequireAuth } from './auth/RequireAuth'
import { useMe } from './auth/context'
import { ORDER_STORY_PATH, orderStoryFor } from './companies'
import { FEATURES, menuCodeOf, type Feature } from './features'
import { FieldApp } from './field/FieldApp'
import { AppLayout } from './layout/AppLayout'
import { HomePage } from './pages/HomePage'
import { AgentHistoryPage } from './pages/AgentHistoryPage'
import { AgentQueryPage } from './pages/AgentQueryPage'
import { DecisionSupportPage } from './pages/DecisionSupportPage'
import { NotificationInboxPage, NotificationSettingsPage } from './pages/NotificationPages'
import { AnalysisAgentPage, InboundAgentPage, ShippingAgentPage } from './pages/ScopedAgentPages'
import { SiteDrawingsPage, SiteMemberListPage, SiteQuotePage } from './pages/SiteQuotePages'
import { AuditLogsPage } from './pages/AuditLogsPage'
import { CadAnalysisPage } from './pages/CadAnalysisPage'
import { CadReviewPage } from './pages/CadReviewPage'
import { QteBomPage, QteCostPage } from './pages/QteBomPage'
import { withEstimate } from './pages/QuoteWorkspacePage'
import { ChangePasswordPage } from './pages/ChangePasswordPage'
import { ClaimsPage } from './pages/ClaimsPage'
import { CodesPage } from './pages/CodesPage'
import { DashboardPage } from './pages/DashboardPage'
import { DataDownloadPage } from './pages/DataDownloadPage'
import { EquipmentStatusPage } from './pages/EquipmentStatusPage'
import { InspectionsPage } from './pages/InspectionsPage'
import { KpiLeadTimePage } from './pages/KpiLeadTimePage'
import { KpiTargetsPage, QualityKpiPage } from './pages/KpiQualityPages'
import { LoginPage } from './pages/LoginPage'
import { LotHistoryPage } from './pages/LotHistoryPage'
import { LotTracePage } from './pages/LotTracePage'
import { HubIntegrationPage } from './pages/HubIntegrationPage'
import { PlaceholderPage } from './pages/PlaceholderPage'
import { QuoteFactorsPage, QuoteMlPage } from './pages/QuoteMlPages'
import { TrainingDataPage } from './pages/TrainingDataPage'
import { ProcessDataPage } from './pages/ProcessDataPage'
import { ProcessAnalysisPage, ProcessHistoryPage } from './pages/ProcessHistoryPages'
import { ProcessResultsPage } from './pages/ProcessResultsPage'
import { QualityStandardsPage } from './pages/QualityStandardsPage'
import { ReceiptsPage } from './pages/ReceiptsPage'
import { SalesOrdersPage } from './pages/SalesOrdersPage'
import { ShipmentsPage } from './pages/ShipmentsPage'
import { ProductionStatusPage, QualityStatusPage, ShippingStatusPage } from './pages/StatusPages'
import { InboundDataQualityPage } from './pages/InboundDataQualityPage'
import { SupplierQualityPage } from './pages/SupplierQualityPage'
import { UsersPage } from './pages/UsersPage'
import { SystemSettingsPage } from './pages/SystemSettingsPage'
import { WorkConditionsPage } from './pages/WorkConditionsPage'
import { WorkStandardsPage } from './pages/WorkStandardsPage'

// 실제 동작하는 화면. 나머지 기능은 공통 "준비 중" 화면을 보여준다.
// 현장 단위 견적 구조를 쓰는 회사(서버의 회사 프로필: me.site_quotes)는 같은 메뉴에서 현장 화면을 본다.
function bySiteQuotes(SitePage: ComponentType, DefaultPage: ComponentType): ComponentType {
  return function SiteOrDefault() {
    return useMe().site_quotes ? <SitePage /> : <DefaultPage />
  }
}

const IMPLEMENTED: Partial<Record<string, ComponentType>> = {
  'ADM-01': UsersPage,
  'ADM-02': AuditLogsPage,
  'ADM-04': SystemSettingsPage,
  'QTE-01': bySiteQuotes(SiteDrawingsPage, CadAnalysisPage),
  'QTE-02': bySiteQuotes(SiteMemberListPage, CadReviewPage),
  'QTE-03': bySiteQuotes(
    withEstimate(SiteQuotePage, '판별 견적·기준정보', ['site']),
    withEstimate(QteCostPage, '규칙 원가·기준', ['file']),
  ),
  'QTE-04': bySiteQuotes(SiteMemberListPage, QteBomPage),
  'QTE-05': QuoteMlPage,
  'QTE-06': QuoteFactorsPage,
  'MST-01': QualityStandardsPage,
  'MST-02': WorkStandardsPage,
  'MST-03': CodesPage,
  'HUB-01': HubIntegrationPage,
  'HUB-02': SalesOrdersPage,
  'HUB-03': DashboardPage,
  'HUB-04': DataDownloadPage,
  'HUB-05': TrainingDataPage,
  'AGT-01': AgentQueryPage,
  'AGT-02': AnalysisAgentPage,
  'AGT-03': DecisionSupportPage,
  'AGT-04': NotificationInboxPage,
  'ADM-03': NotificationSettingsPage,
  'INB-05': InboundAgentPage,
  'SHP-05': ShippingAgentPage,
  'AGT-05': AgentHistoryPage,
  'DSH-01': ProductionStatusPage,
  'DSH-02': QualityStatusPage,
  'DSH-03': EquipmentStatusPage,
  'DSH-04': ShippingStatusPage,
  'PRC-02': ProcessDataPage,
  'PRC-03': WorkConditionsPage,
  'INB-01': ReceiptsPage,
  'INB-02': LotHistoryPage,
  'INB-03': InboundDataQualityPage,
  'INB-04': SupplierQualityPage,
  'SHP-01': ShipmentsPage,
  'SHP-02': LotTracePage,
  'SHP-03': InspectionsPage,
  'SHP-04': ClaimsPage,
  'PRC-01': ProcessResultsPage,
  'PRC-04': ProcessHistoryPage,
  'PRC-05': ProcessAnalysisPage,
  'KPI-01': KpiLeadTimePage,
  'KPI-02': QualityKpiPage,
  'KPI-03': KpiTargetsPage,
}

function FeatureRoute({ feature }: { feature: Feature }) {
  const me = useMe()
  if (me.permissions[menuCodeOf(feature)] === undefined) {
    return <Result status="403" title="이 기능을 사용할 권한이 없습니다." />
  }
  // 이 회사에서 닫아 둔 기능: 주소로 직접 열면 안내만 보인다(서버의 회사 프로필)
  const closed = me.closed_features[feature.id]
  if (closed !== undefined) {
    return <Result status="info" title={`${feature.name} — 이 회사에서는 쓰지 않는 화면입니다.`} subTitle={closed} />
  }
  // 이 회사에서 다른 기능과 한 메뉴 줄로 합친 기능: 그 주소는 남는 쪽 화면으로 간다(찾는 값은 그대로)
  const kept = FEATURES.find((f) => f.id === me.merged_features[feature.id])
  if (kept !== undefined) {
    return <Navigate to={{ pathname: kept.path, search: window.location.search }} replace />
  }
  const Page = IMPLEMENTED[feature.id]
  return Page ? <Page /> : <PlaceholderPage feature={feature} />
}

// 주문 한 건을 단계별로 크게 보여 주는 화면(있는 회사만, companies/index.ts)
function OrderStoryRoute() {
  const story = orderStoryFor(useMe())
  return story ? <story.Page /> : <Result status="404" title="페이지를 찾을 수 없습니다." />
}

function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireAuth />}>
        <Route path={CHANGE_PASSWORD_PATH} element={<ChangePasswordPage />} />
        {/* 현장 화면: 왼쪽 메뉴 없이 전체 화면 */}
        <Route path="/pop/*" element={<FieldApp />} />
        <Route path={ORDER_STORY_PATH} element={<OrderStoryRoute />} />
        <Route element={<AppLayout />}>
          {/* 첫 화면: 역할마다 지금 할 일(45개 기능 화면은 왼쪽 메뉴에 그대로 있다) */}
          <Route index element={<HomePage />} />
          {FEATURES.map((feature) => (
            <Route key={feature.id} path={feature.path} element={<FeatureRoute feature={feature} />} />
          ))}
          <Route path="*" element={<Result status="404" title="페이지를 찾을 수 없습니다." />} />
        </Route>
      </Route>
    </Routes>
  )
}

export default App
