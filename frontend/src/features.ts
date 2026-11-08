// 메뉴 정의. 기준은 features.json 한 파일이다(scripts/check_features_sync.py가 requirements.md와 대조).
import featuresJson from './features.json'

export interface Feature {
  id: string
  menu: string
  name: string
  level: string
  path: string
}

export interface MenuGroup {
  code: string
  name: string
  features: Feature[]
}

export const FEATURES: readonly Feature[] = featuresJson

// 상위 메뉴 코드는 요구사항 ID 앞부분(DSH, INB, ...)이며 백엔드 권한표의 메뉴 코드와 같다.
export function menuCodeOf(feature: Feature): string {
  return feature.id.slice(0, 3)
}

function groupByMenu(features: readonly Feature[]): MenuGroup[] {
  const groups = new Map<string, MenuGroup>()
  for (const feature of features) {
    const code = menuCodeOf(feature)
    const group = groups.get(code) ?? { code, name: feature.menu, features: [] }
    group.features.push(feature)
    groups.set(code, group)
  }
  return [...groups.values()]
}

export const MENU_GROUPS: readonly MenuGroup[] = groupByMenu(FEATURES)
