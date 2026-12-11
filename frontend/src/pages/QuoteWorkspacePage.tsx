// QTE-03 화면의 틀: "견적 작성"(값의 상태로 끝까지 만드는 새 화면)이 먼저 보이고,
// 그 전의 화면은 두 번째 탭으로 남긴다.
// - 주소에 ?view=rule 이 있거나 그 전 화면이 쓰는 값(다른 화면에서 넘어온 링크)이 있으면 두 번째 탭으로 연다.
// - 견적 작성 화면이 없는 회사(서버의 회사 프로필: me.estimates)는 그 전 화면만 보인다.
// - 견적 작성은 금액 자료라 금액을 볼 수 있는 역할만 쓴다. 다른 역할은 그 전 화면이 먼저 보인다.
import { Alert, Tabs } from 'antd'
import type { ComponentType } from 'react'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { useMe } from '../auth/context'
import { PageTitle } from '../components/PageTitle'
import { EstimatePage } from './EstimatePage'

const RULE_VIEW = 'rule'

export function withEstimate(RulePage: ComponentType, ruleLabel: string, ruleParams: string[]): ComponentType {
  return function QuoteWorkspace() {
    const me = useMe()
    const [params, setParams] = useSearchParams()
    const linked = params.get('view') === RULE_VIEW || ruleParams.some((name) => params.has(name))
    const [view, setView] = useState(linked || !me.can_view_prices ? RULE_VIEW : 'estimate')
    if (!me.estimates) {
      return (
        <>
          <PageTitle spaced />
          <RulePage />
        </>
      )
    }
    return (
      <>
      <PageTitle spaced />
      <Tabs
        activeKey={view}
        destroyOnHidden
        onChange={(key) => {
          setView(key)
          setParams(key === RULE_VIEW ? { view: RULE_VIEW } : {})
        }}
        items={[
          {
            key: 'estimate',
            label: '견적 작성',
            children: me.can_view_prices ? (
              <EstimatePage />
            ) : (
              <Alert type="warning" showIcon title="견적 작성은 금액을 볼 수 있는 역할만 쓸 수 있습니다." />
            ),
          },
          { key: RULE_VIEW, label: ruleLabel, children: <RulePage /> },
        ]}
      />
      </>
    )
  }
}
