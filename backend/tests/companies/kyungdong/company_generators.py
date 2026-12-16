"""도면 정의가 있는 회사의 가상 데이터 생성기(simulator/<회사>/)에서 테스트가 쓰는 이름들.

회사 이름을 테스트에 적지 않으려고 여기서 한 번에 찾아 내보낸다(같은 폴더의 drawing_helpers.py).
값은 모두 가상(synthetic)이다.
"""

from typing import Any

from tests.companies.kyungdong.drawing_helpers import generator

_cad = generator("cad")
VesselSpec: Any = _cad.VesselSpec
vessel_dxf_bytes: Any = _cad.vessel_dxf_bytes
vessel_pdf_bytes: Any = _cad.vessel_pdf_bytes
scanned_pdf_bytes: Any = _cad.scanned_pdf_bytes

_qte = generator("qte")
SYNTHETIC_WORK_STANDARDS: Any = _qte.SYNTHETIC_WORK_STANDARDS
seed_formulas: Any = _qte.seed_formulas

_baseline = generator("baseline")
CODE_LISTS: Any = _baseline.CODE_LISTS
normal_rows: Any = _baseline.normal_rows
rows_with: Any = _baseline.rows_with
workbook_bytes: Any = _baseline.workbook_bytes

_request_table = generator("request_table")
filled_rows: Any = _request_table.filled_rows
filled_workbook: Any = _request_table.filled_workbook
sent_rows: Any = _request_table.sent_rows
sent_workbook: Any = _request_table.sent_workbook
short_filled_rows: Any = _request_table.short_filled_rows
short_filled_workbook: Any = _request_table.short_filled_workbook
short_sent_rows: Any = _request_table.short_sent_rows
short_sent_workbook: Any = _request_table.short_sent_workbook

_quote_flow = generator("quote_flow")
FlowError: Any = _quote_flow.FlowError
run_quote_flow: Any = _quote_flow.run
business_now: Any = _quote_flow.business_now
wait_for_job: Any = _quote_flow.wait_for_job

_qte_ml = generator("qte_ml")
SEED: Any = _qte_ml.SEED
NoBaselineError: Any = _qte_ml.NoBaselineError
rule_cost: Any = _qte_ml.rule_cost
synthetic_rows: Any = _qte_ml.synthetic_rows
train_command: Any = _qte_ml.main
