# 회사별 브랜치 (2026-12-10에 나눴다)

두 회사를 함께 다루는 내부 문서다. main에만 있고 회사 브랜치에는 없다.
나누기 전의 분류표·준비 과정(SPLIT-1 ~ SPLIT-3)은 태그 `before-company-split`의 이 파일에 있다.

## 지금 구조

| 브랜치 | 들어 있는 것 | `.env.example`의 기본 회사 | 여기서 하는 일 |
|---|---|---|---|
| `main` | 공통 코드만(회사 폴더 없음) + 테스트 전용 회사 | `testco`(테스트 전용) | 공통 기능 개발, 백엔드 테스트·린트·프런트 검사 |
| `kyungdong` | main + 경동 전용 파일 | `kyungdong` | 경동 화면 확인·e2e·배포 |
| `onetouch` | main + 원터치 전용 파일 | `onetouch` | 원터치 화면 확인·e2e·배포 |

회사 전용 파일(회사 브랜치에만 있다):
`backend/app/companies/<회사>/`, `backend/simulator/<회사>/`, `backend/tests/companies/<회사>/`, `deploy/<회사>/`,
`docs/<회사>/`, `frontend/src/companies/<회사>/`, `frontend/e2e/companies/<회사>/`, `.claude/rules/company.md`.
경동은 여기에 `docs/kyungdong-baseline.md`, `docs/demo/kd-*.md`, `docs/demo/qte-01-02-checklist.md`가 더 있다.

main에만 있는 것(회사 브랜치에서는 지웠다): 두 회사 이름이 나오는 내부 문서 —
`docs/agent-design.md`, `docs/branching.md`, `docs/decisions.md`, `docs/roadmap.md`, `docs/two-track-gap-analysis.md`,
`docs/demo/`(회의 시연 순서), `docs/spikes/`, `docs/tasks/`.

브랜치마다 값이 다른 파일은 둘뿐이다: `.env.example`(`COMPANY`·`POSTGRES_DB`·`DB_VOLUME` 세 줄)과
`scripts/company_words_baseline.json`. main에서 이 줄들을 고치면 내려보낼 때 충돌하므로 고치지 않는다.

## 일하는 순서

### 공통 변경 (모델·migration·공통 API·공통 화면·공통 테스트·스크립트)

1. `git switch main && git pull` → `git switch -c feat/<작업ID>-<이름>` → 작업 → 검사(백엔드 전체, 프런트, 스크립트 검사) → push → **main으로 가는 PR**.
2. 회사 브랜치마다 내려보낸다(두 번 한다).
   `git switch <회사> && git pull` → `git switch -c feat/<작업ID>-<회사>` → `scripts/sync_from_main.sh`(아직 main에 병합되지 않은 PR을 받을 때는 `scripts/sync_from_main.sh origin/feat/<작업ID>-<이름>`) → 회사 전용 변경이 있으면 그 위에 얹는다 → 검사(백엔드 전체, 그 회사 e2e) → push → **그 회사 브랜치로 가는 PR**.
3. 병합 순서: main PR 먼저, 그다음 회사 PR. 모두 **병합 커밋**으로 합친다(아래 "지키는 것").

### 회사 전용 변경 (회사 프로필·회사 모듈·회사 화면·회사 가상 데이터·회사 테스트·회사 e2e·회사 문서)

`git switch <회사> && git pull` → `git switch -c feat/<작업ID>-<이름>` → 작업 → 검사 → push → 그 회사 브랜치로 가는 PR.

### `scripts/sync_from_main.sh`가 하는 일

- 가져올 곳(기본 `origin/main`)을 병합하되 커밋하지 않고 멈춘다.
- 회사 브랜치에서 지운 파일(main에만 두는 내부 문서)을 main이 고쳐서 생긴 충돌은 지운 채로 정리한다. 그 밖의 충돌은 사람이 푼다.
- 브랜치 범위 검사가 통과해야 병합 커밋을 만든다. 다른 회사의 폴더·이름이 따라 들어오면 여기서 멈춘다.

## 검사

| 검사 | 무엇을 막나 | 어디서 |
|---|---|---|
| `scripts/check_branch_scope.py` | 회사 브랜치에 다른 회사의 폴더·이름, main에 어느 회사 것이든 | CI `sync`, 내려받기 스크립트 |
| `scripts/check_features_sync.py` | 이 브랜치 회사의 요구사항 문서 기능 표와 `features.json`의 차이(main은 `features.json`만) | CI `sync` |
| `scripts/check_company_words.py` | 공통 코드에 회사 고유의 말 | CI `sync` |
| `scripts/check_prod_image.sh` | 배포용 이미지에 다른 회사의 폴더·이름 | 이미지 만들 때 |
| 백엔드 전체(pytest) | 회사 브랜치는 공통 + 그 회사 테스트, main은 공통 테스트(테스트 전용 회사) | CI `backend` |
| 브라우저 테스트(e2e) | 회사 브랜치에서 그 회사 묶음 | 개발 컴퓨터(`scripts/dev.sh e2e`). CI에는 없다 |

CI 파일(`.github/workflows/ci.yml`)은 세 브랜치가 같다. 브랜치마다 결과가 갈리는 것은 `.env.example`의 `COMPANY` 값과
들어 있는 회사 폴더뿐이다.

범위 검사의 예외(더 늘리지 않는다)
- 옛 migration 7개(0003~0007, 0010, 0011): 2026-11-21 이전의 데이터 등급 이름으로 회사 코드 문자열이 남아 있다. 이력이라 고치지 않는다.
- 줄 끝에 `branch-scope: 옛 값` 표시가 있는 테스트 두 줄(위 migration이 다루는 옛 값을 시험한다).
- main에서만: 위 "main에만 있는 것"의 내부 문서.

회사 이름 목록은 `scripts/company_names.txt`에 글자를 뒤집어 적어 둔다(모든 브랜치에 있는 파일이라 그대로 적으면 회사
브랜치에서 다른 회사 이름이 검색된다).

## 지키는 것

- **병합 커밋으로 합친다(squash·rebase 병합 금지).** 회사 브랜치는 main의 "회사 파일 삭제" 커밋(`0375ef5`)을 `-s ours`로 "받은 것으로만" 적어 두었다. 이 이력이 이어져 있어야 다음에 main을 병합할 때 회사 파일이 지워지지 않는다. main PR을 squash로 합치면 이 커밋이 main의 이력에 남지 않아, 다음 내려받기에서 회사 파일을 지우는 변경이 다시 들어온다.
- 회사 브랜치를 main이나 다른 회사 브랜치로 병합하지 않는다(방향은 main → 회사 브랜치뿐).
- 강제 push, 기록 다시 쓰기, 브랜치 삭제를 하지 않는다.
- 회사가 늘면: main에서 `scripts/company_names.txt`에 한 줄을 더하고, main에서 새 브랜치를 따서 회사 폴더를 더한다.

## 처음 나눌 때 한 것 (2026-12-10, SPLIT-4)

1. main(`3bcc807`)에 태그 `before-company-split`.
2. 그 지점에서 `kyungdong`, `onetouch` 브랜치를 만들고 상대 회사 전용 파일을 지운 커밋을 올렸다.
3. main용 작업 브랜치 `feat/split-4-common`: 공통 준비(범위 검사, CI, e2e 묶음을 회사 폴더로, 문서) → 회사 파일 삭제 커밋.
4. 회사 브랜치용 작업 브랜치(`feat/split-4-kyungdong`, `feat/split-4-onetouch`): 공통 준비를 병합 → 삭제 커밋을 `-s ours`로 적기 → 내부 문서 지우기 → 회사 규칙 파일(`.claude/rules/company.md`) → 회사 브랜치의 기본 회사 값.

잰 값(백엔드 전체): 나누기 전 1,298 통과 / main 916 통과·건너뜀 1 / 회사 브랜치의 값은 각 PR에 적었다.
건너뜀 1건은 설비 수집 흐름 테스트다(설비 구성이 있는 회사가 없으면 대상 목록이 빈다).

## [가정]으로 정한 것

- 내부 문서는 main에만 둔다(회사 브랜치에서 지운다). 코드 주석이 가리키는 `docs/agent-design.md` 등은 main의 문서를 뜻한다.
- CLAUDE.md의 회사별 규칙(자료 위치, 승인 범위, 기록 위치)은 회사 브랜치의 `.claude/rules/company.md`로 옮겼다. main의 CLAUDE.md에는 회사 이름이 없다.
- 기능 목록의 기준: 회사 브랜치에서는 그 회사 요구사항 문서의 기능 표와 `features.json`을 견준다. main에는 견줄 문서가 없어 `features.json` 자체(45개, 중복, 경로)만 본다. 경동 계획서의 모듈 이름 "데이터관리"는 화면 메뉴 "데이터허브관리"와 달라 문서에 대응 한 줄을 적었다.
- main의 `.env.example` 기본 회사는 테스트 전용 회사 `testco`다. 이 값으로는 화면이 뜨지 않는다(앱은 회사 폴더가 있어야 뜬다). compose 설정 검사와 테스트에만 쓴다.
- 줄임말(DB·볼륨 이름의 `kd`/`ot`, 요구사항 번호 접두어 `KD-`)은 범위 검사 대상이 아니다. `docker-compose.yml`의 볼륨 선언에는 두 회사의 볼륨 이름이 줄임말로 남아 있다(브랜치마다 다르게 두면 내려보낼 때마다 충돌한다).
- CI에 e2e는 넣지 않았다(이미지 3.7GB, 한 번에 6~15분).
- 한 회사만 쓰는 표의 migration은 공통에 둔다(번호가 한 줄로 이어져야 한다).

## 사용자가 GitHub에서 할 설정 (Claude는 바꾸지 않았다)

1. Settings → Branches → Add branch ruleset(또는 protection rule): 대상 `main`, `kyungdong`, `onetouch`.
2. "Require a pull request before merging" 켜기(직접 push 금지).
3. "Require status checks to pass" 켜고 검사 넷을 고른다: `backend`, `frontend`, `sync`, `compose`.
4. "Block force pushes"와 "Restrict deletions" 켜기.
5. Settings → General → Pull Requests: "Allow merge commits"만 켜고 "Allow squash merging"·"Allow rebase merging"은 끈다(위 "지키는 것").
6. 기본 브랜치는 `main` 그대로 둔다.
