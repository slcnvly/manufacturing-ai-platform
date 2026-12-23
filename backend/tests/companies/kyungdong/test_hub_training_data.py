"""AI학습 데이터관리 API 테스트 (HUB-05). 데이터는 모두 synthetic(가상)이다."""

import hashlib
import io
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine

from tests.companies.kyungdong.test_quote_flow import generate
from tests.helpers import CSRF, audit_rows, execute, holds_number
from tests.order_helpers import admin_client, count, role_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
URL = "/hub/training-data"


def _kind(body: dict[str, Any], key: str) -> dict[str, Any]:
    (found,) = [k for k in body["kinds"] if k["key"] == key]
    return dict(found)


def _quote(engine: Engine, no: str, actual: str | None, **fields: Any) -> None:
    values = {"material": "SUS304", "weight": "120.5", "drawing": "VD-1", "dims": "1000x2000"}
    values.update(fields)
    execute(
        engine,
        "INSERT INTO quote_history (quote_no, quote_date, drawing_no, main_material,"
        " total_weight_kg, main_dimensions, quote_amount, actual_cost, data_source)"
        " VALUES (:no, '2026-10-01', :drawing, :material, :weight, :dims, 1000000, :actual,"
        " 'synthetic')",
        no=no,
        actual=actual,
        **values,
    )


def _sheet(content: bytes, name: str) -> list[tuple[Any, ...]]:
    return list(load_workbook(io.BytesIO(content))[name].iter_rows(values_only=True))


def test_hub05_empty_shows_zero_and_blocks_export(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """자료가 없으면 건수 0, 빠진 칸 비율은 값 없음(0%가 아니다), 내보내기는 거부 (HUB-05)."""
    client = admin_client(make_client, test_engine)
    body = client.get(URL).json()
    assert body["data_kind"] == "synthetic" and body["exports"] == []
    assert [k["key"] for k in body["kinds"]] == [
        "drawing_values",
        "quote_cost_pairs",
        "drawing_answers",
    ]
    for kind in body["kinds"]:
        assert kind["ready_count"] == 0 and kind["missing_percent"] is None
        assert kind["exportable"] is False and kind["blocked_reason"]
    answers = _kind(body, "drawing_answers")
    # 2026-11-25: 자료 요청 표의 도면 확인 시트로 받게 되어 "받을 표 없음"이 아니다(0건일 뿐이다)
    assert answers["available"] is True and answers["cell_count"] == 0
    assert client.get(f"{URL}/drawing_values/export").status_code == 409
    assert client.get(f"{URL}/drawing_answers/export").status_code == 409
    assert client.get(f"{URL}/no_such/export").status_code == 404
    assert count(test_engine, "training_exports") == 0


def test_hub05_drawing_values_counts_and_versioned_export(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """사람이 확정·수정한 도면 값이 학습 데이터로 세어지고, 내보낼 때마다 버전이 오른다 (HUB-05)."""
    client = admin_client(make_client, test_engine)
    generate(client, test_engine, 2)  # 도면 2개: 필수 Feature 확정, 모델 코드는 사람이 고친 값
    human = scalar(
        test_engine, "SELECT count(*) FROM cad_features WHERE status IN ('confirmed', 'edited')"
    )
    total = scalar(test_engine, "SELECT count(*) FROM cad_features")
    missing = scalar(test_engine, "SELECT count(*) FROM cad_features WHERE status = 'missing'")
    edits = scalar(test_engine, "SELECT count(*) FROM cad_feature_edits")
    kind = _kind(client.get(URL).json(), "drawing_values")
    assert kind["ready_count"] == human > 0 and kind["pending_count"] == total - human
    assert kind["cell_count"] == total and kind["missing_cells"] == missing
    assert Decimal(kind["missing_percent"]) == (Decimal(missing) * 100 / total).quantize(
        Decimal("0.1")
    )
    assert kind["edit_count"] == edits > 0 and kind["last_changed_at"] is not None
    assert kind["exportable"] is True and kind["last_export"] is None

    first = client.get(f"{URL}/drawing_values/export")
    assert first.status_code == 200, first.text
    assert 'filename="training_drawing_values_v1_' in first.headers["content-disposition"]
    rows = _sheet(first.content, "학습데이터")
    assert rows[0][:5] == ("도면 ID", "도면 파일", "Feature", "확정한 값", "상태")
    assert len(rows) - 1 == human
    assert {r[4] for r in rows[1:]} <= {"확정", "수정"}
    # 사람이 손댄 칸은 수정 횟수가 1 이상이고, 그 칸 수는 수정 이력이 있는 Feature 수와 같다
    touched = [r for r in rows[1:] if r[6] >= 1]
    assert len(touched) == scalar(
        test_engine,
        "SELECT count(DISTINCT e.feature_id) FROM cad_feature_edits e JOIN cad_features f"
        " ON f.id = e.feature_id WHERE f.status IN ('confirmed', 'edited')",
    )
    assert touched and sum(r[6] for r in rows[1:]) <= edits
    note = dict(r[:2] for r in _sheet(first.content, "안내"))
    assert note["버전"] == 1 and note["행 수"] == human
    # 2026-12-23 PM 결정: 내려받은 파일에 데이터 종류를 표시하지 않는다
    assert "데이터 종류" not in note
    shown = " ".join(str(value) for line in note.items() for value in line)
    assert "가상" not in shown and "synthetic" not in shown.lower()

    second = client.get(f"{URL}/drawing_values/export")
    assert 'filename="training_drawing_values_v2_' in second.headers["content-disposition"]
    # 내보낸 시각을 여기서 정한다(2판이 하루 늦다). 두 요청 사이에 컴퓨터 시계가
    # 뒤로 보정되어도 "최신 먼저" 순서가 달라지지 않는다.
    for version_no in (1, 2):
        execute(
            test_engine,
            "UPDATE training_exports SET exported_at = :at"
            " WHERE dataset = 'drawing_values' AND version_no = :version_no",
            at=f"2026-01-0{version_no}T00:00:00+00",
            version_no=version_no,
        )
    body = client.get(URL).json()
    assert [(e["dataset"], e["version_no"]) for e in body["exports"]] == [
        ("drawing_values", 2),
        ("drawing_values", 1),
    ]
    assert body["exports"][1]["content_sha256"] == hashlib.sha256(first.content).hexdigest()
    assert body["exports"][0]["row_count"] == human and body["exports"][0]["exported_by"]
    assert _kind(body, "drawing_values")["last_export"]["version_no"] == 2
    logs = audit_rows(test_engine, "training_data.exported")
    assert [log["after"]["version_no"] for log in logs] == [1, 2]


def test_hub05_quote_cost_pairs_need_actual_cost_and_price_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """실제 원가가 있는 견적만 짝이다. 금액이 든 내보내기는 금액 권한 역할만 (HUB-05)."""
    client = admin_client(make_client, test_engine)
    _quote(test_engine, "VQ-1", "800000")
    _quote(test_engine, "VQ-2", None)  # 실제 원가 없음 → 짝이 아니다
    _quote(test_engine, "VQ-3", "950000.50", material=None, weight=None)
    kind = _kind(client.get(URL).json(), "quote_cost_pairs")
    assert (kind["ready_count"], kind["pending_count"]) == (2, 1)
    # 칸 = 3건 × (입력 4칸 + 실제 원가 1칸) = 15, 빠진 칸 = 재질 1 + 중량 1 + 실제 원가 1
    assert (kind["cell_count"], kind["missing_cells"]) == (15, 3)
    assert Decimal(kind["missing_percent"]) == Decimal("20.0")
    assert kind["has_price"] is True and kind["edit_count"] is None

    exported = client.get(f"{URL}/quote_cost_pairs/export")
    assert exported.status_code == 200, exported.text
    rows = _sheet(exported.content, "학습데이터")
    assert [r[0] for r in rows[1:]] == ["VQ-1", "VQ-3"]
    assert rows[2][3] is None and rows[2][4] is None  # 빠진 값은 빈 칸(0이 아니다)
    assert rows[2][7] == "950000.5" and rows[1][6] == "1000000"

    # 조회 역할: 건수는 보지만 금액이 든 파일은 내보낼 수 없다
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    seen = _kind(viewer.get(URL).json(), "quote_cost_pairs")
    assert seen["ready_count"] == 2 and seen["exportable"] is False
    assert "금액 열람 권한" in seen["blocked_reason"]
    assert viewer.get(f"{URL}/quote_cost_pairs/export").status_code == 403
    assert not holds_number(viewer.get(URL).json(), "800000")
    assert count(test_engine, "training_exports") == 1


def test_hub05_requires_login_and_read_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """로그인 필요. 데이터허브 읽기 역할은 현황을 본다. 쓰기 경로는 없다 (HUB-05)."""
    assert make_client().get(URL).status_code == 401
    assert make_client().get(f"{URL}/drawing_values/export").status_code == 401
    admin_client(make_client, test_engine)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get(URL).status_code == 200
    assert viewer.post(URL, headers=CSRF).status_code == 405
