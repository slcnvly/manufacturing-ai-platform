# 데이터 요구: BOM 생성·규칙 원가 (bom-quote)

사용 기능: QTE-04(BOM자동생성), QTE-03(견적자동산출, 규칙 원가). 입력 기능: QTE-01·02(도면 Feature), HUB-01(기초데이터 양식 06·07·08·17).
코드 기준: `backend/app/qte_bom.py`, `backend/app/qte_formula.py`, `backend/app/models.py`(BomTemplateLine, GeneratedBom, RuleQuote), 설정 `backend/app/config.py`의 `QTE_*`.

현재 상태: synthetic(가상) 양식·도면·산식으로 구현·검증했다. 실제 경동 양식은 템플릿 1개, 시스템용 산식 없음, 자재 단가 1건이라
실제 도면은 "템플릿 없음" 또는 "빠진 입력값"까지만 나온다.

## 입력: 도면 Feature (QTE-02 확정값)

| 산식 변수 | Feature | 유형 | 필수 | 단위 | 표시 |
|---|---|---|---|---|---|
| D | 동체 내경 D | 숫자 | BOM 필수(확정) | mm | [synthetic 가정] |
| H | 동체 높이 H | 숫자 | BOM 필수(확정) | mm | [synthetic 가정] 높이 기준(T.L~T.L) [원터치 확인] |
| t | 동체 두께 t | 숫자 | BOM 필수(확정) | mm | [synthetic 가정] |
| capacity_l | 용량 | 숫자 | 선택(산식에 쓰면 필요) | L | [synthetic 가정] |
| nozzle_count | 노즐 수 | 숫자 | 선택(산식에 쓰면 필요) | 개 | [synthetic 가정] |
| (모델 코드) | 모델 코드 | 텍스트 | BOM 필수(확정) | - | 06 제품모델 코드와 연결 |

## 입력: 표준 BOM 상세 시스템용 산식 (bom_template_lines)

| 필드 | 유형 | 필수 | 단위 | 검증 규칙 | 표시 |
|---|---|---|---|---|---|
| system_quantity_formula | 텍스트(최대 500, 산식 길이 상한 `QTE_FORMULA_MAX_LENGTH` 200자) | 선택 | BOM 줄 단위 | 숫자(`1234.5` 형식)·허용 변수·`+ - * /`·괄호·`ceil round min max`·`pi`만. `**`·이름 호출·속성·인덱싱·lambda·문자열 거부. 결과 음수·0 나누기 오류 | [synthetic 가정] 비면 기준 수량 |
| system_volume_formula | 텍스트(같음) | 선택 | mm³ | 같음 | [synthetic 가정] 원/kg 자재에 필요 |
| quantity_formula | 텍스트 | 선택 | - | 경동 원문 산식, 계산에 쓰지 않음 | 양식 07-2 |

## 설정값 [가정]

| 설정 | 기본값 | 단위 | 표시 |
|---|---|---|---|
| QTE_FORMULA_CONSTANTS | plate_width=1219, plate_length=2438 | mm | [원터치 확인] 판재 규격 |
| QTE_MATERIAL_DENSITIES | SUS304·304L 7.93, SUS316·316L 7.98, SS400 7.85 | g/cm³ | [원터치 확인] |
| QTE_LABOR_HOURS_PER_DAY | 8 | h/md | [원터치 확인] |
| QTE_AMOUNT_QUANTUM / QTE_AMOUNT_ROUNDING | 1 / ROUND_HALF_UP | 원 | [원터치 확인] 줄별 반올림 |
| QTE_RATE_TYPE_MATERIAL / LABOR / OUTSOURCE / INDIRECT | 자재(재질·두께) / 임률(공정) / 외주 가공 / 간접비율 | - | 양식 코드목록 값 |
| QTE_OUTSOURCED_PROCESS_CODES | (빈 값) | 08 공정 코드 | [원터치 확인] 양식에 외주 여부 열 없음 |

## 입력: 단가 기준 (quote_rates, 양식 17)

| 단가 유형 | 대상 코드 | 단가 단위 | 계산 | 표시 |
|---|---|---|---|---|
| 자재 | 05 자재 코드 | 원/kg 또는 원/<BOM 단위> | 중량 × 단가 또는 수량 × 단가 | [원터치 확인] 단가 단위 표기 통일 |
| 임률 | 08 공정 코드 | 원/md 또는 원/h | 08 표준 공수 기준 | [원터치 확인] 공수가 크기와 관계없이 고정인지 |
| 간접비율 | 자유 코드 | % | (자재 + 임률 + 외주) × % | [원터치 확인] 적용 순서 |
| 외주 가공 | 08 공정 코드(외주 공정 = 설정 QTE_OUTSOURCED_PROCESS_CODES) | 원/set·lot·회·건·대·식·EA(1대 1회), 원/md, 원/h | 외주 공정은 임률 대신 외주 가공비. 단가 없으면 빠진 입력값 | [원터치 확인] 공정별 외주 여부, 외주 단가 대상 코드 체계 |

## 원터치·경동에 확인할 질문

1. 표준 BOM 상세의 수량 산식을 계산 가능한 형식(변수 D·H·t 등)으로 받을 수 있는가? 원문 산식("π×D ÷ 판 폭")의 판 폭은 어떤 규격인가?
2. 재질별 밀도와 자재 단가 단위(원/kg, 원/장)를 어떻게 쓰는가?
3. 임률은 공정별 고정 공수 × 임률인가, 크기(D·H)에 따라 공수가 바뀌는가?
4. 간접비율(일반관리비·이윤 등)의 적용 순서와 대상(자재만, 자재+노무+외주)
5. 금액 반올림 단위(원·십원·천원)와 방식, 줄별인지 합계인지
6. 어떤 공정이 외주인가(08 양식에 외주 여부 열 추가 가능?), 17 외주 단가의 대상 코드는 무엇을 가리키는가
