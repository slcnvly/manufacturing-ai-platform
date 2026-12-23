# 수주견적AI관리(QTE) 시연 대본 — 경동 양식 기준 (KD·QTE)

> 2026-11-21: 이 문서의 환경 전환 방법(`DATA_ENVIRONMENT`, `DB_VOLUME=pgdata`/`pgdata_reference`, `REFERENCE_DATA_LABEL`)은 옛 구조다. 지금은 회사 × 데이터 종류 구조이며 전환 방법은 README "데이터 환경 전환"을 따른다(synthetic = `.env` 기본, reference = `deploy/kyungdong/real.env`).

대상 기능: HUB-01(기초데이터 양식 업로드), QTE-01(CAD도면분석), QTE-02(객체 인식 결과 관리).
QTE-04(BOM 생성)·QTE-03(규칙 원가)는 QTE-2에서 추가했다(R6·R7, S5~S8).

환경을 둘로 나눈다(docs/decisions.md 2026-11-11). **reference DB에 synthetic 데이터를 넣지 않는다.**

| 환경 | 데이터 | 보여줄 흐름 | 상단 표시 |
|---|---|---|---|
| reference | 실제 경동 양식·도면 | 양식 업로드(오류·경고) → 실제 DWG 변환·추출 → Feature 검토 → "템플릿 없음"·"빠진 입력값" | 참고 데이터(경동글로벌텍) |
| synthetic | 가상 양식·가상 압력용기 도면 | 도면 치수 → Feature → (QTE-2) BOM·견적 전체 흐름 | 가상 데이터 환경 |

## 1. 사전 준비

```bash
cd ~/projects/manufacturing-ai-platform
# cad-worker 이미지(처음 한 번, spike 이미지 필요: README "CAD 도면 처리")
docker compose --profile cad build cad-worker
# 가상 시연 파일(synthetic 환경용)
docker compose exec backend python -m simulator.cad write --out .synthetic/cad
docker compose exec backend python -m simulator.baseline write --out .synthetic/baseline/baseline_form.xlsx
# (synthetic 환경, S2 양식 확정 뒤) 가상 템플릿에 시스템용 산식 채우기 — reference 환경에서는 거부된다
docker compose exec backend python -m simulator.qte seed-formulas
```

- reference DB 관리자 계정이 없으면 만든다(reference 환경으로 전환한 뒤 `python -m app.cli create-admin`).
- 실제 경동 파일(양식 xlsx, DWG)은 저장소 밖 `~/reference-data/kyungdong/`에 있다. 화면 업로드 때 Windows 탐색기에서 `\\wsl$\...` 경로로 고른다. 바탕화면 등 다른 곳에 복사하지 않는다.

## 2. 환경 전환 절차

`.env`의 세 값을 같이 바꾸고 db·backend·cad-worker를 다시 만든다. 데이터는 각 볼륨에 남는다.

| 값 | synthetic | reference |
|---|---|---|
| `DATA_ENVIRONMENT` | synthetic | reference |
| `DB_VOLUME` | pgdata | pgdata_reference |
| `POSTGRES_DB` | app | app_reference |
| `REFERENCE_DATA_LABEL` | (비움) | 경동글로벌텍 |

```bash
# .env 수정 후. reference로 전환할 때는 backend보다 먼저 백업(README "데이터 환경 전환")
# reference로 전환할 때: backend를 띄우기 전에 백업한다(backend는 기동할 때 migration을 적용한다)
docker compose stop backend cad-worker
docker compose up -d --force-recreate db                  # .env가 reference 값인 상태
mkdir -p ~/backups/reference && chmod 700 ~/backups ~/backups/reference
f=~/backups/reference/app_reference_$(date +%Y%m%d_%H%M%S).dump
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$f" && chmod 600 "$f"
docker compose exec -T db pg_restore -l < "$f" | grep -c "TABLE DATA"   # 0보다 크면 백업 정상
docker compose --profile cad up -d --force-recreate db backend cad-worker
docker compose logs backend --since 1m | grep "DB 환경 표식"   # "확인: reference" 또는 "확인: synthetic"
```

- 브라우저를 새로 고쳐 상단 표시가 바뀌었는지 확인한다. 로그인 세션은 DB마다 따로라 다시 로그인한다.
- **reference DB에 migration을 적용하기 전에는 반드시 `pg_dump` 백업을 먼저 만든다**(저장소 밖 `~/backups/reference/`, 날짜·시각 붙은 파일). backend가 기동할 때 migration을 자동 적용하므로 reference로 전환할 때마다 backend보다 먼저 백업한다. 백업 파일은 커밋하지 않는다(저장소 밖). 복원(`pg_restore --clean`)은 기존 데이터를 덮어쓰므로 사용자 확인 후에만 한다.
- 값을 하나라도 빠뜨리면 backend가 "DB 환경 불일치로 기동 중단"으로 멈춘다(의도한 안전장치). 세 값을 다시 확인한다.

## 3. 시연 순서

### 3-1. reference 환경 (실제 경동 자료)

| # | 화면 | 동작 | 설명할 한 문장 |
|---|---|---|---|
| R1 | 상단 | "참고 데이터(경동글로벌텍)" 확인 | 납품 대상이 아닌 개발 기준 자료입니다. |
| R2 | 데이터통합관리 → 기초데이터 양식 업로드 | 경동 양식 v1.6 이력 선택(이미 확정) | 시트별 오류·경고와 신규·변경 건수를 시스템이 찾아냅니다(21 견적 금액 누락 1건 제외 확정). |
| R3 | CAD도면분석 | 실제 DWG 업로드 → "처리 중" → "완료" | LibreDWG로 DXF 변환 후 ezdxf로 구조·텍스트를 읽습니다. 변환한 DXF는 저장하지 않습니다. |
| R4 | 객체 인식 결과 관리 | 미리보기, Feature 표(출처·신뢰도·근거) | 재질·직경·두께를 텍스트 규칙으로 제안하고, 사람이 확정합니다. |
| R5 | 같은 화면 | 값 하나 수정 → 저장 → 이력 | 수정 이력은 골든 데이터 후보입니다. |
| R6 | BOM자동생성 | 필수 Feature 확정한 실제 도면 → BOM 만들기 | 실제 도면은 모델 코드가 실제 템플릿과 연결되지 않아 "템플릿 없음"이 나옵니다(표준 BOM 템플릿 1개뿐). |
| R7 | 견적자동산출 | 같은 도면 원가 | 줄이 없거나 "빠진 입력값: 자재 단가·임률·표준 공수"로 표시되고 합계는 "불완전"입니다. 0원으로 계산하지 않습니다. |

### 3-2. synthetic 환경 (가상 도면, 전체 흐름)

| # | 화면 | 동작 | 설명할 한 문장 |
|---|---|---|---|
| S1 | 상단 | 회사 이름 확인(2026-12-23 PM 결정으로 화면에 데이터 종류 표시는 없다. 환경은 `scripts/dev.sh status`로 미리 확인) | 여기부터는 가상 데이터입니다. |
| S2 | 기초데이터 양식 업로드 | `baseline_form.xlsx` 업로드 → 전체 확정 | 같은 양식 구조로 만든 가상 데이터입니다. |
| S3 | CAD도면분석 | `VD-0001_vessel_1000L.dxf`, `VD-0002_vessel_2000L.dxf` 업로드 | 치수가 다른 두 도면입니다. |
| S4 | 객체 인식 결과 관리 | 두 도면의 D·H·t 비교, VD-0001 모델 코드가 20 매핑으로 제안됨 | 도면 치수가 바뀌면 Feature가 바뀝니다. |
| S5 | 객체 인식 결과 관리 | VD-0001: 모델 코드·재질·D·H·t 확정 → "BOM 준비 완료" | 사람이 확정한 값만 BOM에 씁니다. |
| S6 | BOM자동생성 | VD-0001 → BOM 만들기 | 동체 판재 2장(산식 `ceil(pi*D*H/(plate_width*plate_length))`), 경판은 "산식 없음, 기준 수량 사용", 중량은 부피 × 밀도[가정]. 원문 산식은 참고로만 보입니다. |
| S7 | 견적자동산출 | VD-0001 원가 | 자재·임률·간접비 줄과 합계 "완전". 반올림 규칙[가정]이 화면에 나옵니다. 가상 단가입니다. |
| S8 | 객체 인식 결과 관리 → BOM자동생성 → 견적자동산출 | VD-0002(D 1400, H 1600, t 8)도 모델 코드 VM-R1000으로 확정 → BOM 만들기 → 원가 | **도면 치수가 바뀌면 BOM 수량(동체 2장 → 3장)과 원가가 바뀝니다.** (같은 도면의 H를 3000으로 고쳐 다시 만들어도 동체 4장) |
| S10 | 견적자동산출 → 견적서 | VD-0001 원가 아래 "견적서 만들기"(수량 3, 고객 "해담산업") | 단가 = 원가 합계, 금액 = 단가 × 3. 견적번호·유효기한[가정]이 나옵니다. **도면 → Feature → BOM → 원가 → 견적서까지 끝까지 이어집니다.** |
| S11 | (선택) 견적자동산출 | 단가 하나를 빼고(가상 양식 17에서 모터 단가 행 삭제 후 재업로드) BOM·견적서를 다시 만들기 | 견적서 단가·금액이 "미확정(원가 불완전)"으로, 빠진 입력값이 견적서에 그대로 보입니다. |
| S9 | 견적자동산출 | 조회(viewer) 역할로 로그인 | "단가·원가는 관리자·생산·견적 역할만 볼 수 있습니다." 견적서도 보이지 않고 API도 403입니다. |

## 4. 보여줄 수 없는 것

- 견적 정확도: 실제 원가가 0건이라 계산할 수 없다.
- 실제 도면의 20 매핑 자동 연결: 20 시트의 도면 49건은 CAD 폴더 파일과 이름이 맞지 않는다.
- 가상 데이터 결과는 실제 성능이 아니다.
