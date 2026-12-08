# 회사별 브랜치 나누기 — 분류표와 설계안 (2026-12-08)

두 회사를 함께 다루는 내부 문서다. **아직 브랜치를 만들지 않았다.** 아래 "지금 나누지 않은 까닭"이 풀리면 "순서"대로 한다.

## 목표

| 브랜치 | 들어 있는 것 | 누가 쓰나 |
|---|---|---|
| `main` | 공통 코드만(회사 폴더 없음) + 테스트 전용 회사 | 공통 기능 개발 |
| `kyungdong` | main + 경동 전용 파일 | 경동 배포 |
| `onetouch` | main + 원터치 전용 파일 | 원터치 배포 |

공통 변경은 main에 넣고 두 회사 브랜치로 병합한다. 회사 전용 변경은 그 회사 브랜치에만 넣는다.

## 지금 나누지 않은 까닭

1. **쌓인 PR이 병합되지 않았다.** #52 → #53 → #54 → #55가 main에 들어가기 전에 회사 브랜치를 main에서 따면 견적 작성 기능이 빠지고, 쌓인 맨 끝에서 따면 검토하지 않은 변경이 회사 브랜치에 먼저 들어간다.
2. **한 회사 폴더를 지우면 테스트가 깨진다.** 백엔드 테스트 14개 파일이 회사를 이름이 아니라 프로필의 성질로 고른다(설치된 회사 가운데 "중량 견적을 쓰는 회사", "견적 구조 원가를 쓰는 회사"). 한 회사만 남기면 조건에 맞는 회사가 없어 그 테스트들이 실패한다. 테스트를 지우거나 건너뛰지 않고 나누려면 아래 "먼저 할 일"이 필요하다.
3. **공통 화면에 회사 고유의 말이 남아 있다.** `scripts/check_company_words.py` 기준으로 아직 치우지 못한 곳이 22개 파일 79번이다(기준선 `scripts/company_words_baseline.json`). main을 "공통만"으로 만들려면 이것을 회사 폴더로 옮겨야 한다.

## 분류표

### 공통 (main에 남는다)

| 경로 | 내용 | 비고 |
|---|---|---|
| `backend/app/` (`companies/<회사>/` 제외) | API, 모델, 공통 틀(견적 작성 층 포함) | `companies/__init__.py`와 프로필 읽는 코드는 공통 |
| `backend/alembic/` | migration 41개 | 표는 두 회사가 같다. 한 회사만 쓰는 표도 공통 migration에 있다(아래 "정할 것") |
| `backend/tests/` | 테스트 105개 파일, 테스트 전용 회사 `company_fixtures/testco` | 회사를 성질로 고르는 14개 파일은 "먼저 할 일" |
| `backend/simulator/` (`<회사>/` 제외) | 가상 데이터 공통 흐름, 회사 생성기로 넘기는 껍데기 | |
| `backend/data_requests/` | 자료 요청 템플릿 생성 | 회사별 내용이 섞였는지 나눌 때 다시 본다 |
| `frontend/src/`, `frontend/e2e/helpers.ts`, `frontend/e2e-readonly/` | 화면, e2e 도우미 | 회사 고유의 말 22개 파일은 "먼저 할 일" |
| `scripts/`, `docker-compose*.yml`, `deploy/prod/`, `.github/workflows/ci.yml` | 실행·검사·배포 틀 | `scripts/dev.sh`는 `deploy/<회사>/`가 있는 회사만 다룬다(이미 그렇다) |
| `docs/` 바로 아래(`decisions.md`, `agent-design.md`, `roadmap.md`, `two-track-gap-analysis.md`, `branching.md`), `docs/tasks/`, `docs/notes/`, `docs/spikes/`, `spikes/cad/` | 두 회사를 함께 다루는 내부 문서 | 회사 브랜치에 그대로 두면 상대 회사 이름이 보인다(아래 "정할 것") |
| `CLAUDE.md`, `README.md`, `.claude/` | 작업 규칙 | 나눈 뒤 브랜치 규칙을 더한다 |

### 경동 전용 (`kyungdong` 브랜치에만)

| 경로 | 파일 수 |
|---|---|
| `backend/app/companies/kyungdong/` | 17 |
| `backend/simulator/kyungdong/` | 8 |
| `deploy/kyungdong/` | 3 |
| `docs/kyungdong/` | 17 |
| `docs/kyungdong-baseline.md`, `docs/tasks/07-kyungdong-baseline.md`, `docs/demo/kd-*.md` | 4 |
| `frontend/e2e/screens.spec.ts`(e2e 바로 아래 묶음) | 지금은 "회사 폴더가 없는 회사의 기본 묶음"이다. `frontend/e2e/companies/kyungdong/`로 옮긴다 |

### 원터치 전용 (`onetouch` 브랜치에만)

| 경로 | 파일 수 |
|---|---|
| `backend/app/companies/onetouch/` | 9 |
| `backend/simulator/onetouch/` | 5 |
| `deploy/onetouch/` | 3 |
| `docs/onetouch/` | 36 |
| `frontend/e2e/companies/onetouch/` | 1 |

## 먼저 할 일 (나누기 전, main에서)

1. #52 ~ #55 병합.
2. 회사를 성질로 고르는 테스트 14개 파일을 테스트 전용 회사로 돌리게 바꾼다. 방법: `tests/company_fixtures/`에 성질별 테스트 회사 프로필(중량 견적 회사, 견적 구조 회사)을 두고, 실제 회사 모듈이 필요한 테스트(도면 규칙, 견적 도구)는 회사 폴더 안 `backend/app/companies/<회사>/tests/`로 옮겨 그 회사 브랜치에서만 돈다. 테스트 수는 줄지 않는다(자리만 옮긴다).
   - **진행 (2026-12-08, SPLIT-2)**: 재 보니 14개 파일이 아니었다. 회사 폴더를 하나씩 가리고(`app/companies/<회사>`, `simulator/<회사>`, `tests/companies/<회사>`를 빈 폴더로 덮어) 백엔드 전체를 돌린 결과다.

     | | 손대기 전 | 1단계 뒤 |
     |---|---|---|
     | 평소(두 회사 다 있음) | 1,249 통과 | 1,249 통과 |
     | 원터치 폴더 없음(경동 브랜치) | 14개 파일, 실패·오류 60 | 5개 파일, 실패 15 |
     | 경동 폴더 없음(원터치 브랜치) | 43개 파일(24개는 수집부터 실패, 테스트 300여 개가 돌지 못함) | 14개 파일, 실패 22(수집 오류 없음) |

   - **1단계에서 한 것**: 회사 전용 테스트의 자리를 `backend/tests/companies/<회사>/`로 정했다(위에 적은 `app/companies/<회사>/tests/`가 아니다 — 공용 fixture인 `tests/conftest.py`가 그대로 적용되게 하려는 것이다. 회사 브랜치를 만들 때 이 폴더도 함께 지운다). 경동 22개 파일(도면·BOM·원가·견적서·자료 요청 표·가상 도면 흐름과 그 도우미), 원터치 8개 파일(현장·부재 목록·중량 견적·현장 작업지시)을 옮겼다. 두 회사가 섞여 있던 견적 도구 테스트와 흐름 테스트는 회사별 파일로 나눴고, 공용 도우미는 `tests/flow_helpers.py`로 뺐다. 테스트 수는 그대로다(1,249).
   - **남은 것(2단계)**: 아래 파일의 일부 테스트가 아직 한 회사에 기댄다. 테스트마다 "그 회사의 값을 보는 것(회사 폴더로)"인지 "공통 동작을 보는 것(테스트 전용 회사로)"인지 가려야 한다.
     - 가상 생산 시나리오를 "설치된 첫 회사"에서 가져오는 테스트(`scenario_company()`): `test_eto_simulator`, `test_shp_shipments`, `test_kpi_quality`, `test_kpi_lead_time`, `test_shp_lot_trace`, `test_shp_claims`, `test_prc_results`, `test_prc_history_analysis`, `test_notifications`, `test_inb_lot_history`, `test_dsh_status`, `test_rag_documents`. 기대값이 한 회사의 공정·검사에 맞춰져 있다. 테스트 전용 회사에 가상 시나리오를 두는 것이 맞아 보인다.
     - 회사 프로필의 값을 보는 테스트: `test_company_profile_plan_values`, `test_company_scenarios`, `test_iot_equipment_config`, `test_company_import_forms`, `test_data_environment`.
     - 두 회사 이름을 직접 쓰는 `test_company_separation`: 나눈 뒤에는 "남은 회사 + 테스트 전용 회사"로 다시 써야 한다.
     - main을 "회사 폴더 없음"으로 만들면 위와 별개로 `scenario_company()`를 쓰는 공통 테스트 20여 개 파일이 기댈 회사가 없어진다. 이것도 테스트 전용 회사의 시나리오로 풀린다.
3. e2e 바로 아래의 묶음을 `frontend/e2e/companies/kyungdong/`로 옮기고, 공통 묶음(로그인, 없는 주소, 권한)은 테스트 전용 회사로 돌 수 있는지 본다.
4. 공통 화면의 회사 고유의 말 22개 파일을 회사 프로필의 문구로 옮긴다(기준선을 0으로).
5. CI: main은 테스트 전용 회사로만, 회사 브랜치는 그 회사로 backend·e2e를 돌리게 `ci.yml`의 브랜치 조건을 더한다.

## 순서 (먼저 할 일이 끝난 뒤)

1. 태그 `before-company-split`을 main에 달고 push.
2. `kyungdong`, `onetouch` 브랜치를 main에서 만들고, 각 브랜치에서 상대 회사 전용 파일을 지우는 커밋을 올려 push.
3. main에서 두 회사 전용 파일을 지우는 PR을 만든다(병합은 사용자가). 병합 전까지 main은 지금 그대로다.
4. `scripts/dev.sh`, `CLAUDE.md`, `README.md`, `/menu-dev`, 배포 문서에 "공통은 main, 회사 것은 회사 브랜치"를 적는다.
5. 확인: 세 브랜치에서 각각 검사 전체, 회사 브랜치에 상대 회사 이름이 없는지(`git grep`), 두 회사 가상 환경에서 e2e.

하지 않는 것: 강제 push, 기록 다시 쓰기, 브랜치 삭제. GitHub의 기본 브랜치와 보호 규칙은 사용자가 정한다.

## 사용자가 정할 것

- 두 회사를 함께 다루는 내부 문서(`docs/decisions.md` 등)를 회사 브랜치에도 둘지. 두면 회사 브랜치에 상대 회사 이름이 남는다. [제안] main에만 두고 회사 브랜치에서는 지운다.
- 한 회사만 쓰는 표의 migration을 공통에 계속 둘지. [제안] 그대로 둔다(migration 번호가 한 줄로 이어져야 하고, 빈 표는 해가 없다).
- GitHub에서 할 설정: `kyungdong`·`onetouch` 브랜치 보호(직접 push 금지, CI 통과 필수), 기본 브랜치는 main 그대로.
- 회사 브랜치로 나눈 뒤 공통 변경을 회사 브랜치에 넣는 방법: main → 회사 브랜치 병합 PR(사람이 병합) [제안].
