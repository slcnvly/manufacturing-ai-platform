"""CAD 도면 업로드·처리·Feature 검토 테스트 (QTE-01, QTE-02).

도면은 모두 ezdxf로 만든 가상(synthetic) 압력용기 DXF다(simulator/cad.py).
실제 DWG 변환은 로컬에서만 검증한다(CI에는 dwg2dxf가 없다).
DWG 경로는 가짜 변환기 스크립트로 시험한다.
"""

import io
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text

from app.cad_processing import child_env, process_job
from app.cad_worker import claim_next_job, recover_stale_jobs
from app.config import Settings, get_settings
from tests.baseline_helpers import confirm_all
from tests.baseline_helpers import upload_ok as baseline_upload_ok
from tests.companies.kyungdong.company_generators import (
    VesselSpec,
    vessel_dxf_bytes,
    workbook_bytes,
)
from tests.companies.kyungdong.drawing_helpers import company_drawing_spec, rules
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, override_settings, role_client

MakeClient = Callable[[], TestClient]
DWG_HEADER = b"AC1021" + b"\x00" * 64


def upload(
    client: TestClient, content: bytes, name: str = "vessel.dxf", data_source: str = "synthetic"
) -> Response:
    response: Response = client.post(
        "/qte/cad-files",
        files={"file": (name, content, "application/octet-stream")},
        data={"data_source": data_source},
        headers=CSRF,
    )
    return response


def upload_ok(client: TestClient, content: bytes, name: str = "vessel.dxf") -> dict[str, Any]:
    response = upload(client, content, name)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def run_worker(engine: Engine, settings: Settings | None = None) -> int:
    """대기 작업을 모두 처리한다(worker 한 바퀴씩). 처리한 작업 수."""
    settings = settings or get_settings()
    done = 0
    while (job_id := claim_next_job(engine, "test-worker")) is not None:
        process_job(engine, settings, job_id)
        done += 1
    return done


def features(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["name"]: f for f in body["features"]}


def detail(client: TestClient, file_id: int) -> dict[str, Any]:
    response = client.get(f"/qte/cad-files/{file_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def patch(client: TestClient, file_id: int, name: str, **body: Any) -> Response:
    response: Response = client.patch(
        f"/qte/cad-files/{file_id}/features/{name}", json=body, headers=CSRF
    )
    return response


def fake_converter(tmp_path: Path, name: str, script: str) -> str:
    path = tmp_path / f"fake-dwg2dxf-{name}"
    path.write_text("#!/bin/sh\n" + script)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def test_dxf_upload_process_and_features(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01 정상 경로: DXF 업로드 → 대기 → worker 처리 → 구조 요약·Feature·SVG 미리보기."""
    client = admin_client(make_client, test_engine)
    body = upload_ok(client, vessel_dxf_bytes())
    assert body["job_status"] == "queued"
    assert body["file_format"] == "dxf"
    assert run_worker(test_engine) == 1

    result = detail(client, body["id"])
    assert result["job"]["status"] == "succeeded"
    assert result["job"]["extract_peak_rss_kb"] > 0
    assert result["job"]["convert_ms"] is None  # DXF는 변환하지 않는다
    by_name = features(result)
    assert by_name["drawing_no"]["value"] == "VD-0001"
    assert by_name["drawing_no"]["source"] == "dxf_attrib"
    assert by_name["drawing_no"]["confidence"] == "high"
    assert by_name["material"]["value"] == "SUS316L"
    assert by_name["shell_inner_diameter_mm"]["value"] == "1100"
    assert by_name["shell_height_mm"]["value"] == "1400"
    assert by_name["shell_thickness_mm"]["value"] == "6"
    assert by_name["capacity_l"]["value"] == "1000"
    assert by_name["design_pressure"]["value"] == "3.5 KG/CM2G"
    assert by_name["nozzle_count"]["value"] == "4"
    assert by_name["has_jacket"]["value"] == "Y"
    assert by_name["model_code"]["status"] == "missing"
    assert all(f["status"] in ("suggested", "missing") for f in result["features"])
    assert by_name["material"]["evidence"][0]["text"].startswith("MATERIAL")
    assert result["extraction"]["dimension_count"] == 2
    assert result["extraction"]["has_preview"] is True
    assert result["bom_ready"] is False
    assert "모델 코드" in result["missing_for_bom"]

    preview = client.get(f"/qte/cad-files/{body['id']}/preview")
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in preview.headers["content-security-policy"]
    assert preview.text.lstrip().startswith("<?xml") and "<svg" in preview.text
    listing = client.get("/qte/cad-files").json()
    assert listing["items"][0]["drawing_no"] == "VD-0001"


def test_drawing_dimensions_change_features(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01: 도면 치수가 바뀌면 추출 Feature가 바뀐다. 라벨 옆 도면번호는 낮은 신뢰도."""
    client = admin_client(make_client, test_engine)
    spec = VesselSpec(
        inner_diameter_mm=1600, height_mm=2100, thickness_mm=8, title_attrib=False, jacket=False
    )
    body = upload_ok(client, vessel_dxf_bytes(spec))
    run_worker(test_engine)
    by_name = features(detail(client, body["id"]))
    assert by_name["shell_inner_diameter_mm"]["value"] == "1600"
    assert by_name["shell_height_mm"]["value"] == "2100"
    assert by_name["shell_thickness_mm"]["value"] == "8"
    assert by_name["has_jacket"]["value"] == "N"
    assert by_name["drawing_no"]["value"] == "VD-0001"
    assert by_name["drawing_no"]["confidence"] == "low"


def test_model_code_from_drawing_mapping(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01: 도면번호가 20 도면수주매핑에 있으면 모델 코드를 매핑으로 제안한다."""
    client = admin_client(make_client, test_engine)
    assert confirm_all(client, baseline_upload_ok(client, workbook_bytes())).status_code == 200
    body = upload_ok(client, vessel_dxf_bytes())
    run_worker(test_engine)
    model = features(detail(client, body["id"]))["model_code"]
    assert (model["value"], model["source"], model["status"]) == (
        "VM-R1000",
        "mapping",
        "suggested",
    )


def test_review_edit_confirm_and_history(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-02: 수정은 edited·manual, 확정은 confirmed. 필수 Feature를 모두 확정하면 BOM 준비."""
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, vessel_dxf_bytes())["id"]
    run_worker(test_engine)

    response = patch(client, file_id, "shell_inner_diameter_mm", value="1,150", set_value=True)
    assert response.status_code == 200, response.text
    diameter = features(response.json())["shell_inner_diameter_mm"]
    assert (diameter["value"], diameter["status"], diameter["source"]) == (
        "1150",
        "edited",
        "manual",
    )
    patch(client, file_id, "model_code", value="VM-R1000", set_value=True, confirm=True)
    for name in ("material", "shell_inner_diameter_mm", "shell_height_mm", "shell_thickness_mm"):
        assert patch(client, file_id, name, confirm=True).status_code == 200
    result = detail(client, file_id)
    assert result["bom_ready"] is True
    assert result["missing_for_bom"] == []
    assert result["confirmed_features"] == 5

    edits = client.get(f"/qte/cad-files/{file_id}/features/shell_inner_diameter_mm/edits").json()
    assert [e["after"]["status"] for e in edits] == ["confirmed", "edited"]
    assert edits[1]["before"] == {"value": "1100", "status": "suggested", "source": "text_rule"}
    # 바뀐 것이 없는 요청은 이력을 남기지 않는다
    patch(client, file_id, "material", confirm=True)
    assert len(client.get(f"/qte/cad-files/{file_id}/features/material/edits").json()) == 1
    assert len(audit_rows(test_engine, "cad_feature.updated")) == 6

    # 다시 처리해도 사람이 고친·확정한 값은 그대로
    assert client.post(f"/qte/cad-files/{file_id}/reprocess", headers=CSRF).status_code == 200
    run_worker(test_engine)
    after = features(detail(client, file_id))
    assert after["shell_inner_diameter_mm"]["value"] == "1150"
    assert after["shell_inner_diameter_mm"]["status"] == "confirmed"
    assert after["capacity_l"]["status"] == "suggested"


def test_review_input_errors_and_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-02 실패 경로: 잘못된 값, 값 없는 확정, 처리 전 수정, 권한."""
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, vessel_dxf_bytes())["id"]
    assert patch(client, file_id, "material", confirm=True).status_code == 409  # 처리 전
    run_worker(test_engine)
    bad = patch(client, file_id, "shell_thickness_mm", value="육", set_value=True)
    assert bad.status_code == 400
    assert patch(client, file_id, "has_jacket", value="있음", set_value=True).status_code == 400
    assert patch(client, file_id, "model_code", confirm=True).status_code == 400
    assert patch(client, file_id, "unknown", confirm=True).status_code == 404
    assert (
        patch(client, file_id, "shell_thickness_mm", value="-1", set_value=True).status_code == 400
    )

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get(f"/qte/cad-files/{file_id}").status_code == 200
    assert patch(viewer, file_id, "material", confirm=True).status_code == 403
    assert upload(viewer, vessel_dxf_bytes(VesselSpec(drawing_no="X"))).status_code == 403
    logistics = role_client(make_client, test_engine, "log1", "logistics")
    assert logistics.get("/qte/cad-files").status_code == 403
    estimator = role_client(make_client, test_engine, "est1", "estimator")
    assert patch(estimator, file_id, "material", confirm=True).status_code == 200


def test_upload_rejections(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01 실패 경로: 확장자·매직 바이트·크기·중복·데이터 환경."""
    client = admin_client(make_client, test_engine)
    content = vessel_dxf_bytes()
    assert upload(client, content, "vessel.pdf").status_code == 400
    assert upload(client, content, "vessel.dwg").json()["detail"].startswith("파일 내용이")
    assert upload(client, DWG_HEADER, "vessel.dxf").status_code == 400
    assert upload(client, b"hello", "a.dwg").status_code == 400
    assert upload(client, b"", "a.dxf").status_code == 400
    assert upload(client, content, data_source="real").status_code == 400
    with override_settings(cad_upload_max_file_bytes=len(content) - 1):
        assert upload(client, content).status_code == 413
    assert upload(client, content).status_code == 201
    duplicate = upload(client, content, "copy.dxf")
    assert duplicate.status_code == 409
    assert "도면 #1" in duplicate.json()["detail"]
    assert upload(client, DWG_HEADER, "a.dwg").json()["dwg_version"] == "AC1021"


def test_dwg_conversion_paths(make_client: MakeClient, test_engine: Engine, tmp_path: Path) -> None:
    """QTE-01: DWG 변환(가짜 변환기) 성공·도구 없음·시간 초과·변환 실패를 작업에 기록한다."""
    client = admin_client(make_client, test_engine)
    source = tmp_path / "vessel.dxf"
    source.write_bytes(vessel_dxf_bytes())
    base = get_settings()

    missing = upload_ok(client, DWG_HEADER + b"1", "a.dwg")["id"]
    run_worker(test_engine, base.model_copy(update={"cad_dwg2dxf_path": "/nonexistent/dwg2dxf"}))
    job = detail(client, missing)["job"]
    assert (job["status"], job["error_code"]) == ("failed", "converter_missing")

    # dwg2dxf -y -o <target> <source>
    ok = fake_converter(tmp_path, "ok", f'cp "{source}" "$3"\n')
    converted = upload_ok(client, DWG_HEADER + b"2", "b.dwg")["id"]
    run_worker(test_engine, base.model_copy(update={"cad_dwg2dxf_path": ok}))
    result = detail(client, converted)
    assert result["job"]["status"] == "succeeded"
    assert result["job"]["convert_ms"] is not None
    assert result["job"]["convert_peak_rss_kb"] > 0
    assert features(result)["material"]["value"] == "SUS316L"

    slow = fake_converter(tmp_path, "slow", "sleep 5\n")
    timed = upload_ok(client, DWG_HEADER + b"3", "c.dwg")["id"]
    run_worker(
        test_engine,
        base.model_copy(update={"cad_dwg2dxf_path": slow, "cad_convert_timeout_seconds": 1}),
    )
    assert detail(client, timed)["job"]["error_code"] == "convert_timeout"

    empty = fake_converter(tmp_path, "fail", "exit 1\n")
    failed = upload_ok(client, DWG_HEADER + b"4", "d.dwg")["id"]
    run_worker(test_engine, base.model_copy(update={"cad_dwg2dxf_path": empty}))
    job = detail(client, failed)["job"]
    assert (job["error_code"], job["error_message"]) == (
        "convert_failed",
        "DWG를 DXF로 변환하지 못했습니다.",
    )
    # 실패한 도면은 다시 처리할 수 있다
    assert client.post(f"/qte/cad-files/{failed}/reprocess", headers=CSRF).status_code == 200
    run_worker(test_engine, base.model_copy(update={"cad_dwg2dxf_path": ok}))
    assert detail(client, failed)["job"]["status"] == "succeeded"


def test_extract_limits_and_unreadable(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01 실패 경로: 메모리 상한이 너무 낮음, 손상 DXF(복구 읽기), 미리보기 상한."""
    client = admin_client(make_client, test_engine)
    base = get_settings()
    memory = upload_ok(client, vessel_dxf_bytes(VesselSpec(drawing_no="M")))["id"]
    run_worker(test_engine, base.model_copy(update={"cad_extract_max_memory_mb": 64}))
    assert detail(client, memory)["job"]["error_code"] == "extract_start_failed"

    broken = b"0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n" + b"\xff" * 100
    unreadable = upload_ok(client, broken, "broken.dxf")["id"]
    run_worker(test_engine)
    broken_result = detail(client, unreadable)
    # ezdxf recover 모드가 읽어 내지만 남는 도형이 없다 → 실패로 처리한다(2026-12-03 바뀜:
    # 전에는 성공 + 경고였다. 도형 0개인 도면을 성공으로 넘기지 않는다는 사용자 결정)
    assert broken_result["job"]["status"] == "failed"
    assert broken_result["job"]["error_code"] == "drawing_empty"

    small = upload_ok(client, vessel_dxf_bytes(VesselSpec(drawing_no="S")))["id"]
    run_worker(test_engine, base.model_copy(update={"cad_preview_max_bytes": 100}))
    extraction = detail(client, small)["extraction"]
    assert extraction["has_preview"] is False
    assert extraction["preview_note"].startswith("미리보기 없음")
    assert client.get(f"/qte/cad-files/{small}/preview").status_code == 404

    many = upload_ok(client, vessel_dxf_bytes(VesselSpec(drawing_no="E")))["id"]
    run_worker(test_engine, base.model_copy(update={"cad_preview_max_entities": 5}))
    note = detail(client, many)["extraction"]["preview_note"]
    assert note.startswith("미리보기 없음: 엔터티가 많아")


def test_worker_claims_and_stale_recovery(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01: 작업은 하나씩 가져가고, 멈춘 작업은 시도 상한 안이면 다시 대기, 넘으면 실패."""
    client = admin_client(make_client, test_engine)
    first = upload_ok(client, vessel_dxf_bytes(VesselSpec(drawing_no="A")))["id"]
    second = upload_ok(client, vessel_dxf_bytes(VesselSpec(drawing_no="B")))["id"]
    a = claim_next_job(test_engine, "w1")
    b = claim_next_job(test_engine, "w2")
    assert a is not None and b is not None and a != b
    assert claim_next_job(test_engine, "w3") is None

    settings = get_settings().model_copy(update={"cad_job_max_attempts": 2})
    execute(test_engine, "UPDATE cad_jobs SET heartbeat_at = now() - interval '1 hour'")
    assert recover_stale_jobs(test_engine, settings) == 2
    assert detail(client, first)["job"]["status"] == "queued"
    for _ in range(2):
        claim_next_job(test_engine, "w1")
        claim_next_job(test_engine, "w2")
        execute(test_engine, "UPDATE cad_jobs SET heartbeat_at = now() - interval '1 hour'")
        recover_stale_jobs(test_engine, settings)
    job = detail(client, second)["job"]
    assert (job["status"], job["error_code"]) == ("failed", "stale")


def test_child_process_gets_no_secrets() -> None:
    """QTE-01: 변환·추출 자식 프로세스에는 DB 접속 정보·API 키를 넘기지 않는다."""
    env = child_env()
    assert set(env) == {
        "PATH",
        "HOME",
        "LANG",
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "OPENBLAS_NUM_THREADS",
        "OMP_NUM_THREADS",
    }


@pytest.mark.parametrize(
    ("returncode", "timed_out", "code"),
    [
        (4, False, "extract_memory"),
        (-9, False, "extract_memory"),
        (5, False, "extract_start_failed"),
        (2, False, "read_failed"),
        (3, False, "extract_failed"),
        (0, True, "extract_timeout"),
    ],
)
def test_extract_exit_code_mapping(returncode: int, timed_out: bool, code: str) -> None:
    """QTE-01: 추출 자식 프로세스 종료 상태를 고정 실패 코드로 바꾼다(메모리 상한 초과 포함)."""
    from app.cad_processing import StepResult, _extract_error

    error = _extract_error(get_settings(), StepResult(returncode, timed_out, 1, 1))
    assert error is not None and error.code == code


def test_qte01_empty_drawing_is_a_failure_and_dwg_conversion_is_blamed() -> None:
    """QTE-01: 도형이 하나도 없는 도면은 실패다. DWG에서 바꾼 것이면 변환 실패로 보고 이유를 남긴다.

    (변환기가 성공으로 끝나고 빈 DXF를 낸 실제 사례가 있었다.)
    """
    from app.cad_extract import EXIT_EMPTY_DRAWING
    from app.cad_processing import StepResult, _extract_error

    step = StepResult(EXIT_EMPTY_DRAWING, False, 1, 1)
    dwg = _extract_error(get_settings(), step, "dwg")
    assert dwg is not None and dwg.code == "convert_empty" and "변환 실패" in dwg.message
    dxf = _extract_error(get_settings(), step, "dxf")
    assert dxf is not None and dxf.code == "drawing_empty"


def test_qte01_empty_dxf_upload_fails_with_reason(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01 실패 경로: 도형이 없는 DXF를 올리면 처리가 실패하고 화면에 이유가 나온다."""
    from ezdxf.filemanagement import new as new_document

    stream = io.StringIO()
    new_document("R2010", setup=True).write(stream)
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, stream.getvalue().encode("utf-8"), "empty.dxf")["id"]
    run_worker(test_engine)
    job = detail(client, file_id)["job"]
    assert (job["status"], job["error_code"]) == ("failed", "drawing_empty")
    assert job["error_message"] == "도면에 도형이 하나도 없습니다."


def test_qte01_drawing_no_check_applies_to_every_path() -> None:
    """도면번호 검사(숫자 포함 4자 이상, 칸 이름 제외)를 모든 경로에 적용한다 (QTE-01)."""
    from app.cad_extract import TextItem, _drawing_no, drawing_no_value
    from app.cad_table import label_index

    keys = frozenset(label_index(company_drawing_spec().default_table_labels()))
    for bad in ["REV.NO.", "3", "-01", "1/20", "2026-01-05", "REV. NO.", "SCALE", "A-1"]:
        assert drawing_no_value(bad, keys) is None, bad
    assert drawing_no_value("VT-2026-001 (REV.1)", keys) == "VT-2026-001"

    label = TextItem("DWG. NO.", "1", 100, 100, "0")
    # 이웃 글자 경로: 가장 가까운 "REV.NO."와 "3"은 건너뛰고 받을 수 있는 값을 고른다
    near = [
        label,
        TextItem("REV.NO.", "2", 110, 100, "0"),
        TextItem("3", "3", 115, 100, "0"),
        TextItem("VT-2026-001", "4", 140, 100, "0"),
    ]
    assert _drawing_no(near, None)["value_text"] == "VT-2026-001"
    # 받을 수 있는 이웃이 없으면 값 없음(틀린 값을 넣지 않는다)
    missing = _drawing_no(near[:3], None)
    assert missing["value_text"] is None and missing["confidence"] == "none"
    # 같은 글자 안 경로와 블록 속성 경로도 같은 검사
    assert _drawing_no([TextItem("DWG NO : 3", "1", 0, 0, "0")], None)["value_text"] is None
    attrib = [TextItem("REV.NO.", "1", 0, 0, "0", tag="DWG_NO")]
    assert _drawing_no(attrib, None)["value_text"] is None
    ok_attrib = [TextItem("VT-2026-002", "1", 0, 0, "0", tag="DWG_NO")]
    assert _drawing_no(ok_attrib, None)["source"] == "dxf_attrib"
    # 파일 이름 경로도 같은 검사
    assert _drawing_no([], "S11.dxf")["value_text"] is None
    assert _drawing_no([], "VT-2026-003.dxf")["value_text"] == "VT-2026-003"


def test_qte01_height_ignores_fit_grades_part_marks_and_small_numbers() -> None:
    """끼워맞춤 공차 등급·부품 기호·100mm 미만은 높이가 아니다 (QTE-01)."""
    from app.cad_extract import TextItem

    _height = rules()._height

    def height(*texts: str) -> str | None:
        items = [TextItem(t, str(i), 0, 0, "0") for i, t in enumerate(texts)]
        value: str | None = _height(items)["value_number"]
        return value

    for bad in ["Ø50h6", "152H8", "Ø 120 H7", "H1", "H2", "H 6", "T.L-T.L 80", "H=99.9"]:
        assert height(bad) is None, bad
    assert height("152H8", "H1", "H=1500") == "1500"
    assert height("T.L - T.L 2,400") == "2400"
    assert height("H 100") == "100"


def test_capacity_ignores_material_codes() -> None:
    """QTE-01: SUS316L의 "316L"을 용량 316L로 읽지 않는다(실제 도면 확인 중 발견)."""
    from app.cad_extract import TextItem

    _capacity, _material = rules()._capacity, rules()._material
    texts = [TextItem("MATERIAL : SUS316L", "1", 0, 0, "0"), TextItem("CAP. 200L", "2", 0, 0, "0")]
    assert _capacity(texts)["value_number"] == "200"
    assert _capacity([TextItem("STS316L 3T", "1", 0, 0, "0")])["value_number"] is None
    # 강종 표기 "S.S 316L"도 용량이 아니고, 재질로 읽는다
    assert _capacity([TextItem("S.S 316L", "1", 0, 0, "0")])["value_number"] is None
    assert _material([TextItem("MATERIAL S.S 316L", "1", 0, 0, "0")])["value_text"] == "S.S316L"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("%%c1100", "Ø1100"),
        ("\\U+B3D9\\U+CCB4 SHELL", "동체 SHELL"),
        ("  ±%%p  ", "±±"),
    ],
)
def test_text_normalization(text: str, expected: str) -> None:
    """QTE-01: DXF 특수 코드(%%c)와 유니코드 이스케이프(\\U+XXXX)를 바꾼다."""
    from app.cad_extract import normalize_text

    assert normalize_text(text) == expected


def test_original_file_is_not_exposed(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-01: 원본은 DB에만 있고 API 응답에 들어가지 않는다."""
    client = admin_client(make_client, test_engine)
    body = upload_ok(client, vessel_dxf_bytes())
    assert "content" not in body
    with test_engine.connect() as connection:
        size = connection.execute(
            text("SELECT length(content) FROM cad_file_contents WHERE file_id = :id"),
            {"id": body["id"]},
        ).scalar_one()
    assert size == body["file_size"]


@pytest.mark.parametrize(
    ("low", "high"),
    [
        (None, (10.0, 10.0, 0.0)),
        ((0.0, 0.0, 0.0), None),
        # 빈 도면의 자리표시 값(최솟값 +1e20 > 최댓값 -1e20)
        ((1e20, 1e20, 1e20), (-1e20, -1e20, -1e20)),
        # 한쪽만 자리표시 값(절댓값 1e19 이상)
        ((0.0, 0.0, 0.0), (1e19, 50.0, 0.0)),
        ((-1e19, 0.0, 0.0), (100.0, 50.0, 0.0)),
        # 최솟값 > 최댓값(오래된 헤더 값)
        ((100.0, 0.0, 0.0), (50.0, 50.0, 0.0)),
        ((0.0, 80.0, 0.0), (50.0, 50.0, 0.0)),
        ((float("nan"), 0.0, 0.0), (50.0, 50.0, 0.0)),
        (("x", 0.0), (50.0, 50.0)),
    ],
)
def test_header_extents_unknown(low: Any, high: Any) -> None:
    """QTE-01: 헤더 범위가 없거나 자리표시 값·뒤집힌 값이면 "범위 미상"(None)이다."""
    from app.cad_extract import header_extents

    assert header_extents(low, high) is None


def test_header_extents_valid() -> None:
    """QTE-01: 정상 헤더 범위는 소수 둘째 자리로 반올림해 표시용으로 남긴다."""
    from app.cad_extract import header_extents

    assert header_extents((-1.234, 0.0, 0.0), (1e18, 20.005, 0.0)) == {
        "min": [-1.23, 0.0],
        "max": [1e18, 20.0],
    }


def test_unknown_extents_warn_and_never_feed_features(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01: 범위 미상 도면은 경고를 남기고, 헤더 범위 값은 D·H Feature 근거가 되지 않는다."""
    import io

    from ezdxf.filemanagement import new as new_document

    doc = new_document()
    doc.modelspace().add_text("MATERIAL : SUS304", dxfattribs={"insert": (0, 0)})
    # 헤더 범위를 동체처럼 보이는 크기(가로 1200, 세로 3000)로 넣어도 Feature에 쓰이지 않아야 한다
    # (ezdxf는 저장할 때 헤더 범위를 모형 공간 배치의 extmin/extmax로 덮어쓴다)
    msp_layout = doc.modelspace()
    # (0, 0, 0)은 ezdxf가 "값 없음"으로 보고 덮어쓰지 않으므로 (10, 10, 0)에서 시작한다
    msp_layout.dxf.extmin, msp_layout.dxf.extmax = (10, 10, 0), (1210, 3010, 0)
    stream = io.StringIO()
    doc.write(stream)
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, stream.getvalue().encode("utf-8"), "range.dxf")["id"]
    run_worker(test_engine)
    body = detail(client, file_id)
    assert body["extraction"]["extents"] == {"min": [10.0, 10.0], "max": [1210.0, 3010.0]}
    found = features(body)
    assert found["shell_inner_diameter_mm"]["value"] is None
    assert found["shell_height_mm"]["value"] is None

    msp_layout.dxf.extmin, msp_layout.dxf.extmax = (1e20, 1e20, 1e20), (-1e20, -1e20, -1e20)
    stream = io.StringIO()
    doc.write(stream)
    file_id = upload_ok(client, stream.getvalue().encode("utf-8"), "empty-range.dxf")["id"]
    run_worker(test_engine)
    body = detail(client, file_id)
    assert body["extraction"]["extents"] is None
    assert any("도면 범위 미상" in w for w in body["extraction"]["warnings"])


def _symbol_doc() -> Any:
    from ezdxf.filemanagement import new as new_document

    doc = new_document()
    doc.blocks.new("BOLT-M16")  # 형상 없는 기성 부품(원본 프로그램 내부 자료): 빈 블록 정의
    flange = doc.blocks.new("FLANGE-50A")
    flange.add_circle((0, 0), 50)  # 형상이 있는 블록은 표시하지 않는다
    msp = doc.modelspace()
    msp.add_line((0, 0), (1000, 0))
    msp.add_line((0, 0), (0, 2000))
    for x in (100, 300):
        msp.add_blockref("BOLT-M16", (x, 500))
    msp.add_blockref("FLANGE-50A", (500, 500))
    msp.add_text("MATERIAL : SUS304", dxfattribs={"insert": (0, -100)})
    return doc


def test_mark_symbols_for_empty_blocks() -> None:
    """QTE-01: 빈 블록 INSERT 위치에 원과 블록 이름을 그린다(형상 있는 블록은 제외)."""
    from app.cad_extract import SYMBOL_LAYER, mark_symbols

    doc = _symbol_doc()
    names = mark_symbols(doc, {"min": [0.0, 0.0], "max": [1000.0, 2000.0]})
    assert names == {"BOLT-M16": 2}
    marks = [e for e in doc.modelspace() if e.dxf.layer == SYMBOL_LAYER]
    assert sorted(e.dxftype() for e in marks) == ["CIRCLE", "CIRCLE", "TEXT", "TEXT"]
    circle = next(e for e in marks if e.dxftype() == "CIRCLE")
    # 대각선 √(1000² + 2000²) = 2236.07 × 0.004 = 8.94 → 반지름 4.47
    assert round(circle.dxf.radius, 2) == 4.47
    assert {e.dxf.text for e in marks if e.dxftype() == "TEXT"} == {"BOLT-M16"}
    # 범위 미상이면 기본 크기(10)
    assert mark_symbols(_symbol_doc(), None) == {"BOLT-M16": 2}


def test_empty_block_symbols_warn_and_keep_features(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01: 빈 블록 심볼은 경고로 알리고 미리보기를 만든다. 표시 글자는 Feature 근거가 아니다."""
    import io

    stream = io.StringIO()
    _symbol_doc().write(stream)
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, stream.getvalue().encode("utf-8"), "symbols.dxf")["id"]
    run_worker(test_engine)
    body = detail(client, file_id)
    assert body["extraction"]["has_preview"] is True
    assert any(
        w.startswith("형상 없는 기성 부품 심볼 2개(1종)") for w in body["extraction"]["warnings"]
    )
    found = features(body)
    assert found["material"]["value"] == "SUS304"
    assert all("BOLT" not in str(f["candidates"]) for f in body["features"])


def test_material_and_plate_thickness_rules() -> None:
    """QTE-01: 기계 구조용 강종(SCM440·S45C 등)과 판재의 붙여 쓴 두께(PLATE, T10)를 읽는다.

    붙여 쓴 T 두께는 판재 문맥에서만 읽는다(도면 구역 표시 "T10" 같은 글자를 두께로 보지 않게).
    """
    from app.cad_extract import TextItem

    _material, _thickness = rules()._material, rules()._thickness

    def item(value: str) -> TextItem:
        return TextItem(value, "1", 0, 0, "0")

    for sample, expected in (
        ("MATERIAL SCM440", "SCM440"),
        ("S45C", "S45C"),
        ("SM45C 열처리", "SM45C"),
        ("SS275", "SS275"),
        ("SPCC 1.6", "SPCC"),
    ):
        assert _material([item(sample)])["value_text"] == expected, sample
    assert _material([item("SCM")])["value_text"] is None
    assert _thickness([item("PC PLATE, T10")])["value_number"] == "10"
    assert _thickness([item("철판 T4.5")])["value_number"] == "4.5"
    assert _thickness([item("T10")])["value_number"] is None  # 판재 문맥 없음
    assert _thickness([item("PLATE T100")])["value_number"] is None  # 1~50mm 밖
