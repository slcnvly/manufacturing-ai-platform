import { DownOutlined, UserOutlined } from '@ant-design/icons'
import { App, Button, Dropdown, Layout, Menu, Typography } from 'antd'
import type { MenuProps } from 'antd'
import { useMemo } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router'
import { CHANGE_PASSWORD_PATH } from '../auth/RequireAuth'
import { useAuth, useMe } from '../auth/context'
import { MENU_GROUPS } from '../features'
import { DataEnvironmentBanner } from './DataEnvironmentBanner'

const { Header, Sider, Content } = Layout

export function AppLayout() {
  const me = useMe()
  const { logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const { message } = App.useApp()

  // 권한 없는 상위 메뉴는 숨긴다(편의 기능, 실제 권한 검사는 백엔드).
  const visibleGroups = useMemo(
    () => MENU_GROUPS.filter((group) => me.permissions[group.code] !== undefined),
    [me.permissions],
  )
  const items: MenuProps['items'] = visibleGroups.map((group) => ({
    key: group.code,
    label: group.name,
    children: group.features.map((f) => ({ key: f.path, label: f.name })),
  }))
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
      <DataEnvironmentBanner environment={me.data_environment} label={me.data_environment_label} />
      <Header
        style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}
      >
        <Typography.Title level={4} style={{ color: '#fff', margin: 0 }}>
          제조 업무 시스템
        </Typography.Title>
        <Dropdown menu={{ items: userMenu, onClick: onUserMenu }}>
          <Button type="text" style={{ color: '#fff' }} icon={<UserOutlined />}>
            {me.display_name} ({me.role_name}) <DownOutlined />
          </Button>
        </Dropdown>
      </Header>
      <Layout>
        <Sider width={240} theme="light" breakpoint="lg" collapsedWidth={0}>
          <Menu
            mode="inline"
            items={items}
            selectedKeys={[location.pathname]}
            defaultOpenKeys={openGroup ? [openGroup.code] : []}
            onClick={({ key }) => void navigate(key)}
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
