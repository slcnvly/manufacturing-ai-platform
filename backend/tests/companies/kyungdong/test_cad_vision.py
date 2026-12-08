"""도면 Vision(규칙 값과 나란히, 도면 종류, 호출 기록)과 PDF 도면 테스트 (QTE-01, QTE-02, HUB-05).

도면은 모두 가상(synthetic)이다. Vision은 가짜 클라이언트만 쓴다(네트워크 호출 없음).
"""

from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine

from app import cad_processing, cad_vision
from app.cad_processing import process_job
from app.cad_vision import Reading, VisionError, VisionResult, VisionUsage, merge
from app.cad_worker import claim_next_job
from app.company import drawing_kind_features
from app.config import Settings, get_settings
from app.models import CadFeature
from tests.companies.kyungdong.company_generators import (
    VesselSpec,
    scanned_pdf_bytes,
    vessel_dxf_bytes,
    vessel_pdf_bytes,
)
from tests.companies.kyungdong.drawing_helpers import company_drawing_spec
from tests.companies.kyungdong.test_qte_cad import detail, features, patch, upload, upload_ok
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings, role_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
FAKE_MODEL = "fake-vision"

# 도면 정의가 있는 회사의 항목·Vision 필드로 시험한다(같은 폴더의 drawing_helpers.py, conftest의
# COMPANY_DRAWING_MODULES)
SPEC = company_drawing_spec()
FEATURES = SPEC.features


def parse_reading(response: dict[str, Any]) -> tuple[str | None, dict[str, Reading]]:
    return cad_vision.parse_reading(response, SPEC)


def item(value: str | None, unit: str | None = None, where: str | None = "설계 데이터 표") -> Any:
    return {"value": value, "unit": unit, "where": where if value is not None else None}


def reading(kind: str = "fabrication", **values: Any) -> dict[str, Any]:
    """가짜 Vision 응답. 주지 않은 항목은 값 없음."""
    names = (
        "drawing_no",
        "material",
        "shell_inner_diameter_mm",
        "shell_height_mm",
        "shell_thickness_mm",
        "capacity",
    )
    return {"drawing_kind": kind, **{n: values.get(n, item(None)) for n in names}}


class FakeVision:
    def __init__(self, result: dict[str, Any] | Exception) -> None:
        self.result = result
        self.calls: list[int] = []

    def read(
        self, model: str, images: Sequence[bytes], *, max_output_tokens: int, timeout: float
    ) -> VisionResult:
        assert model == FAKE_MODEL and all(i.startswith(b"\x89PNG") for i in images)
        self.calls.append(len(images))
        if isinstance(self.result, Exception):
            raise self.result
        return VisionResult(self.result, VisionUsage(1000, 200, 100))


def vision_settings(**changes: Any) -> Settings:
    base: dict[str, Any] = {
        "cad_vision_enabled": True,
        "cad_vision_model": FAKE_MODEL,
        "openai_api_key": SecretStr("sk-test-FAKE-KEY-not-real"),
        "cad_vision_price_input_per_mtok": Decimal("0.10"),
        "cad_vision_price_cached_input_per_mtok": Decimal("0.01"),
        "cad_vision_price_output_per_mtok": Decimal("0.50"),
    }
    return get_settings().model_copy(update=base | changes)


def run_worker(engine: Engine, settings: Settings, client: Any) -> int:
    done = 0
    while (job_id := claim_next_job(engine, "test-worker")) is not None:
        process_job(engine, settings, job_id, vision_client=client)
        done += 1
    return done


def requeue(engine: Engine, file_id: int) -> None:
    """실패한 작업이 다시 시도되는 상황(다시 처리 버튼이 아니다)."""
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE cad_jobs SET status = 'queued' WHERE file_id = %s", (file_id,)
        )


# ---------------------------------------------------------------- 값 맞추기(단위)


def _rule(name: str, text: str | None, number: Decimal | None, confidence: str) -> CadFeature:
    found = text is not None or number is not None
    return CadFeature(
        name=name,
        value_text=text,
        value_number=number,
        rule_value_text=text,
        rule_value_number=number,
        rule_confidence=confidence,
        source="text_rule",
        confidence=confidence,
        evidence=[],
        candidates=[],
        status="suggested" if found else "missing",
    )


def test_qte02_parse_reading_normalizes_units_and_bad_values() -> None:
    """Vision 응답 정리: 용량은 L로, 숫자 항목에 숫자가 없으면 값 없음, 모르는 종류는 버린다.

    요구사항 QTE-02.
    """
    kind, values = parse_reading(
        reading(
            drawing_no=item(" VD-0001 ", where="표제란"),
            material=item("STS 316L"),
            shell_inner_diameter_mm=item("Ø1,100"),
            shell_height_mm=item("약간 김"),
            shell_thickness_mm=item("6", "mm"),
            capacity=item("2", "m3"),
        )
    )
    assert kind == "fabrication"
    assert values["drawing_no"] == Reading("VD-0001", None, "표제란")
    assert values["shell_inner_diameter_mm"].value_number == Decimal(1100)
    assert values["shell_height_mm"] == Reading(None, None, None)  # 숫자를 읽지 못함
    assert values["capacity_l"].value_number == Decimal(2000)
    assert values["capacity_l"].value_text == "2000"
    assert parse_reading({"drawing_kind": "weird"})[0] is None
    assert (
        parse_reading({"drawing_kind": "part", "material": "문자열"})[1]["material"].found is False
    )


def test_qte02_merge_rules_for_agreement_and_confidence() -> None:
    """같으면 신뢰도 올림, 다르면 확인 필요(규칙 값 유지), 한쪽만이면 유지, 높이는 늘 낮음.

    요구사항 QTE-02.
    """
    settings = get_settings()
    rows = {
        "drawing_no": _rule("drawing_no", "VD-0001", None, "low"),
        "material": _rule("material", "SUS316L", None, "medium"),
        "shell_inner_diameter_mm": _rule("shell_inner_diameter_mm", None, Decimal(1100), "high"),
        "shell_height_mm": _rule("shell_height_mm", None, Decimal(1400), "medium"),
        "shell_thickness_mm": _rule("shell_thickness_mm", None, Decimal(6), "medium"),
        "capacity_l": _rule("capacity_l", None, None, "none"),
        "nozzle_count": _rule("nozzle_count", None, Decimal(4), "low"),
    }
    _, values = parse_reading(
        reading(
            drawing_no=item("vd 0001"),  # 표기만 다르다 → 같음
            material=item("STS316L"),  # STS = SUS → 같음
            shell_inner_diameter_mm=item("1200"),  # 다름
            shell_height_mm=item("1400"),  # 같아도 높이는 "낮음"
            capacity=item("1", "kL"),  # Vision만 찾음
        )
    )
    merge(rows, "fabrication", values, settings)
    assert (rows["drawing_no"].agreement, rows["drawing_no"].confidence) == ("agree", "medium")
    assert (rows["material"].agreement, rows["material"].confidence) == ("agree", "high")
    differ = rows["shell_inner_diameter_mm"]
    assert (differ.agreement, differ.value_number, differ.confidence) == (
        "differ",
        Decimal(1100),
        "high",
    )
    assert differ.vision_value_number == Decimal(1200) and differ.source == "text_rule"
    height = rows["shell_height_mm"]
    assert (height.agreement, height.confidence) == ("agree", "low")
    thickness = rows["shell_thickness_mm"]
    assert (thickness.agreement, thickness.confidence) == ("rule_only", "medium")
    capacity = rows["capacity_l"]
    assert (capacity.agreement, capacity.status, capacity.source) == (
        "vision_only",
        "suggested",
        "vision",
    )
    assert (capacity.value_number, capacity.confidence) == (Decimal(1000), "low")
    assert capacity.rule_value_number is None  # 규칙 칸은 비어 있는 그대로다
    # Vision이 읽지 않는 항목은 그대로다
    assert rows["nozzle_count"].agreement is None and rows["nozzle_count"].confidence == "low"


def test_qte02_merge_keeps_human_values_and_marks_not_applicable() -> None:
    """사람이 확정한 값은 그대로, 도면 종류에서 읽지 않는 항목은 "해당 없음" (QTE-02)."""
    settings = get_settings()
    confirmed = _rule("shell_inner_diameter_mm", None, Decimal(1100), "medium")
    confirmed.status, confirmed.value_number, confirmed.source = (
        "confirmed",
        Decimal(1150),
        "manual",
    )
    rows = {
        "drawing_no": _rule("drawing_no", "VD-0001", None, "high"),
        "material": _rule("material", "SUS304", None, "medium"),
        "shell_inner_diameter_mm": confirmed,
        "nozzle_count": _rule("nozzle_count", None, Decimal(4), "low"),
    }
    _, values = parse_reading(
        reading("layout", drawing_no=item("VD-0001"), shell_inner_diameter_mm=item("1200"))
    )
    merge(rows, "layout", values, settings)
    # 배치도·평면도: 도면번호만 읽는다 [가정]. 나머지는 해당 없음(규칙이 읽은 값은 따로 남아 있다)
    assert rows["drawing_no"].status == "suggested" and rows["drawing_no"].agreement == "agree"
    material = rows["material"]
    assert (material.status, material.value_text, material.confidence) == (
        "not_applicable",
        None,
        "none",
    )
    assert material.rule_value_text == "SUS304"
    assert rows["nozzle_count"].status == "not_applicable"
    # 사람이 확정한 값·상태는 종류가 달라도 그대로다. 두 방법의 값과 대조만 기록된다
    assert (confirmed.status, confirmed.value_number, confirmed.source) == (
        "confirmed",
        Decimal(1150),
        "manual",
    )
    assert confirmed.agreement == "differ" and confirmed.vision_value_number == Decimal(1200)
    # 종류를 모르면(Vision 없음) 해당 없음으로 바꾸지 않는다
    fresh = {"material": _rule("material", "SUS304", None, "medium")}
    merge(fresh, None, {}, settings)
    assert fresh["material"].status == "suggested"
    assert set(drawing_kind_features(settings)["fabrication"]) == {f.name for f in FEATURES}


# ---------------------------------------------------------------- 처리 흐름


def test_qte01_vision_values_side_by_side_once_per_drawing(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """규칙 값과 Vision 값을 나란히 저장·표시한다. 도면당 1회, 다시 처리할 때만 다시 부른다.

    요구사항 QTE-01, QTE-02.
    """
    client = admin_client(make_client, test_engine)
    settings = vision_settings()
    fake = FakeVision(
        reading(
            drawing_no=item("VD-0001", where="표제란"),
            material=item("SUS316L"),
            shell_inner_diameter_mm=item("1200"),
            shell_height_mm=item("1400"),
            capacity=item("1000", "L"),
        )
    )
    body = upload_ok(client, vessel_dxf_bytes())
    assert run_worker(test_engine, settings, fake) == 1
    assert fake.calls == [14]  # 전체 1 + 확대 1 + 4×3 조각
    result = detail(client, body["id"])
    assert result["job"]["status"] == "succeeded"
    assert result["extraction"]["drawing_kind"] == "fabrication"
    assert result["extraction"]["drawing_kind_name"] == "제작도"
    by_name = features(result)
    number = by_name["drawing_no"]
    assert (number["rule_value"], number["vision_value"], number["agreement"]) == (
        "VD-0001",
        "VD-0001",
        "agree",
    )
    assert number["vision_where"] == "표제란" and number["needs_review"] is False
    diameter = by_name["shell_inner_diameter_mm"]
    assert (diameter["value"], diameter["rule_value"], diameter["vision_value"]) == (
        "1100",
        "1100",
        "1200",
    )
    assert diameter["agreement"] == "differ" and diameter["needs_review"] is True
    assert by_name["shell_height_mm"]["confidence"] == "low"  # 같아도 높이는 낮음
    assert by_name["shell_thickness_mm"]["agreement"] == "rule_only"
    assert by_name["nozzle_count"]["agreement"] is None  # Vision이 읽지 않는 항목
    vision = result["vision"]
    assert (vision["status"], vision["model"], vision["image_count"]) == ("ok", FAKE_MODEL, 14)
    # 비용 = (새 입력 800 × 0.10 + 캐시 200 × 0.01 + 출력 100 × 0.50) / 100만
    assert Decimal(vision["cost_usd"]) == Decimal("0.000132")
    assert scalar(test_engine, "SELECT vision_requested FROM cad_jobs") is False

    # 실패한 작업이 다시 시도돼도 Vision을 또 부르지 않고, 저장해 둔 값으로 다시 맞춘다
    requeue(test_engine, body["id"])
    assert run_worker(test_engine, settings, fake) == 1 and fake.calls == [14]
    again = features(detail(client, body["id"]))
    assert again["shell_inner_diameter_mm"]["agreement"] == "differ"
    assert again["drawing_no"]["confidence"] == number["confidence"]
    # "다시 처리"를 누르면 다시 부른다
    assert client.post(f"/qte/cad-files/{body['id']}/reprocess", headers=CSRF).status_code == 200
    assert run_worker(test_engine, settings, fake) == 1 and fake.calls == [14, 14]
    assert scalar(test_engine, "SELECT count(*) FROM cad_vision_runs WHERE status = 'ok'") == 2


@pytest.mark.parametrize(
    ("changes", "client_result", "status", "reason", "called"),
    [
        ({}, VisionError("http_503"), "error", "http_503", 1),
        ({}, {"drawing_kind": "weird"}, "error", "bad_kind", 1),
        ({"cad_vision_daily_call_limit": 0}, reading(), "skipped", "daily_limit", 0),
        ({"cad_vision_enabled": False}, reading(), "skipped", "disabled", 0),
        ({"cad_vision_model": ""}, reading(), "skipped", "no_model", 0),
        ({"openai_api_key": SecretStr("")}, reading(), "skipped", "no_key", 0),
        ({"cad_vision_allowed_data_environments": "real"}, reading(), "skipped", "environment", 0),
    ],
)
def test_qte01_rule_result_stands_when_vision_fails_or_is_off(
    make_client: MakeClient,
    test_engine: Engine,
    changes: dict[str, Any],
    client_result: Any,
    status: str,
    reason: str,
    called: int,
) -> None:
    """Vision 호출 실패·한도 초과·꺼짐이면 규칙 결과만으로 정상 처리한다 (QTE-01)."""
    client = admin_client(make_client, test_engine)
    fake = FakeVision(client_result)
    body = upload_ok(client, vessel_dxf_bytes())
    assert run_worker(test_engine, vision_settings(**changes), fake) == 1
    assert len(fake.calls) == called
    result = detail(client, body["id"])
    assert result["job"]["status"] == "succeeded" and result["job"]["error_code"] is None
    assert (result["vision"]["status"], result["vision"]["reason"]) == (status, reason)
    assert result["extraction"]["drawing_kind"] is None
    by_name = features(result)
    assert by_name["shell_inner_diameter_mm"]["value"] == "1100"
    assert by_name["shell_inner_diameter_mm"]["rule_value"] == "1100"
    assert by_name["shell_inner_diameter_mm"]["confidence"] == "medium"
    assert all(f["agreement"] is None and f["vision_value"] is None for f in result["features"])
    assert all(f["status"] in ("suggested", "missing") for f in result["features"])


def test_qte01_vision_skipped_when_images_cannot_be_drawn(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """그림을 그리지 못하면 Vision을 부르지 않고 규칙 결과만 쓴다 (QTE-01)."""
    client = admin_client(make_client, test_engine)
    monkeypatch.setattr(cad_processing, "render_images", lambda *_: [])
    fake = FakeVision(reading())
    body = upload_ok(client, vessel_dxf_bytes())
    assert run_worker(test_engine, vision_settings(), fake) == 1 and fake.calls == []
    result = detail(client, body["id"])
    assert result["job"]["status"] == "succeeded"
    assert (result["vision"]["status"], result["vision"]["reason"]) == ("skipped", "no_images")
    # 기본 설정(꺼짐)에서는 그림도 그리지 않는다
    assert cad_vision.default_client(get_settings()) is None


def test_qte02_confirmed_value_kept_and_method_choice_feeds_training_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """사람이 확정한 값은 다시 처리해도 그대로다. 맞은 방법을 고르면 학습 데이터에 쌓인다.

    요구사항 QTE-02, HUB-05.
    """
    client = admin_client(make_client, test_engine)
    settings = vision_settings()
    fake = FakeVision(reading(shell_inner_diameter_mm=item("1200"), material=item("SUS316L")))
    body = upload_ok(client, vessel_dxf_bytes())
    # Vision 결과가 없는 항목에는 맞은 방법을 고를 수 없다
    run_worker(test_engine, vision_settings(cad_vision_enabled=False), fake)
    file_id = body["id"]
    assert patch(client, file_id, "material", method_choice="rule").status_code == 400
    assert client.post(f"/qte/cad-files/{file_id}/reprocess", headers=CSRF).status_code == 200
    run_worker(test_engine, settings, fake)

    # 검토자가 값을 고쳐 확정하고 "Vision이 맞았다"고 고른다
    response = patch(
        client,
        file_id,
        "shell_inner_diameter_mm",
        value="1200",
        set_value=True,
        confirm=True,
        method_choice="vision",
    )
    assert response.status_code == 200, response.text
    edited = features(response.json())["shell_inner_diameter_mm"]
    assert (edited["value"], edited["status"], edited["method_choice"]) == (
        "1200",
        "confirmed",
        "vision",
    )
    assert edited["needs_review"] is False  # 사람이 봤으므로 확인 필요에서 빠진다
    assert patch(client, file_id, "material", method_choice="both").status_code == 200
    assert patch(client, file_id, "material", method_choice="nope").status_code == 422
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert patch(viewer, file_id, "material", method_choice="rule").status_code == 403
    audit = scalar(
        test_engine,
        "SELECT after::text FROM audit_logs WHERE action = 'cad_feature.updated' "
        "ORDER BY id DESC LIMIT 1",
    )
    assert '"method_choice": "both"' in audit

    # 다시 처리(Vision이 이번에는 다른 값을 낸다): 확정한 값·상태·고른 방법은 그대로다
    other = FakeVision(reading(shell_inner_diameter_mm=item("1300")))
    assert client.post(f"/qte/cad-files/{file_id}/reprocess", headers=CSRF).status_code == 200
    run_worker(test_engine, settings, other)
    kept = features(detail(client, file_id))["shell_inner_diameter_mm"]
    assert (kept["value"], kept["status"], kept["method_choice"]) == ("1200", "confirmed", "vision")
    assert (kept["rule_value"], kept["vision_value"], kept["agreement"]) == (
        "1100",
        "1300",
        "differ",
    )

    # 학습 데이터(HUB-05): 확정한 칸과, 방법만 고른 칸이 함께 나간다
    from io import BytesIO

    from openpyxl import load_workbook

    export = client.get("/hub/training-data/drawing_values/export")
    assert export.status_code == 200
    sheet = load_workbook(BytesIO(export.content)).worksheets[0]
    table = [list(row) for row in sheet.iter_rows(values_only=True)]
    header = table[0]
    by_feature = {
        row[header.index("Feature")]: dict(zip(header, row, strict=True)) for row in table[1:]
    }
    diameter = by_feature["shell_inner_diameter_mm"]
    assert diameter["규칙이 읽은 값"] == "1100" and diameter["Vision이 읽은 값"] == "1300"
    assert (diameter["두 값 대조"], diameter["사람이 고른 맞은 방법"]) == ("다름", "Vision")
    assert by_feature["material"]["사람이 고른 맞은 방법"] == "둘 다 맞음"
    assert by_feature["material"]["상태"] == "제안(방법만 고름)"


def test_qte01_drawing_kind_makes_other_features_not_applicable(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """도면 종류에서 읽지 않는 항목은 "해당 없음"이고 학습 데이터의 칸으로 세지 않는다.

    요구사항 QTE-01, HUB-05.
    """
    client = admin_client(make_client, test_engine)
    fake = FakeVision(reading("nameplate_other", drawing_no=item("VD-0001")))
    body = upload_ok(client, vessel_dxf_bytes())
    run_worker(test_engine, vision_settings(), fake)
    result = detail(client, body["id"])
    assert result["extraction"]["drawing_kind_name"] == "명판·기타"
    by_name = features(result)
    assert by_name["drawing_no"]["status"] == "suggested"
    material = by_name["material"]
    assert (material["status"], material["value"], material["rule_value"]) == (
        "not_applicable",
        None,
        "SUS316L",
    )
    assert material["needs_review"] is False and result["bom_ready"] is False
    kinds = client.get("/hub/training-data").json()["kinds"]
    drawing = next(k for k in kinds if k["key"] == "drawing_values")
    # 도면번호·모델 코드 두 칸만 센다
    assert drawing["ready_count"] + drawing["pending_count"] == 2
    # 사람이 값을 넣으면 해당 없음에서 벗어난다(종류 판단이 틀렸을 때)
    fixed = patch(client, body["id"], "material", value="SUS304", set_value=True)
    assert features(fixed.json())["material"]["status"] == "edited"


# ---------------------------------------------------------------- PDF 도면


def test_qte01_pdf_drawing_text_rules_preview_and_vision(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """벡터 PDF: 글자 층을 규칙에 넣고, 쪽 그림을 Vision에 보낸다. 같은 검토 화면 자료를 쓴다.

    요구사항 QTE-01.
    """
    client = admin_client(make_client, test_engine)
    spec = VesselSpec(inner_diameter_mm=1200, height_mm=1500, capacity_l=1500, drawing_no="VD-0105")
    fake = FakeVision(
        reading(drawing_no=item("VD-0105"), material=item("SUS316L"), capacity=item("1.5", "m3"))
    )
    body = upload_ok(client, vessel_pdf_bytes(spec), "vessel.pdf")
    assert body["file_format"] == "pdf" and body["job_status"] == "queued"
    assert run_worker(test_engine, vision_settings(), fake) == 1 and fake.calls == [14]
    result = detail(client, body["id"])
    assert result["job"]["status"] == "succeeded" and result["job"]["convert_ms"] is None
    by_name = features(result)
    assert by_name["drawing_no"]["value"] == "VD-0105"
    assert by_name["material"]["value"] == "SUS316L"
    assert by_name["shell_inner_diameter_mm"]["value"] == "1200"
    assert by_name["shell_height_mm"]["value"] == "1500"
    assert by_name["shell_thickness_mm"]["value"] == "6"
    assert by_name["capacity_l"]["value"] == "1500"
    assert by_name["capacity_l"]["agreement"] == "agree"  # 1.5 m3 = 1500 L
    assert by_name["material"]["evidence"][0]["text"].startswith("MATERIAL")
    extraction = result["extraction"]
    assert extraction["entity_counts"] == {"PDF_PAGE": 1} and extraction["text_count"] > 5
    assert any("글자만 읽었습니다" in w for w in extraction["warnings"])
    assert extraction["has_preview"] is True
    preview = client.get(f"/qte/cad-files/{body['id']}/preview")
    assert preview.status_code == 200 and preview.headers["content-type"] == "image/png"
    assert preview.content.startswith(b"\x89PNG") and preview.headers["cache-control"] == "no-store"
    # 검토·확정은 DWG·DXF와 같다
    confirmed = patch(client, body["id"], "material", confirm=True)
    assert features(confirmed.json())["material"]["status"] == "confirmed"


def test_qte01_scanned_pdf_has_only_vision_values(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """글자 층이 없는 PDF(스캔본): 규칙은 값을 못 읽고 경고를 남긴다. Vision 값만 제안된다.

    요구사항 QTE-01.
    """
    client = admin_client(make_client, test_engine)
    body = upload_ok(client, scanned_pdf_bytes(), "scan.pdf")
    # Vision이 꺼져 있으면 값이 없다(처리는 성공)
    run_worker(test_engine, get_settings(), None)
    result = detail(client, body["id"])
    assert result["job"]["status"] == "succeeded"
    assert result["extraction"]["text_count"] == 0
    assert any("글자 층이 없는 PDF" in w for w in result["extraction"]["warnings"])
    assert features(result)["material"]["status"] == "missing"
    assert result["vision"]["status"] == "skipped"
    # Vision을 켜고 다시 처리하면 Vision 값이 "낮음"으로 제안된다
    fake = FakeVision(reading(material=item("SUS316L"), shell_inner_diameter_mm=item("1100")))
    assert client.post(f"/qte/cad-files/{body['id']}/reprocess", headers=CSRF).status_code == 200
    run_worker(test_engine, vision_settings(), fake)
    by_name = features(detail(client, body["id"]))
    material = by_name["material"]
    assert (material["value"], material["source"], material["confidence"]) == (
        "SUS316L",
        "vision",
        "low",
    )
    assert (material["rule_value"], material["agreement"]) == (None, "vision_only")
    assert by_name["shell_inner_diameter_mm"]["value"] == "1100"


def test_qte01_pdf_upload_rejections(make_client: MakeClient, test_engine: Engine) -> None:
    """PDF 업로드 거부: 내용이 PDF가 아님, 열 수 없음, 쪽 수·크기 상한, 권한 (QTE-01)."""
    client = admin_client(make_client, test_engine)
    assert upload(client, vessel_dxf_bytes(), "fake.pdf").status_code == 400  # 매직 바이트
    assert upload(client, vessel_pdf_bytes(), "fake.dxf").status_code == 400
    broken = upload(client, b"%PDF-1.4\nnot really a pdf", "broken.pdf")
    assert broken.status_code == 400 and "열 수 없습니다" in broken.json()["detail"]
    with override_settings(cad_pdf_max_pages=2):
        many = upload(client, vessel_pdf_bytes(pages=3), "many.pdf")
        assert many.status_code == 400 and "쪽 수(3)" in many.json()["detail"]
        assert upload(client, vessel_pdf_bytes(pages=2), "two.pdf").status_code == 201
    with override_settings(cad_upload_max_file_bytes=1000):
        assert upload(client, vessel_pdf_bytes(), "big.pdf").status_code == 413
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert (
        upload(viewer, vessel_pdf_bytes(VesselSpec(drawing_no="VD-9")), "v.pdf").status_code == 403
    )
    assert scalar(test_engine, "SELECT count(*) FROM cad_files") == 1
    # 여러 쪽 PDF: 첫 쪽 14장 + 둘째 쪽 1장
    fake = FakeVision(reading(drawing_no=item("VD-0001")))
    assert run_worker(test_engine, vision_settings(), fake) == 1 and fake.calls == [15]
