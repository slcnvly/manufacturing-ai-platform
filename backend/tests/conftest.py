"""pytest 공통 설정.

실행 순서(중요):
  1) pytest_configure: 테스트 DB 안전장치 검사 → DATABASE_URL을 TEST_DATABASE_URL로 덮어쓰기
     (테스트 모듈 수집과 app/alembic 모듈 import보다 먼저 실행된다)
  2) 세션 fixture: Alembic Python API로 테스트 DB를 head까지 migration
  3) 각 테스트: 업무 테이블 비우기(TRUNCATE) → dependency override로 테스트 DB 엔진 주입
"""

import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url

# 주의: app, alembic 모듈은 여기서 import하지 않는다.
# pytest_configure에서 DATABASE_URL을 덮어쓴 뒤 fixture 안에서 import한다.
from tests import network_guard
from tests.safety import UnsafeTestDatabaseError, validate_test_database_url

if TYPE_CHECKING:
    from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parents[1]

# 자동 테스트 전용 회사(tests/company_fixtures/ 아래)를 회사 폴더 목록에 붙인다.
# - testco: 기본 회사. 표준 공정이 없다(양식 공정코드 그대로).
# - testplant: 공정·검사·가상 생산 시나리오가 있다(추적 메뉴의 공통 테스트가 쓴다).
# 테스트 모듈이 import되기 전에 해야 한다(설정 객체가 COMPANY 값을 설치된 회사와 견준다).
TEST_COMPANY = "testco"


def _install_test_company() -> None:
    import app.companies

    fixtures = str(Path(__file__).resolve().parent / "company_fixtures")
    if fixtures not in app.companies.__path__:
        app.companies.__path__.append(fixtures)


_install_test_company()

_validated_test_database_url: str | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _validated_test_database_url
    try:
        url = validate_test_database_url(
            os.environ.get("TEST_DATABASE_URL"), os.environ.get("DATABASE_URL")
        )
    except UnsafeTestDatabaseError as exc:
        pytest.exit(f"테스트 DB 안전장치: {exc}", returncode=4)
    # 어떤 경로로 DATABASE_URL이 쓰이더라도 테스트 DB만 대상이 되도록 덮어쓴다.
    # 설정 객체(get_settings)는 lru_cache로 처음 호출될 때 만들어지므로, 이 시점 이후에 생성된다.
    os.environ["DATABASE_URL"] = url
    _validated_test_database_url = url

    # AGT-01: backend 컨테이너에는 compose가 실제 OpenAI 키를 넘긴다. 테스트가 실제 키를 읽지 않도록
    # 설정 객체가 만들어지기 전에 OpenAI 관련 환경변수를 지운다(SDK도 환경변수를 읽지 못하게).
    for name in [n for n in os.environ if n.startswith("OPENAI_")]:
        del os.environ[name]
    os.environ["AGENT_ENABLED"] = "false"
    # REQ-IOT: 바깥 상태 서버의 주소·계정·비밀번호도 테스트가 읽지 않게 지운다(코드 기본값).
    for name in [n for n in os.environ if n.startswith("EXT_STATUS_")]:
        del os.environ[name]
    # 테스트는 항상 가상 데이터 환경으로 실행한다(개발 스택이 실제 데이터 환경이어도 같게, KD-1).
    # 기본 회사는 테스트 전용 회사다(공통 코드 테스트가 실제 회사 프로필 값에 기대지 않게).
    # 회사별 동작은 override_settings(company=...)로 따로 테스트한다(test_company_separation.py).
    os.environ["COMPANY"] = TEST_COMPANY
    os.environ["DATA_KIND"] = "synthetic"
    os.environ.pop("COMPANY_PROCESS_MAP", None)
    # 외부 네트워크 차단(소켓 수준). 테스트 DB 호스트 이름 조회만 허용한다.
    network_guard.install([make_url(url).host or ""])


@pytest.fixture(scope="session")
def test_database_url() -> str:
    assert _validated_test_database_url is not None
    return _validated_test_database_url


@pytest.fixture(scope="session")
def alembic_config(test_database_url: str) -> "Config":
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = test_database_url
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session", autouse=True)
def migrated_test_database(alembic_config: "Config") -> None:
    from alembic import command

    command.upgrade(alembic_config, "head")


@pytest.fixture(scope="session")
def test_engine(test_database_url: str, migrated_test_database: None) -> Iterator[Engine]:
    from app.db import create_db_engine

    engine = create_db_engine(test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def company_apis_attached() -> None:
    """설치된 회사 폴더의 전용 API(회사 프로필의 api_modules)를 테스트 앱에 붙인다.

    실제 앱은 설정된 회사의 것만 붙인다(app/main.py). 테스트 앱은 테스트 전용 회사로 만들어지므로
    회사 폴더의 테스트가 그 주소를 부를 수 있게 여기서 붙인다. 붙어 있어도 회사 프로필에 그 모듈이
    없으면 404다(app.company_api.require_company_api).
    """
    from app.company import installed_companies, load_profile
    from app.company_api import company_routers
    from app.main import app

    own = set(load_profile(TEST_COMPANY).api_modules)
    for code in installed_companies():
        modules = tuple(m for m in load_profile(code).api_modules if m not in own)
        for router in company_routers(modules):
            app.include_router(router)
        own.update(modules)


@pytest.fixture(autouse=True)
def import_forms_open() -> Iterator[None]:
    """양식 가져오기(HUB-01) 엔진 테스트는 회사 조건을 열어 두고 돈다.

    기본 테스트 회사의 프로필에는 회사 전용 양식이 없다(없으면 API가 404). 양식 엔진의 동작은 회사와
    무관하게 시험하고, 회사 조건 자체는 test_company_import_forms.py가 실제 검사 함수로 확인한다
    (그 테스트는 real_import_form_guard로 이 열어 둠을 걷어 낸다).
    """
    from app.main import app

    for guard in _company_guards():
        app.dependency_overrides[guard] = lambda: None
    yield
    for guard in _company_guards():
        app.dependency_overrides.pop(guard, None)


def _company_guards() -> list[Callable[..., None]]:
    """회사 조건 검사 함수 모두: 양식(import_forms)과 회사 전용 API(api_modules)."""
    from app.company_api import COMPANY_API_GUARDS
    from app.hub_baseline import IMPORT_FORM_GUARDS

    return [*IMPORT_FORM_GUARDS.values(), *COMPANY_API_GUARDS.values()]


@pytest.fixture
def real_import_form_guard(import_forms_open: None) -> None:
    """회사 조건 검사를 실제 그대로 쓴다(열어 둠을 걷어 낸다)."""
    from app.main import app

    for guard in _company_guards():
        app.dependency_overrides.pop(guard, None)


# 한 회사의 도면 정의·가상 도면(tests/companies/<회사>/company_generators.py)으로 도는 테스트 모듈.
# 모두 그 회사의 테스트 폴더에 있다. 이 모듈의 테스트는 fixture company_drawing을 자동으로 쓴다.
# 나머지 테스트는 테스트 전용 회사의 도면 정의(tests/company_fixtures/testco/drawing.py)로 돈다.
COMPANY_DRAWING_MODULES = frozenset(
    {
        "test_agent_eval_trace",
        "test_agent_tools_trace",
        "test_cad_table",
        "test_cad_vision",
        "test_adm_system_quote",
        "test_hub_training_data",
        "test_process_mapping",
        "test_qte_bom",
        "test_qte_cad",
        "test_qte_cost_structure",
        "test_qte_history",
        "test_qte_ml",
        "test_qte_options",
        "test_qte_quote_doc",
        "test_qte_work",
        "test_quote_flow",
    }
)


@contextmanager
def company_drawing_attached() -> Iterator[None]:
    """한 회사의 도면 정의(항목·규칙·Vision 지시문)를 테스트 전용 회사 프로필에 붙였다가 뗀다.

    그 회사의 도면 규칙과 가상 도면에 대한 테스트가 쓴다(그 회사 테스트 폴더의 drawing_helpers.py).
    공정·검사·양식 같은 나머지 값은 테스트 전용 회사 그대로다.
    """
    import dataclasses
    import importlib

    from app.company import installed_companies, load_profile

    # 도면 도우미는 그 회사의 테스트 폴더(tests/companies/<회사>/drawing_helpers.py)에 있다
    helpers: Any = None
    for code in installed_companies():
        try:
            helpers = importlib.import_module(f"tests.companies.{code}.drawing_helpers")
        except ModuleNotFoundError:
            continue
        break
    assert helpers is not None, "도면 도우미가 있는 회사 테스트 폴더가 없습니다."
    company_drawing_spec, drawing_company = helpers.company_drawing_spec, helpers.drawing_company

    module: Any = importlib.import_module(f"app.companies.{TEST_COMPANY}.profile")
    original = module.PROFILE
    # 그 회사의 양식 목록도 함께 붙인다(그 회사 양식으로만 받는 학습 데이터 종류가 있다, HUB-05)
    # 견적 구조 원가의 줄 계산과 그 회사 전용 API도 그 회사 것을 쓴다(QTE-03)
    company = load_profile(drawing_company())
    module.PROFILE = dataclasses.replace(
        original,
        drawing=company_drawing_spec(),
        import_forms=company.import_forms,
        cost_structure_module=company.cost_structure_module,
        api_modules=company.api_modules,
    )
    try:
        yield
    finally:
        module.PROFILE = original


@pytest.fixture(autouse=True)
def company_drawing(request: pytest.FixtureRequest) -> Iterator[None]:
    """COMPANY_DRAWING_MODULES의 테스트에서만 회사 도면 정의를 붙인다(company_drawing_attached)."""
    if request.module.__name__.rsplit(".", 1)[-1] not in COMPANY_DRAWING_MODULES:
        yield
        return
    with company_drawing_attached():
        yield


@pytest.fixture(autouse=True)
def clean_tables(test_engine: Engine) -> None:
    """각 테스트 전에 이번 작업의 테이블을 비운다(테스트 DB에서만 실행된다)."""
    truncate_all(test_engine)


def truncate_all(test_engine: Engine) -> None:
    from sqlalchemy import text

    with test_engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE inspection_files, inspection_requirements, measurements, "
                "field_job_materials, field_work_segments, field_job_checks, field_jobs, "
                "order_drawings, "
                "estimate_value_edits, estimate_values, estimates, "
                "shipment_lines, work_order_lines, work_order_revisions, "
                "site_quote_lines, site_quotes, member_list_lines, member_lists, "
                "grade_rates, customer_price_terms, thickness_rules, transport_rates, "
                "unit_prices, weight_rates, spec_mappings, member_specs, "
                "site_drawings, sites, "
                "kpi_targets, quality_standards, work_standards, system_settings, "
                "work_conditions, notification_reads, notifications, notification_rules, "
                "training_exports, rag_embedding_requests, rag_chunks, rag_documents, "
                "claims, shipments, inspections, process_results, material_usages, "
                "material_lots, production_orders, "
                "equipment_telemetry, iot_rejected_messages, "
                "ext_status_alarm_events, ext_status_cursors, ext_status_snapshots, "
                "ext_status_minutes, equipment_status_bits, "
                "agent_tool_calls, agent_model_requests, agent_questions, "
                "quote_work_standards, quote_option_prices, quote_part_prices, "
                "quote_documents, rule_quote_lines, rule_quotes, "
                "generated_bom_lines, generated_boms, "
                "cad_autodesk_runs, cad_vision_runs, cad_drawing_answers, "
                "cad_feature_edits, cad_features, cad_extractions, cad_jobs, cad_file_contents, "
                "cad_files, "
                "quote_history_drawings, "
                "quote_history, drawing_order_links, drawing_revisions, drawings, quote_rates, "
                "bom_template_lines, bom_templates, product_models, processes, locations, "
                "code_values, baseline_import_rows, baseline_import_sheets, "
                "baseline_import_batches, system_environment, "
                "sales_orders, order_import_rows, order_import_files, "
                "order_import_batches, items, customers, audit_logs, login_attempts, "
                "sessions, users "
                "RESTART IDENTITY CASCADE"
            )
        )


# 세션 쿠키의 Secure 속성이 켜져 있어도 쿠키가 전송되도록 https 주소를 쓴다.
TEST_BASE_URL = "https://testserver"


@pytest.fixture
def make_client(test_engine: Engine) -> Iterator[Callable[[], TestClient]]:
    """같은 앱에 붙는 독립된 TestClient(쿠키 저장소가 따로)를 여러 개 만든다."""
    from app.db import get_engine
    from app.main import app

    app.dependency_overrides[get_engine] = lambda: test_engine
    with ExitStack() as stack:

        def factory() -> TestClient:
            return stack.enter_context(TestClient(app, base_url=TEST_BASE_URL))

        yield factory
    app.dependency_overrides.clear()


@pytest.fixture
def client(make_client: Callable[[], TestClient]) -> TestClient:
    return make_client()
