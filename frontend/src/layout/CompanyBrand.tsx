import { useQuery } from '@tanstack/react-query'
import { Typography } from 'antd'
import { useEffect } from 'react'
import { apiFetch } from '../api/client'
import type { Environment } from '../api/types'
import { companyBrand } from '../companies'

// 회사 로고와 이름을 보여 주는 자리(로그인 화면 위쪽, 로그인한 뒤 왼쪽 위)와 브라우저 탭 제목.
// 로고 그림은 회사 폴더(src/companies/<회사>/)에, 회사 이름은 서버의 회사 프로필에 있다.
// 이 파일에는 회사 이름도 로고도 적지 않는다. 로고가 없는 회사는 이름 글자만 나온다.
// 로고 안에 회사 이름이 들어 있으면(logoIncludesName) 로고만 나온다(같은 이름을 두 번 적지 않는다).

interface Props {
  // 회사 코드(로그인한 뒤에는 내 정보의 company_code). 로그인 전에는 비워 둔다.
  code?: string
  // 회사 이름(서버 값). 아직 받지 못했으면 빈 값
  name: string
  variant: 'header' | 'login'
}

// 로고 높이의 상한(px). 원본보다 크게 늘리지 않는다: 폭과 높이는 auto로 두고 상한만 준다.
const MAX_LOGO_HEIGHT = { header: 38, login: 64 }

export function CompanyBrand({ code, name, variant }: Props) {
  const brand = companyBrand(code)
  const showName = !(brand?.logo && brand.logoIncludesName)
  const logo = brand?.logo && (
    <img
      src={brand.logo}
      alt={showName ? `${name} 로고` : name}
      data-testid="company-logo"
      style={{ display: 'block', width: 'auto', height: 'auto', maxWidth: '100%', maxHeight: MAX_LOGO_HEIGHT[variant] }}
    />
  )
  if (variant === 'login') {
    return (
      <div
        data-testid="company-brand"
        style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16, padding: '12px 0 24px' }}
      >
        {logo}
        {showName && (
          <Typography.Title level={3} style={{ margin: 0, minHeight: 32 }}>
            {name}
          </Typography.Title>
        )}
      </div>
    )
  }
  return (
    <div
      data-testid="company-brand"
      style={{ display: 'flex', alignItems: 'center', gap: 10, whiteSpace: 'nowrap', lineHeight: 1.2 }}
    >
      {logo}
      {showName && <span style={{ fontSize: 18, fontWeight: 600 }}>{name}</span>}
    </div>
  )
}

// 브라우저 탭 제목 = 회사 이름. 로그인 전에도 나와야 하므로 공개 응답(/auth/environment)의 이름을 쓴다.
export function CompanyTitle() {
  const { data } = useQuery({
    queryKey: ['auth', 'environment'],
    queryFn: () => apiFetch<Environment>('/auth/environment', { notifyAuthError: false }),
    retry: false,
    staleTime: Infinity,
  })
  const name = data?.company_name
  useEffect(() => {
    if (name) document.title = name
  }, [name])
  return null
}
