// 도움말: 화면에 늘 보일 필요가 없는 설명(계산식, 아직 확정하지 않은 가정)을 단추 뒤에 둔다.
// 실무자 화면에는 "도움말" 단추만 보이고, 누르면 설명이 나온다.
import { QuestionCircleOutlined } from '@ant-design/icons'
import { Button, Popover } from 'antd'
import type { ReactNode } from 'react'

// label: 단추에 보이는 말(기본 "도움말"). icon만 쓰려면 label=""(제목 옆의 작은 물음표)
export function HelpNote({ children, label = '도움말', title = '이 화면의 계산과 가정' }: { children: ReactNode; label?: string; title?: string }) {
  return (
    <Popover
      trigger="click"
      placement="bottomLeft"
      title={title}
      content={<div style={{ maxWidth: 520, whiteSpace: 'normal', wordBreak: 'keep-all' }}>{children}</div>}
    >
      <Button size="small" type={label ? 'default' : 'text'} icon={<QuestionCircleOutlined />} aria-label={label || '도움말'} style={{ alignSelf: 'flex-start' }}>
        {label}
      </Button>
    </Popover>
  )
}
