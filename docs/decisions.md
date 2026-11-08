# 기술 결정 기록

| 결정 | 이유 |
|---|---|
| Next.js 대신 React + Vite Single Page Application | 서버는 FastAPI 하나로 충분하고, 프런트엔드는 정적 SPA로 단순하게 유지한다. |
| 서버는 FastAPI 하나 | 서버가 하나면 배포·인증·로그 지점이 하나로 모여 초기 운영이 단순하다. |
| SQLAlchemy 2.x 동기 방식 + 동기 엔드포인트 | 비동기보다 코드가 단순하고 초급 개발자가 이해하기 쉽다. 현재 규모에서 성능 문제는 없다. |
| 테스트 전용 DB(`db-test`, 이름은 `_test`로 끝남, tmpfs) 분리 | 테스트가 개발 DB 데이터를 바꾸거나 지우지 않게 한다. |
| 테스트 DB 안전장치(`tests/safety.py`) | 빈 값, `_test`가 아닌 이름, DATABASE_URL과 같은 DB(호스트·포트·DB 이름 기준)면 접속 전에 실행을 거부한다. 통과 후 DATABASE_URL을 테스트 URL로 덮어써 어떤 경로로도 개발 DB를 건드리지 않게 한다. |
| 기동 시 fail fast, 실행 중 장애는 503 | migration이 적용되지 않은 API가 떠 있으면 안 되므로 기동 시 migration 실패는 즉시 종료한다. 정상 기동 후 DB가 잠깐 끊기는 것은 흔한 일이므로 프로세스는 유지하고 /health만 503을 반환하다가 자동 복구한다. |
| `pool_pre_ping=True`, 접속 timeout 3초 | DB 재시작 뒤 끊어진 풀 연결을 사용 전에 감지해 교체하고, DB가 응답하지 않을 때 요청이 오래 멈추지 않게 한다. |
| 호스트 포트는 127.0.0.1에만 바인딩 | 개발 DB와 API를 같은 네트워크의 다른 기기에 노출하지 않는다. 컨테이너 내부는 0.0.0.0으로 수신한다. |
| 개발 환경에서 Vite `/api` proxy 사용 | 브라우저 코드는 상대 경로만 사용해 백엔드 주소를 하드코딩하지 않는다. 운영 환경의 경로 구성은 추후 결정한다. |
| Node.js 26 LTS (`.nvmrc`=26, 이미지 `node:26-slim`) | 2026-10-28 Active LTS 진입, 지원 종료 2029-04-30 (nodejs.org Release schedule 확인). Node 24는 2026-10-20부터 Maintenance 단계라 새 프로젝트에는 26을 택했다. |
| uv 0.13.7 고정 | 작업 시작 시점(2026-11-05)의 최신 안정 버전. Dockerfile(`ghcr.io/astral-sh/uv:0.13.7`)과 GitHub Actions(`setup-uv` version)에 같은 버전을 쓴다. |
| 프런트엔드 린터는 Oxlint (create-vite 9.3.3 기본값) | create-vite에는 ESLint 옵션도 있지만(vitejs/vite PR #22638) 기본값은 Oxlint이며 ESLint 옵션은 향후 제거될 수 있다고 명시되어 있다. 템플릿 기본 TypeScript 7과의 조합 위험도 피하기 위해 템플릿 기본값을 그대로 따른다. |
| 템플릿은 공식 CLI `create-vite@9.3.3`으로 생성 | node:26 컨테이너에서 호스트 UID로 비대화형 실행. 이후 예시 화면·이미지·CSS를 제거하고 `strict: true`를 명시했다. |
| 컨테이너 사용자 UID/GID = 호스트 사용자 (`HOST_UID`/`HOST_GID` 빌드 인자) | bind mount에 생기는 파일(lock 파일, node_modules, 캐시)이 root 소유가 되지 않게 한다. |
| Python 가상환경은 이미지 안 `/opt/venv`에만 둔다 (volume 없음) | named volume을 쓰면 이미지 재빌드 후에도 예전 의존성이 남아 lock 파일과 실행 환경이 어긋난다. 의존성이 바뀌면 `docker compose up --build`. |
| node_modules는 bind mount 안에 두고 컨테이너 시작마다 `npm ci` | 항상 package-lock.json과 일치하게 한다. 시작 시간이 늘어나는 것은 감수한다. named volume은 개발 DB(`pgdata`) 하나뿐이다. |
| Compose는 `env_file` 대신 `environment:`에 `${VAR:?}`로 필요한 값만 전달 | .env가 없을 때도 `docker compose config` 검증이 가능하고, 서비스마다 받는 값이 명확하다. |
| Alembic 대상 URL은 `config.attributes`로 전달 (`set_main_option` 미사용) | ConfigParser가 `%`를 특수문자로 해석해 비밀번호에 따라 오류가 나는 것을 피한다. 실행 시 DB 이름만 로그에 남긴다. |
| (T1, QTE-01) DWG 변환은 LibreDWG `dwg2dxf`를 별도 프로세스로 실행하고, 변환 단계는 교체 가능하게 설계한다. 대안은 ODA File Converter(라이선스 확인 후) | T1 검증에서 고유 DWG 330개 중 327개(99.1%)가 변환·읽기에 성공했다. LibreDWG는 GPL이라 라이브러리로 링크하지 않는다. 변환기를 바꿔도 뒤 단계가 영향을 받지 않게 한다. (docs/spikes/cad-spike-01.md) |
| (T1, QTE-01) 도면 단위는 파일 값(`$INSUNITS`)을 신뢰하지 않고 업로드 시 사용자 확인(기본 mm). 치수 측정값 대비 표시값 비율로 보조 추정한다 | T1 자료의 83.5%가 단위 미설정(0 또는 없음)이었다. |
| (T1, QTE-01) 치수는 기하 측정값과 표시 텍스트를 모두 저장하고, 차이가 크면 "검토 필요"로 표시한다 | T1 자료의 치수 19.2%가 표시 텍스트를 덮어써 측정값과 다를 수 있다. |
| (T1, QTE-04) 부품표 재구성은 격자선 기반 방식으로 원터치 도면 확보 후 재검토한다 | 텍스트 좌표만으로 표를 재구성하는 실험은 0/3 실패였다. |
| (T1, QTE-01) CAD 처리 작업은 파일당 메모리 상한, 시간 제한, 실패 기록을 둔다 | T1에서 큰 도면 1개의 렌더링이 메모리 상한(2g)을 넘어 강제 종료됐다. 한 파일의 실패가 전체 처리를 멈추지 않게 한다. |
