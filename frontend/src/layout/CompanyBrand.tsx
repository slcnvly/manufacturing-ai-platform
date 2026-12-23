import { Typography } from 'antd'
import { companyBrand } from '../companies'

// 회사 로고와 이름을 보여 주는 자리(로그인 화면 위쪽, 로그인한 뒤 왼쪽 위).
// 로고 그림은 회사 폴더(src/companies/<회사>/)에, 회사 이름은 서버의 회사 프로필에 있다.
// 이 파일에는 회사 이름도 로고도 적지 않는다. 로고가 없는 회사는 이름 글자만 나온다.
export const SYSTEM_NAME = '제조 업무 시스템'

interface Props {
  // 회사 코드(로그인한 뒤에는 내 정보의 company_code). 로그인 전에는 비워 둔다.
  code?: string
  // 회사 이름(서버 값). 아직 받지 못했으면 빈 값 — 시스템 이름만 나온다.
  name: string
  variant: 'header' | 'login'
}

export function CompanyBrand({ code, name, variant }: Props) {
  const logo = companyBrand(code)?.logo
  if (variant === 'login') {
    return (
      <div style={{ textAlign: 'center', marginBottom: 16 }} data-testid="company-brand">
        {logo && (
          <img
            src={logo}
            alt={`${name} 로고`}
            data-testid="company-logo"
            style={{ maxHeight: 48, maxWidth: '80%', marginBottom: 12 }}
          />
        )}
        <Typography.Title level={3} style={{ margin: 0 }}>
          {name || SYSTEM_NAME}
        </Typography.Title>
        {name && (
          <Typography.Text type="secondary" style={{ fontSize: 13 }}>
            {SYSTEM_NAME}
          </Typography.Text>
        )}
      </div>
    )
  }
  return (
    <div
      data-testid="company-brand"
      style={{ display: 'flex', alignItems: 'center', gap: 10, whiteSpace: 'nowrap', lineHeight: 1.2 }}
    >
      {logo && (
        // 머리띠가 어두운 색이라 로고는 흰 바탕 칸에 넣는다(로고 색을 바꾸지 않는다)
        <span style={{ background: '#fff', borderRadius: 4, padding: '4px 8px', display: 'inline-flex' }}>
          <img src={logo} alt={`${name} 로고`} data-testid="company-logo" style={{ height: 26, display: 'block' }} />
        </span>
      )}
      <span style={{ display: 'flex', flexDirection: 'column' }}>
        <span style={{ color: '#fff', fontSize: 18, fontWeight: 600 }}>{name || SYSTEM_NAME}</span>
        {name && <span style={{ color: 'rgba(255, 255, 255, 0.65)', fontSize: 12 }}>{SYSTEM_NAME}</span>}
      </span>
    </div>
  )
}
