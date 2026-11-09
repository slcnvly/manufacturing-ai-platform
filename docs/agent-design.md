# AI Agent 설계 (OpenAI API) — 초안

PM 지시(2026-11-09): AI Agent는 OpenAI API로 만든다. **이번 작업에서는 실제 API 호출과 Agent 코드 작성을 하지 않는다.**
이 문서는 설계 초안이며 구현은 별도 승인 후에 한다. 관련 요구사항: AGT-01(통합 AI질의), AGT-02(생산/품질 분석),
AGT-05(사용자 질문이력), INB-05(입고 AI Agent), SHP-05(출하 AI Agent).

## 1. OpenAI 공식 문서 확인 결과 (2026-11-09)

문서 주소 `platform.openai.com/docs/...`는 `developers.openai.com/api/docs/...`로 이동(301)된다.

| 항목 | 확인 내용 | 출처 | 확인 수준 |
|---|---|---|---|
| 권장 API | "While Chat Completions remains supported, Responses is recommended for all new projects." → **Responses API** 사용 | guides/migrate-to-responses | 원문 |
| Assistants API | 2026-08-26 종료(sunset)로 안내됨 → 사용하지 않음 | guides/migrate-to-responses | 요약 기반, **원문 재확인 필요** |
| 함수 도구 정의 | `{"type": "function", "name", "description", "parameters"(JSON Schema), "strict"}` | guides/function-calling | 원문 |
| 모델의 도구 호출 | 응답 `output` 배열에 `"type": "function_call"` 항목. `call_id`, `name`, `arguments`(JSON 문자열) | guides/function-calling | 원문 |
| 결과 돌려주기 | 다음 요청 input에 `{"type": "function_call_output", "call_id", "output"}`(문자열, 형식 자유: JSON·오류 코드 등) | guides/function-calling | 원문 |
| 추론 모델 | 도구 호출과 함께 나온 reasoning 항목도 다음 요청에 함께 넘겨야 함 | guides/function-calling | 원문 |
| 병렬 호출 | `parallel_tool_calls: false`면 "exactly zero or one tool is called". 기본값은 문서에서 **확인하지 못함** | guides/function-calling | 원문 / 기본값 미확인 |
| `tool_choice` | `"auto"`(기본), `"required"`, 특정 함수 강제, `"allowed_tools"`, `"none"` | guides/function-calling | 원문 |
| strict 모드 | Structured Outputs 기반. 스키마는 `additionalProperties: false`, 모든 필드 `required`(선택값은 `["string", "null"]`). Responses에서 strict를 생략하면 strict를 시도하고, 불가하면 non-strict로 대체 | guides/structured-outputs, migrate-to-responses | 원문 |
| strict 한계 | 스키마 형식은 지켜도 "Structured Outputs can still contain mistakes" → 값의 업무 검증은 서버가 한다 | guides/structured-outputs | 요약 기반 |
| 반복(loop) | "your application can continue this flow for as many tool calls as the task requires" → 최대 횟수는 앱이 정한다 | guides/function-calling | 원문 |
| 사용량 필드 | `usage`의 정확한 필드명(input/output 토큰 등)은 API reference를 읽지 못해 **확인하지 못함** | api/reference (403·일부만 읽힘) | **미확인** |

## 2. 대상 업무와 조회 가능 데이터 범위

| 단계 | 대상 업무 | 조회 가능 데이터 |
|---|---|---|
| 1차(V0.5 이후 첫 도구) | "이번 달 0071 거래처 수주 합계는?", "어제 올린 수주 파일에 오류가 몇 건이었나?" 같은 조회·요약 질문(AGT-01) | 확정 수주(HUB-02), 업로드 이력·검증 결과 요약(HUB-01), 품목·거래처(MST-03) |
| 2차(V1) | 입고·출하·LOT·검사 조회(INB-05, SHP-05), 생산/품질 집계(AGT-02) | T3 이후 재고 원장·LOT·검사 데이터 |
| 이후 | 의사결정 지원·추천(AGT-03·04, 범위 미정) | PM 확인 후 |

- Agent는 **질문한 사용자의 권한 안에서만** 조회한다. 도구마다 `app/permissions.py`의 메뉴 읽기 권한을 검사한다(예: 수주 도구는 HUB 읽기).
- 업로드 원본 파일(`order_import_files`), 감사 로그, 사용자·비밀번호 정보는 도구로 열지 않는다.

### 첫 읽기 전용 도구 후보

| 도구 이름 [가정] | 대응 API | 인자(strict 스키마) | 반환 |
|---|---|---|---|
| `search_sales_orders` | GET /hub/sales-orders | order_date_from, order_date_to(YYYY-MM-DD 또는 null), customer_code, item_code(문자열 또는 null), limit(1~50) | 수주 목록 요약 + 전체 건수 |
| `summarize_sales_orders` | (신규 집계 함수 필요) | 기간, 묶음 기준(거래처/품목/월) | 수량 합계(Decimal 문자열), 건수 |
| `list_order_imports` | GET /hub/order-imports | status(또는 null), limit | 배치 번호·파일명·상태·행 수 |
| `get_order_import_errors` | GET /hub/order-imports/{id}/rows?errors_only=true | batch_id, limit | 오류 행 번호·필드·문구 |
| `lookup_item` / `lookup_customer` | GET /mst/items, /mst/customers | code | 이름·기본 단위·사용 여부 |

도구는 HTTP를 다시 호출하지 않고, 백엔드의 같은 조회 함수를 직접 호출하는 방식을 권한다(권한·검증 로직 재사용).

## 3. 쓰기 작업 금지와 향후 승인 정책

- **V1까지 Agent의 도구는 모두 읽기 전용이다.** 등록·확정·취소·사용 중지 같은 쓰기 도구는 만들지 않는다.
- 쓰기가 필요해지면 "초안 → 사람 확인" 방식으로만 한다.
  1. Agent는 변경 **초안**(예: "배치 #12 확정")만 만든다. DB는 바뀌지 않는다.
  2. 화면에 초안과 영향(저장될 행 수 등)을 보여주고, 권한이 있는 사용자가 직접 확인 버튼을 누른다.
  3. 실제 변경은 기존 API(권한 검사·감사 로그 포함)가 처리한다. 감사 로그에 "Agent 초안 기반"을 함께 기록한다.
- 쓰기 도구 도입은 PM 승인 사항이다.

## 4. 도구 호출 처리와 검증

| 단계 | 처리 |
|---|---|
| 인자 검증 | strict 스키마를 쓰더라도 서버에서 pydantic으로 다시 검증한다(날짜 형식, limit 범위, 코드 길이). 실패하면 실행하지 않고 `function_call_output`에 오류 문자열(예: `{"error": "invalid_argument", "field": "order_date_from"}`)을 돌려준다 |
| 권한 | 도구 실행 직전에 질문한 사용자의 권한을 다시 검사한다. 없으면 `{"error": "forbidden"}` |
| 결과 크기 | 행 수 상한(예: 50행 [가정])과 문자 수 상한. 넘으면 건수와 일부만 주고 "화면에서 확인" 안내 |
| 숫자 | 수량·금액은 Decimal 문자열 그대로 전달하고, 답변 속 숫자는 도구 결과와 대조할 수 있게 출처(도구 이름·조건)를 함께 저장한다 |
| 반복 상한 | 질문 하나당 도구 호출 최대 5회 [가정], 전체 시간 제한 [가정 30초]. 넘으면 중단하고 "답변을 완성하지 못했습니다"와 지금까지 조회한 결과만 보여준다 |
| 잘못된 응답 | 알 수 없는 도구 이름, JSON이 아닌 arguments, 거절(refusal), 길이 초과로 불완전한 응답 → 사용자에게 고정 문구로 실패를 알리고 원문은 기본 로그에 남기지 않는다(CLAUDE.md: 예외 클래스 이름 + 고정 문구) |
| 근거 없는 답 | 도구 결과가 비어 있으면 "조회 결과 없음"으로 답하게 지시한다. 가상 데이터 기반 답변에는 "가상 데이터" 표시를 붙인다 |

## 5. 호출 로그와 토큰 비용 (AGT-05와 연결)

- 질문 하나마다 기록 [가정, 테이블은 구현 승인 시 설계]: 사용자, 질문, 사용한 도구와 인자, 도구 결과 요약(건수), 최종 답변, 모델 이름, 토큰 사용량, 소요 시간, 성공/실패, 데이터 출처 등급.
- 토큰 사용량 필드명은 API reference에서 확인한 뒤 정한다(1장 "미확인"). 비용은 모델별 단가 × 토큰으로 계산하고, 단가는 하드코딩하지 않고 설정값으로 둔다.
- 월 사용량 상한(설정값)을 넘으면 호출을 막는다 [가정].
- 이전 응답을 이어 붙이면 이전 입력 토큰도 다시 과금된다는 안내가 있다(migrate-to-responses: "all previous input tokens for responses in the chain are billed as input tokens"). 대화 길이 상한을 둔다.

## 6. 데이터 보안

- **API 키**
  - 메일·대화에 나온 키는 **노출된 키로 보고 폐기(revoke)하고 재발급**한다. 노출된 키는 어떤 용도로도 쓰지 않는다.
  - 새 키는 **사용자가 `.env`의 `OPENAI_API_KEY`에 직접 입력**한다. Claude Code나 다른 사람에게 키를 붙여 넣어 전달하지 않는다.
  - 키를 **코드·커밋·로그·화면·문서·대화·API 응답에 남기지 않는다.** `.env` 내용을 출력하지 않는다. 앱은 설정에서 `SecretStr`로 읽는다.
  - 키가 다시 노출되면 즉시 폐기·재발급하고 OpenAI 사용량 대시보드에서 노출 기간의 사용 내역을 확인한다.
- **동의 전에는 synthetic 데이터만 전송**: Agent 기능은 `DATA_ENVIRONMENT=synthetic`일 때만 켜지게 하고, onetouch 환경에서는 PM·원터치의 AI 처리 동의가 기록된 설정값이 있을 때만 켠다 [가정].
- 원터치 실데이터(`~/onetouch-data/`)와 reference 자료는 동의 확인 전에는 Claude Code가 읽지 않고 OpenAI API에도 보내지 않는다.
- 도구 결과에서 필요 없는 필드(원본 파일, 사용자 정보)는 빼고 보낸다.

### OpenAI 데이터 보관 정책 확인 항목

| 항목 | 공식 문서 내용(guides/your-data, migrate-to-responses) | 우리 설계 |
|---|---|---|
| 학습 사용 | "data sent to the OpenAI API is not used to train or improve OpenAI models (unless you explicitly opt in…)" | 조직 설정에서 opt-in 하지 않았는지 확인 |
| 남용 모니터링 로그 | 기본 최대 30일 보관 | PM·원터치 동의서에 명시 |
| 응답 저장(`store`) | "Responses are stored by default", 저장 시 최소 30일 Application State 보관. `store: false`로 끔 | **`store: false` 사용 권고** [가정]. 대화 상태는 우리 DB에 저장 |
| Zero Data Retention | OpenAI 사전 승인 필요. 적용 시 store는 항상 false. 일부 엔드포인트는 대상 아님 | 실데이터 사용 전 신청 여부 PM 결정 |
| 데이터 처리 지역 | 프로젝트별 지역 또는 `us.api.openai.com`·`eu.api.openai.com` 등. 비미국 지역은 승인 필요 | 국내 처리 요구가 있는지 원터치 확인 |

위 정책은 바뀔 수 있으므로 **실데이터 전송 전에 다시 확인**하고 확인일을 이 문서에 적는다.

## 7. 구현 전 결정·승인 필요 항목

- OpenAI 공식 Python SDK 의존성 추가(버전은 구현 시점 확인)
- 모델 선택(비용·품질 비교, PM 결정)과 월 비용 상한
- 질문이력 테이블 설계(AGT-05), 보관 기간
- 사용량 필드명, `parallel_tool_calls` 기본값, Assistants 종료 문구 원문 재확인
- 원터치 실데이터의 AI 처리 동의 범위(requirements.md 확인 필요 목록)
- 테스트 방식: 실제 API 대신 가짜 클라이언트로 도구 호출 흐름(정상·잘못된 인자·권한 없음·반복 상한)을 테스트. 실제 API 호출 테스트는 비용 승인 후 수동으로만
