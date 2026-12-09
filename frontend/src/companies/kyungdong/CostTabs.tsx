// QTE-03 원가 계산 화면에 이 회사의 기준 탭(옵션·제어반 가격, 작업량 기준)을 더한다.
// 견적 구조인 환경에서만(서버가 알려 준다) 가격 기준 탭을 보여 준다. 금액 권한이 없으면 서버가 403을 준다.
import { Tabs } from 'antd'
import type { ReactNode } from 'react'
import { QteOptionPricesTab } from './QteOptionPricesTab'
import { QteWorkStandardsTab } from './QteWorkStandardsTab'
import { useOptionPrices } from './qteOptionPrices'

export function CostTabs({ costTab, canWrite }: { costTab: ReactNode; canWrite: boolean }) {
  const optionPrices = useOptionPrices()
  if (!optionPrices.data?.enabled) return costTab
  return (
    <Tabs
      items={[
        { key: 'cost', label: '원가 계산', children: costTab },
        { key: 'options', label: '옵션·제어반 가격', children: <QteOptionPricesTab canWrite={canWrite} /> },
        { key: 'work', label: '작업량 기준', children: <QteWorkStandardsTab canWrite={canWrite} /> },
      ]}
    />
  )
}
