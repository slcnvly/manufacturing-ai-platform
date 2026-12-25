# AWS 시연 서버 (가상 데이터) — 구성, 순서, 점검 결과

작성: 2026-12-20. 이 회사 전용 서버다. 다른 회사의 서버·주소·계정·DB·백업 버킷·경보와 하나도 같이 쓰지 않는다.
주소·자원 ID·지우는 명령은 저장소에 두지 않는다(저장소 밖 배포 기록 폴더).

## 1. 구성

```
브라우저 ──HTTPS──> [서버 1대(EC2 t3.medium)]
                     proxy(Caddy, 인증서 자동 발급) → frontend(nginx, 정적 파일) → backend → db(PostgreSQL + pgvector)
                                                                              cad-worker / scheduler / backup
매일: 서버 안 백업(pg_dump, 업무 DB 14일·설비 상태 전용 DB 3일 보관) → S3 버킷으로 복사(30일 보관)
```

- 서울 리전, Ubuntu 24.04, gp3 50GB(암호화), IMDSv2만, 고정 공인 주소(탄력적 IP).
- 이미지: `scripts/build_prod_images.sh onetouch ot-mes --with-simulator`(가상 데이터 생성기 포함, 배포용 이미지 검사 통과한 꼬리표만).
- 접속 주소: 도메인이 없어 **공인 주소에서 만들어지는 이름(sslip.io)** 으로 Let's Encrypt 인증서를 받았다 [가정]. 도메인을 받으면 배포 값의 `SITE_ADDRESS`, `ALLOWED_ORIGINS` 두 줄만 바꾼다.
- 보안 그룹: 들어오는 것은 80·443(전체)과 22(작업자 주소 /32 하나)뿐. DB·backend 포트는 밖에 열지 않는다.
- Agent·문서 색인·Vision은 꺼져 있다(OpenAI 키를 넣지 않았다).
- 자원 이름은 `ot-mfgai-demo-*`, 태그는 `Project=mfg-ai-onetouch`, `Company=onetouch`, `Env=demo`. 예산 알림은 이 태그로만 센다(월 60 USD, 80%·100%·예상 100%에서 메일).
- 장애 알림: 서버 상태·CPU 85%·디스크 80%·메모리 90% 경보 4개를 메일로(CloudWatch 에이전트가 디스크·메모리를 5분마다 보낸다).
- 서버 메모리는 4GB다. 큰 현장 도면을 처리하면 도면 처리기 상한(추출 3GB)에 가까워진다. 가상 자료 시연에는 충분하지만, 실제 큰 도면을 자주 처리하려면 t3.large(8GB)로 올린다.

## 2. 월 비용 (서울 온디맨드, 2026-12-20 기준 단가, 세금 제외)

| 자원 | 월 USD |
|---|---|
| EC2 t3.medium (0.052/시간 × 730) | 37.96 |
| EBS gp3 50GB | 4.56 |
| 공인 IPv4 주소 | 3.65 |
| 경보 4개 + 사용자 지표 2개 | 약 1.0 |
| S3 백업(30일 보관, 하루 1개 수백 KB) | 약 0.1 (설비 수집을 켜면 약 0.4~0.7 더, decisions-for-pm.md 28절) |
| **합계** | **약 47** |

## 3. 순서 (2026-12-20에 한 그대로)

1. 권한 점검: 사전 시험이 되는 것(`run-instances`, `allocate-address`, `associate-address`, `create-tags`, `monitor-instances`)은 `--dry-run`으로, IAM·S3·SNS·예산은 없는 이름으로 불러 "없음"이 오는지(권한이 있으면 없음, 없으면 거부)로 확인했다. 만들어 봐야만 알 수 있는 것(인스턴스 프로필·버킷·주제·경보·예산 만들기)은 요금이 없는 것부터 만들고 서버는 마지막에 만들었다.
2. 키 쌍, 보안 그룹, 서버 역할 + 인스턴스 프로필, 백업 버킷(공개 차단, 암호화, 버전, 30일 수명 주기), 알림 주제 + 메일 구독, 예산.
3. 서버(t3.medium) → 탄력적 IP 연결 → Docker·Compose, AWS CLI, CloudWatch 에이전트 설치.
4. 구성 파일만 올린다: `docker-compose.prod.yml`, `deploy/prod/`(Caddyfile, backup.sh), `deploy/onetouch/prod.env.example`, `scripts/restore_db.sh`. 이미지는 `docker save | ssh … docker load`로 옮겼다.
5. 서버에서 `prod.env`를 만든다(권한 600). DB 비밀번호는 서버에서 만들었고 어디에도 옮기지 않았다.
6. 기동: `docker compose -f docker-compose.prod.yml --env-file deploy/onetouch/prod.env up -d`.
7. 가상 자료: `simulator.eto`, `simulator.orders seed-master`, `simulator.site_flow`, `simulator.estimate_history`(뒤 둘은 https 주소로 부른다: `FLOW_BASE_URL=https://<주소>/api`, 점검용 계정 `e2e_admin`을 잠깐 켜서).
8. 백업을 S3로: 서버의 `/etc/cron.d/`에 하루 한 번 `aws s3 sync /var/backups/mes s3://<버킷>/db/`(지우지 않음).
9. 점검(4절) → 점검용 계정을 끈다.

## 4. 점검 결과 (2026-12-20)

| 확인 | 결과 |
|---|---|
| 기동 로그 | 운영 설정 검사 통과 → 표식 사전 검사(새 DB) → migration 0001~0044 → 표식 생성(onetouch / synthetic) |
| `/`, `/login`, `/api/health` | 200 |
| `/api/docs`, `/api/openapi.json` | 404 |
| http 접속 | 308로 https로 넘어간다 |
| 보안 헤더 | Content-Security-Policy, Strict-Transport-Security, X-Frame-Options: DENY, X-Content-Type-Options: nosniff, Referrer-Policy |
| 회사·데이터 종류 | 이 회사 / 가상(synthetic) |
| DB(5432)·backend(8000) 포트 | 밖에서 닫혀 있다 |
| 공개 주소로 읽기 전용 화면 점검(e2e-readonly) | **45개 모두 통과** |
| 백업 | `backup once` → S3에 올림 → 크기가 원본과 같고 서버 쪽 암호화(AES256), 받은 파일의 표 83개 |
| 계정 | 사람이 쓸 계정은 만들지 않았다. 점검용 `e2e_admin`은 점검 뒤 껐다(로그인 401 확인) |

하다가 만난 것: 첫 인증서 발급이 Let's Encrypt 쪽 응답("No such authorization", 404)으로 실패했고 프록시를 한 번 다시 띄우자 받았다.

## 5. 서버 역할의 S3 권한 — 지금은 넓게, 실제 자료 전에 좁힌다

- 처음에는 서버 역할에 **이 회사 백업 버킷 하나만** 읽고 쓰는 인라인 정책을 붙이려 했다. 작업용 계정에 `iam:PutRolePolicy`가 없어 거부됐다.
- **사용자 결정(2026-12-20)**: 관리형 정책 `AmazonS3FullAccess`를 붙인다. 이유: 지금 이 서버와 다른 회사의 시연 서버 모두 **가상 자료만** 있어서, 서버가 다른 버킷(다른 회사 서버의 백업 포함)에 접근할 수 있어도 실제 자료가 새어 나갈 일이 없다.
- **실제 자료를 서버에 올리기 전에 반드시** 이 서버와 다른 회사 서버의 역할을 **각자 자기 버킷만** 읽고 쓰도록 좁힌다. 필요한 것: 실제 자료를 올리기 전에 PM에게 **회사별 저장소 전용 정책**(이 회사 저장소만, 다른 회사 저장소만)을 하나씩 만들어 작업용 계정의 지금 정책 **승인 목록**에 넣어 달라고 부탁한다. 정책 내용(버킷 하나만 읽고 쓰는 문서)은 그때 우리가 준비한다. 좁히는 순서: 이 회사 전용 정책을 서버 역할에 붙인다 → `AmazonS3FullAccess`를 뗀다 → 서버에서 `aws s3 sync`가 되는지, 다른 버킷이 거부되는지 확인한다.
- `iam:PutRolePolicy`를 달라고 하지 않는 이유: PutRolePolicy는 역할에 어떤 권한이든 써 넣을 수 있어, 승인 목록 방식보다 범위가 넓다.
- 결정 기록: [decisions-for-pm.md](decisions-for-pm.md) 21절.

## 6. 아직 안 한 것

- 사람이 쓸 관리자·PM·역할 계정(사용자가 만든다: 관리자는 서버 명령 `python -m app.cli create-admin`, 넘겨줄 계정은 `--must-change-password`, 역할 계정은 사용자 관리 화면).
- 경보 메일 구독 확인(받은 메일의 링크를 눌러야 알림이 간다).
- S3 권한 좁히기(5절), 도메인, 디스크 스냅샷 일정, Session Manager 접속 시험, 서버 로그 모으기, 무중단 배포.
- 설비 상태 연동: 설비 상태 전용 DB와 수집기 서비스가 배포 구성에 있다(2026-12-24). 수집기는 꺼져 있고 실제 서버에는 접속하지 않았다. 켜는 순서와 서버에서 돌리는 명령은 [mes-integration-design.md](mes-integration-design.md) 11-4·11-6. 전용 DB(`app_onetouch_status_real`)도 매일 백업에 들어간다. 복원은 같은 `scripts/restore_db.sh`로 새 이름에 하고, 그 이름을 `EXT_STATUS_DB_NAME`으로 준다.
