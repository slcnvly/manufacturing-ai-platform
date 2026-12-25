import { DownOutlined, MenuOutlined, UserOutlined } from '@ant-design/icons'
import { App, Button, Dropdown, Flex, Layout, Menu } from 'antd'
import type { MenuProps } from 'antd'
import { useMemo, useState } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router'
import { CHANGE_PASSWORD_PATH } from '../auth/RequireAuth'
import { useAuth, useMe } from '../auth/context'
import { MENU_GROUPS } from '../features'
import { CompanyBrand } from './CompanyBrand'
import { DataEnvironmentBanner } from './DataEnvironmentBanner'

const { Header, Sider, Content } = Layout

export function AppLayout() {
  const me = useMe()
  const { logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const { message } = App.useApp()
  // 좁은 화면에서는 왼쪽 메뉴를 접는다. 여닫는 단추는 위 머리띠에 둔다
  // (antd 기본 단추는 본문 왼쪽 위에 떠서 화면 제목 글자를 가린다).
  const [narrow, setNarrow] = useState(false)
  const [collapsed, setCollapsed] = useState(false)

  // 권한 없는 상위 메뉴는 숨긴다(편의 기능, 실제 권한 검사는 백엔드).
  // 이 회사에서 닫아 둔 기능(서버의 회사 프로필)은 메뉴에 내지 않는다.
  const visibleGroups = useMemo(
    () =>
      MENU_GROUPS.filter((group) => me.permissions[group.code] !== undefined).map((group) => ({
        ...group,
        // 다른 기능과 한 줄로 합친 기능도 메뉴에 내지 않는다(남는 쪽 한 줄만 나온다)
        features: group.features.filter((f) => me.closed_features[f.id] === undefined && me.merged_features[f.id] === undefined),
      })),
    [me.permissions, me.closed_features, me.merged_features],
  )
  const items: MenuProps['items'] = [
    // 첫 화면(역할별 할 일)은 메뉴 맨 위에 둔다
    { key: '/', label: '첫 화면 · 할 일' },
    // 현장 작업자용 전체 화면(쓰는 회사에서만)
    ...(me.field_screens && me.permissions.PRC !== undefined ? [{ key: '/pop', label: '현장 화면' }] : []),
    ...visibleGroups.map((group) => ({
      key: group.code,
      label: group.name,
      // 메뉴에는 이 회사의 말로 보이고(회사 프로필), 마우스를 올리면 기능 목록의 이름이 나온다
      children: group.features.map((f) => ({
        key: f.path,
        label: me.feature_labels[f.id] ?? f.name,
        title: me.feature_labels[f.id] ? `${me.feature_labels[f.id]} (${f.name})` : f.name,
      })),
    })),
  ]
  const openGroup = visibleGroups.find((g) => g.features.some((f) => f.path === location.pathname))

  const userMenu: MenuProps['items'] = [
    { key: 'password', label: '비밀번호 변경' },
    { key: 'logout', label: '로그아웃' },
  ]
  const onUserMenu: MenuProps['onClick'] = ({ key }) => {
    if (key === 'password') {
      void navigate(CHANGE_PASSWORD_PATH)
    } else {
      void logout().then(() => message.success('로그아웃했습니다.'))
    }
  }

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <DataEnvironmentBanner kind={me.data_kind} company={me.company_name} />
      <Header
        style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}
      >
        <Flex align="center" gap={8}>
          {narrow && (
            <Button
              type="text"
              style={{ color: '#fff' }}
              icon={<MenuOutlined />}
              aria-label={collapsed ? '메뉴 열기' : '메뉴 닫기'}
              aria-expanded={!collapsed}
              onClick={() => setCollapsed((value) => !value)}
            />
          )}
          <div
            role="link"
            tabIndex={0}
            aria-label="첫 화면으로"
            style={{ cursor: 'pointer' }}
            onClick={() => void navigate('/')}
            onKeyDown={(event) => {
              if (event.key === 'Enter') void navigate('/')
            }}
          >
            <CompanyBrand code={me.company_code} name={me.company_name} variant="header" />
          </div>
        </Flex>
        <Dropdown menu={{ items: userMenu, onClick: onUserMenu }}>
          <Button type="text" style={{ color: '#fff' }} icon={<UserOutlined />}>
            {me.display_name} ({me.role_name}) <DownOutlined />
          </Button>
        </Dropdown>
      </Header>
      <Layout>
        <Sider
          width={240}
          theme="light"
          breakpoint="lg"
          collapsedWidth={0}
          trigger={null}
          collapsed={collapsed}
          onBreakpoint={(broken) => {
            setNarrow(broken)
            setCollapsed(broken)
          }}
        >
          <Menu
            mode="inline"
            items={items}
            selectedKeys={[location.pathname]}
            defaultOpenKeys={openGroup ? [openGroup.code] : []}
            onClick={({ key }) => {
              void navigate(key)
              // 좁은 화면에서는 고른 뒤 메뉴를 접어 본문을 보여 준다
              if (narrow) setCollapsed(true)
            }}
            style={{ height: '100%', borderInlineEnd: 0 }}
          />
        </Sider>
        <Content style={{ padding: 24 }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}
