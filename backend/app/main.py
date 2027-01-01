"""FastAPI 애플리케이션 진입점."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.adm_system import router as adm_system_router
from app.admin_audit import router as admin_audit_router
from app.admin_users import router as admin_users_router
from app.agt_agent import router as agt_agent_router
from app.already import AlreadyExists, already_exists_response
from app.auth import router as auth_router
from app.auth_deps import (
    PASSWORD_CHANGE_REQUIRED_CODE,
    PASSWORD_CHANGE_REQUIRED_DETAIL,
    PasswordChangeRequiredError,
)
from app.company import profile_for
from app.company_api import company_routers
from app.config import Settings, get_settings
from app.dsh_charts import router as dsh_charts_router
from app.dsh_equipment import router as dsh_equipment_router
from app.dsh_ext_status import router as dsh_ext_status_router
from app.dsh_production import router as dsh_production_router
from app.dsh_quality import router as dsh_quality_router
from app.dsh_shipping import router as dsh_shipping_router
from app.dsh_timeline import router as dsh_timeline_router
from app.estimate_api import router as estimate_router
from app.field_api import router as field_router
from app.flow_api import router as flow_router
from app.flow_case import router as flow_case_router
from app.flow_home import router as flow_home_router
from app.health import router as health_router
from app.hub_baseline import router as hub_baseline_router
from app.hub_dashboard import router as hub_dashboard_router
from app.hub_documents import router as hub_documents_router
from app.hub_exports import router as hub_exports_router
from app.hub_orders import router as hub_orders_router
from app.hub_training_data import router as hub_training_data_router
from app.inb_data_quality import router as inb_data_quality_router
from app.inb_lot_history import router as inb_lot_history_router
from app.inb_receipts import router as inb_receipts_router
from app.inb_supplier_quality import router as inb_supplier_quality_router
from app.kpi_productivity import router as kpi_productivity_router
from app.kpi_quality import router as kpi_quality_router
from app.list_summary import router as list_summary_router
from app.middleware import install_error_handlers, install_middlewares
from app.mst_codes import router as mst_codes_router
from app.mst_quality_standards import router as mst_quality_standards_router
from app.mst_work_standards import router as mst_work_standards_router
from app.notifications import router as notifications_router
from app.prc_analysis import router as prc_analysis_router
from app.prc_history import router as prc_history_router
from app.prc_orders import router as prc_orders_router
from app.prc_process_data import router as prc_process_data_router
from app.prc_results import router as prc_results_router
from app.prc_work_conditions import router as prc_work_conditions_router
from app.qte_autodesk_api import router as qte_autodesk_router
from app.qte_bom_api import router as qte_bom_router
from app.qte_cad import router as qte_cad_router
from app.qte_history_api import router as qte_history_router
from app.qte_ml import router as qte_ml_router
from app.qte_quote_doc_api import router as qte_quote_doc_router
from app.qte_rate_import_api import router as qte_rate_import_router
from app.qte_site_api import router as qte_site_router
from app.qte_site_autodesk_api import router as qte_site_autodesk_router
from app.qte_site_drawing_api import router as qte_site_drawing_router
from app.qte_site_quote_api import router as qte_site_quote_router
from app.qte_terms_api import router as qte_terms_router
from app.qte_weight_api import router as qte_weight_router
from app.shp_claims import router as shp_claims_router
from app.shp_inspections import router as shp_inspections_router
from app.shp_lot_trace import router as shp_lot_trace_router
from app.shp_shipments import router as shp_shipments_router
from app.site_order_api import router as site_order_router
from app.work_order_revision_api import router as work_order_revision_router

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

# 로그인 없이 호출할 수 있는 경로. API 문서 경로는 api_docs_enabled일 때만 추가된다.
# /auth/environment: 로그인 화면이 회사·데이터 종류를 보여 주려고 부른다(그 두 값만 돌려준다).
PUBLIC_PATHS = frozenset({"/health", "/auth/login", "/auth/environment"})
API_DOCS_PATHS = frozenset({"/docs", "/redoc", "/openapi.json"})


def public_paths(settings: Settings) -> frozenset[str]:
    return PUBLIC_PATHS | API_DOCS_PATHS if settings.api_docs_enabled else PUBLIC_PATHS


async def _password_change_required(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=403,
        content={"detail": PASSWORD_CHANGE_REQUIRED_DETAIL, "code": PASSWORD_CHANGE_REQUIRED_CODE},
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    # 기본 422 응답은 입력값(input)을 그대로 돌려준다. 비밀번호가 응답에 실리지 않도록
    # 위치·메시지·종류만 남긴다.
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in errors
            ]
        },
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    docs = settings.api_docs_enabled
    application = FastAPI(
        title="Manufacturing Internal System API",
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        swagger_ui_oauth2_redirect_url=None,
    )
    application.add_exception_handler(PasswordChangeRequiredError, _password_change_required)
    application.add_exception_handler(RequestValidationError, _validation_error)
    application.add_exception_handler(AlreadyExists, already_exists_response)
    # 접속 주소 판단에 쓰는 앞단 프록시 수(감사 로그·로그인 시도 제한, app/login_guard.py)
    application.state.trusted_proxy_hops = settings.trusted_proxy_hops
    install_middlewares(application, settings)
    install_error_handlers(application)
    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(admin_users_router)
    application.include_router(admin_audit_router)
    application.include_router(adm_system_router)
    application.include_router(notifications_router)
    application.include_router(mst_codes_router)
    application.include_router(hub_orders_router)
    application.include_router(hub_exports_router)
    application.include_router(hub_training_data_router)
    application.include_router(hub_documents_router)
    application.include_router(qte_ml_router)
    application.include_router(hub_baseline_router)
    application.include_router(hub_dashboard_router)
    application.include_router(qte_cad_router)
    application.include_router(qte_autodesk_router)
    application.include_router(qte_site_autodesk_router)
    application.include_router(qte_bom_router)
    application.include_router(qte_quote_doc_router)
    application.include_router(qte_weight_router)
    application.include_router(qte_site_router)
    application.include_router(qte_terms_router)
    application.include_router(work_order_revision_router)
    application.include_router(qte_site_quote_router)
    application.include_router(estimate_router)
    application.include_router(qte_site_drawing_router)
    application.include_router(qte_rate_import_router)
    application.include_router(site_order_router)
    application.include_router(qte_history_router)
    application.include_router(agt_agent_router)
    application.include_router(dsh_equipment_router)
    application.include_router(dsh_ext_status_router)
    application.include_router(inb_receipts_router)
    application.include_router(inb_lot_history_router)
    application.include_router(inb_supplier_quality_router)
    application.include_router(inb_data_quality_router)
    application.include_router(mst_quality_standards_router)
    application.include_router(mst_work_standards_router)
    application.include_router(shp_shipments_router)
    application.include_router(shp_lot_trace_router)
    application.include_router(shp_inspections_router)
    application.include_router(shp_claims_router)
    application.include_router(dsh_production_router)
    application.include_router(dsh_quality_router)
    application.include_router(dsh_shipping_router)
    application.include_router(dsh_charts_router)
    application.include_router(dsh_timeline_router)
    # /prc/history·/prc/analysis는 /prc/orders/{id}와 겹치지 않는 고정 경로다
    application.include_router(prc_history_router)
    application.include_router(prc_analysis_router)
    application.include_router(prc_orders_router)
    application.include_router(field_router)
    application.include_router(flow_router)
    application.include_router(flow_case_router)
    application.include_router(flow_home_router)
    application.include_router(list_summary_router)
    application.include_router(prc_results_router)
    application.include_router(prc_work_conditions_router)
    application.include_router(kpi_productivity_router)
    application.include_router(kpi_quality_router)
    application.include_router(prc_process_data_router)
    # 이 회사만 쓰는 기능의 API(회사 폴더). 다른 회사의 실행 환경에는 그 주소가 없다
    for company_router in company_routers(profile_for(settings).api_modules):
        application.include_router(company_router)
    return application


app = create_app()
