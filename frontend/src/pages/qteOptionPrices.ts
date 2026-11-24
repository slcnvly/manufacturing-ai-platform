// QTE-03 옵션·제어반 가격 기준 조회(가격 기준 탭과 원가 계산 탭의 견적별 입력이 함께 쓴다).
import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '../api/client'
import type { QuoteOptionPriceList } from '../api/types'

export const OPTION_PRICES_KEY = ['qte', 'option-prices'] as const

export function useOptionPrices() {
  return useQuery({
    queryKey: OPTION_PRICES_KEY,
    queryFn: () => apiFetch<QuoteOptionPriceList>('/qte/option-prices'),
    retry: false,
  })
}
