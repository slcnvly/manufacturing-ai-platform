import { Descriptions, Result, Tag } from 'antd'
import type { Feature } from '../features'

// V1 미구현 기능 공통 화면: 기능명, 요구사항 ID, V1 수준, "준비 중"
export function PlaceholderPage({ feature }: { feature: Feature }) {
  return (
    <Result
      status="info"
      title={feature.name}
      subTitle={<Tag color="blue">준비 중</Tag>}
      extra={
        <Descriptions
          column={1}
          bordered
          size="small"
          style={{ maxWidth: 420, margin: '0 auto' }}
          items={[
            { key: 'id', label: '요구사항 ID', children: feature.id },
            { key: 'menu', label: '상위 메뉴', children: feature.menu },
            { key: 'level', label: 'V1 수준', children: feature.level },
          ]}
        />
      }
    />
  )
}
