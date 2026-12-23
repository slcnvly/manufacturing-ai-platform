# QTE-01·QTE-02 화면 확인 목록

> 2026-11-21: 이 문서의 환경 전환 방법(`DATA_ENVIRONMENT`, `DB_VOLUME=pgdata`/`pgdata_reference`, `REFERENCE_DATA_LABEL`)은 옛 구조다. 지금은 회사 × 데이터 종류 구조이며 전환 방법은 README "데이터 환경 전환"을 따른다(synthetic = `.env` 기본, reference = `deploy/kyungdong/real.env`).

대상: QTE-01(CAD도면분석), QTE-02(객체 인식 결과 관리). 브라우저에서 직접 확인한다.
reference(실제 경동 도면)와 synthetic(가상 도면) 두 환경에서 확인한다. **reference DB에 synthetic 파일을 올리지 않는다.**

결과 칸에 ○(기대대로) / ×(다름, 메모에 실제 화면) / -(해당 없음)를 적는다.

## 0. 준비

```bash
cd ~/projects/manufacturing-ai-platform
# cad-worker 이미지가 없으면(처음 한 번, spike 이미지 필요: README "CAD 도면 처리")
docker compose --profile cad build cad-worker
# synthetic 시연 파일 2개(backend/.synthetic/cad/, gitignore 폴더)
docker compose exec backend python -m simulator.cad write --out .synthetic/cad
```

- 실제 경동 DWG는 저장소 밖 `~/reference-data/kyungdong/cad/`에 있다. 파일 선택 창에서 `\\wsl$\<배포판 이름>\home\<사용자>\reference-data\kyungdong\cad\` 경로로 고른다. 다른 곳에 복사하지 않는다.
- 업로드 상한은 20MB다. 새 세트에는 20MB를 넘는 DWG가 4개 있다(업로드 거부가 정상).

## 1. 환경 전환

`.env`의 네 값을 같이 바꾼 뒤 db·backend·cad-worker를 다시 만든다. 데이터는 볼륨별로 남는다(`down -v` 금지).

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
docker compose logs backend --since 1m | grep "DB 환경 표식"     # "확인: reference" 또는 "확인: synthetic"
docker compose --profile cad logs cad-worker --since 1m | grep "cad worker started"
```

- **reference DB에 migration을 적용하기 전에는 반드시 `pg_dump` 백업을 먼저 만든다**(저장소 밖 `~/backups/reference/`, 날짜·시각 붙은 파일). backend가 기동할 때 migration을 자동 적용하므로 reference로 전환할 때마다 backend보다 먼저 백업한다. 백업 파일은 커밋하지 않는다(저장소 밖). 복원(`pg_restore --clean`)은 기존 데이터를 덮어쓰므로 사용자 확인 후에만 한다.
- 값 하나라도 빠지면 backend가 "DB 환경 불일치로 기동 중단"으로 멈춘다(의도한 안전장치).
- 로그인 세션은 DB마다 따로다. 전환 후 브라우저를 새로 고치고 다시 로그인한다.

### reference DB 로그인 계정

reference DB에는 쓸 수 있는 관리자 계정이 없다(지난 확인용 임시 계정 `kd-verify`는 비활성, 비밀번호는 아무도 모른다).
reference 환경으로 전환한 뒤 본인 계정을 만든다. 비밀번호는 명령 인자가 아니라 입력 창으로 받으므로 셸 기록·로그에 남지 않는다.

```bash
docker compose exec backend python -m app.cli create-admin --login-id <아이디> --display-name <이름>
```

미팅 뒤에는 사용자 관리 화면에서 이 계정을 **비활성화**한다(삭제하지 않는다. 감사 로그 유지).

## 2. reference 환경 (실제 경동 도면)

| # | 화면 | 동작 | 기대 결과 | 결과 | 메모 |
|---|---|---|---|---|---|
| R0 | 상단 | 로그인 후 상단 확인 | "참고 데이터(경동글로벌텍)" 표시 | | |
| R1 | 수주견적AI관리 → CAD도면분석 | 도면 목록 확인 | 지난번 올린 실제 도면 15개가 "완료"로 보인다. 출처 열은 "reference (참고 데이터)" | | |
| R2 | CAD도면분석 | `.pdf` 등 다른 형식 선택 | ".dwg 또는 .dxf 파일만 올릴 수 있습니다." 안내, 업로드 안 됨 | | |
| R3 | CAD도면분석 | 20MB 넘는 DWG 업로드 | "파일 크기가 상한(20,971,520 바이트)을 넘습니다." 오류, 목록에 추가되지 않음 | | |
| R4 | CAD도면분석 | 새 세트 DWG 1개(2018 형식) 업로드 | "대기" → "처리 중" → "완료"(수 초~1분). 새로 고침 없이 상태가 바뀐다 | | |
| R5 | CAD도면분석 | 완료된 행 클릭 | 객체 인식 결과 관리 화면으로 이동, 같은 도면이 선택됨 | | |
| R6 | 객체 인식 결과 관리 | 미리보기(SVG) 확인 | 도면 형상이 보인다. 엔터티 5만 개 초과 도면은 "미리보기 없음: 엔터티가 많아…" 문구 | | |
| R7 | 같은 화면 | 구조 정보(형식·처리 시간·최대 메모리·경고) | DXF 버전, 처리 시간, 최대 메모리가 숫자로 보인다. 헤더 범위가 비정상인 도면은 경고에 "도면 범위 미상" | | |
| R8 | 같은 화면 | Feature 표 | 11개 Feature마다 값·출처(텍스트 규칙/치수/블록 속성/파일명/20 도면 매핑/사람 입력)·신뢰도(높음/중간/낮음/없음)·근거 | | |
| R9 | 같은 화면 | 근거·후보 펼치기 | 근거 텍스트·좌표·레이어, 다른 후보(출현 횟수)가 보인다 | | |
| R10 | 같은 화면 | 값이 없는 Feature | "(빈 값)", 신뢰도 "없음", 상태 "없음" | | |
| R11 | 같은 화면 | Feature 하나 수정 → 저장 | "저장했습니다.", 상태 "수정", 출처 "사람 입력", 수정 이력에 전·후·수정자·시각 | | |
| R12 | 같은 화면 | 다른 Feature 확정 | "확정했습니다.", 상태 "확정" | | |
| R13 | 같은 화면 | 다시 처리 | "다시 처리하도록 대기열에 넣었습니다. 사람이 고친·확정한 값은 유지됩니다." → 완료 후 R11·R12 값 그대로 | | |
| R14 | 같은 화면 | BOM 필수 Feature 상태 | 모델 코드·재질·D·H 등 "BOM 필수" 표시. 모두 확정 전에는 "BOM 준비 완료"가 아니다 | | |
| R15 | 사용자/시스템관리 → 감사 로그 | 최근 기록 | 업로드·수정·확정·재처리가 기록됨 | | |
| R16 | (조회 역할 계정이 있으면) 같은 화면 | 조회 역할로 로그인 | 업로드 버튼 대신 "도면 업로드는 관리자·영업·견적 역할만 할 수 있습니다.", 수정·확정 불가 | | |

## 3. synthetic 환경 (가상 도면)

| # | 화면 | 동작 | 기대 결과 | 결과 | 메모 |
|---|---|---|---|---|---|
| S0 | 상단 | 로그인 후 상단 확인 | 회사 이름이 보인다. 데이터 종류 표시는 없다(2026-12-23 PM 결정. 환경은 `scripts/dev.sh status`로 확인) | | |
| S1 | CAD도면분석 | `backend/.synthetic/cad/VD-0001_vessel_1000L.dxf`, `VD-0002_vessel_2000L.dxf` 업로드 | 둘 다 "완료". 출처 선택 칸과 출처 표시는 없다(환경의 값이 그대로 들어간다) | | |
| S2 | 객체 인식 결과 관리(VD-0001) | Feature 표 | 도면번호 VD-0001(블록 속성, 높음), 재질 SUS316L, D 1100, H 1400, t 6, 용량 1000, 설계압력 3.5 KG/CM2G, 노즐 4, 자켓 Y, 교반기 N | | |
| S3 | 객체 인식 결과 관리(VD-0002) | Feature 표 | 도면번호 VD-0002(텍스트 규칙, 낮음 — "DWG NO" 라벨 옆 글자), D 1400, H 1600, t 8, 용량 2000, 노즐 6, 교반기 Y | | |
| S4 | 같은 화면 | 두 도면 비교 | 도면 치수가 다르면 Feature 값이 다르다(D 1100↔1400, H 1400↔1600) | | |
| S5 | 같은 화면 | 모델 코드 | 가상 양식을 먼저 확정했다면 VD-0001 모델 코드가 "20 도면 매핑"(중간)으로 제안된다. 확정 전이면 빈 값 | | |
| S6 | 같은 화면 | 미리보기·경고 | 압력용기 형상과 표제란(DWG NO, SCALE)이 보인다. 도면 글자에 종류 표시는 없다. "도면 범위 미상" 경고는 나오지 않는다 | | |
| S7 | 같은 화면 | 수정·확정·다시 처리(R11~R13과 같음) | 사람 값 유지 | | |
| S8 | 같은 화면 | BOM 필수 Feature 모두 확정 | "BOM 생성에 필요한 Feature를 모두 확정했습니다." / "BOM 준비 완료" | | |

## 4. 끝나면

- 개발 스택을 synthetic으로 되돌린다(1장 표의 synthetic 값, 같은 명령).
- 다른 결과(×)가 있으면 메모와 함께 알려준다.
