// 화면 제목. 왼쪽 메뉴에 보이는 이름과 같은 말이다(회사 프로필의 메뉴 이름이 있으면 그것, 없으면 기능 목록의 이름).
// 어느 화면인지는 주소로 안다. 화면 코드는 제목을 직접 적지 않는다.
import { Typography } from 'antd'
import { useLocation } from 'react-router'
import { useMe } from '../auth/context'
import { FEATURES } from '../features'

function usePageTitle(): string {
  const me = useMe()
  const { pathname } = useLocation()
  const feature = FEATURES.find((f) => f.path === pathname)
  if (feature === undefined) return ''
  return me.feature_labels[feature.id] ?? feature.name
}

// spaced: 제목 아래에 기본 여백을 둔다(간격을 스스로 두지 않는 화면용)
export function PageTitle({ spaced }: { spaced?: boolean }) {
  const title = usePageTitle()
  return (
    <Typography.Title level={4} style={spaced ? undefined : { margin: 0 }}>
      {title}
    </Typography.Title>
  )
}
