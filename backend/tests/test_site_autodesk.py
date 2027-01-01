"""현장의 부재 목록을 두 방식으로 읽어 견주기 테스트 (QTE-01, QTE-02). 바깥 접속은 없다.

현장·도면·부재 줄·견적은 모두 지어낸 값이고, 두 방식의 결과를 DB에 바로 넣어 견주는 셈만 본다
(실제 추출까지 이어지는 시험은 현장 단위 견적을 쓰는 회사의 테스트에 있다).

- 정상 경로: 규격·길이·수량이 모두 맞아야 맞은 줄, 이름은 보여 주기만,
  전체와 "길이·수량 없는 현장을 뺀 것" 두 벌, 원본이 있으면 작업본을 안 씀, 읽기 요청,
  부재 줄이 실행 기록에 남음.
- 실패 경로: 읽지 못한 방식은 0점으로 분모에 들어감, 규칙 버전이 다르면·견적서가 없으면 견주지 않음,
  연결 안 됨 503, 권한 없음 403, 다른 구조의 회사 404.
"""

import dataclasses
import json
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import cad_autodesk, qte_site_api
from app.cad_processing import StepResult
from app.company import profile_for
from app.config import Settings
from app.models import (
    CadAutodeskRun,
    CadExtraction,
    CadFile,
    CadFileContent,
    CadJob,
    Customer,
    MemberList,
    MemberSpec,
    Site,
    SiteDrawing,
    SiteQuote,
    SiteQuoteLine,
    User,
)
from app.qte_site_autodesk_api import Truth, matched_lines, pair
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_cad_autodesk import aps_settings

MakeClient = Callable[[], TestClient]
SPEC = ("square_tube", Decimal(100), Decimal(50), Decimal("2.3"))
APS = {
    "aps_enabled": True,
    "aps_client_id": "Test-Client",
    "aps_client_secret": aps_settings().aps_client_secret,
}


@pytest.fixture(autouse=True)
def site_company(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """테스트 회사에 현장 단위 견적 구조가 있는 것처럼 연다(이 파일 안에서만)."""

    def with_sites(settings: Settings) -> Any:
        return dataclasses.replace(
            profile_for(settings), weight_quote_module="tests.company_fixtures.testco.estimate"
        )

    monkeypatch.setattr(qte_site_api, "profile_for", with_sites)
    with override_settings(company="testco"):
        yield


def line(mark: str, length: int, quantity: int, **changes: Any) -> dict[str, Any]:
    """추출 규칙이 내는 부재 줄 하나."""
    return {
        "shape": "square_tube",
        "height": 100,
        "width": 50,
        "thickness": "2.3",
        "length_mm": length,
        "quantity": quantity,
        "mark": mark,
        "rule": "T",
        "origin": "table",
        **changes,
    }


def found(*lines: tuple[Any, ...]) -> dict[tuple[Any, ...], dict[str, Any]]:
    return {key: {"quantity": Decimal(quantity)} for key, quantity in lines}


class Maker:
    """현장 하나씩: 도면, 두 방식의 부재 줄, 최종 견적."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.count = 0
        with Session(engine) as db:
            self.user = db.scalars(select(User.id).order_by(User.id)).first()
            customer = Customer(
                customer_code="C-1", customer_name="시험 거래처", data_source="synthetic"
            )
            db.add(customer)
            for thickness in ("2.3", "2.1"):
                db.add(
                    MemberSpec(
                        spec_code=f"SQ-100x50x{thickness}",
                        shape="square_tube",
                        height=Decimal(100),
                        width=Decimal(50),
                        thickness=Decimal(thickness),
                        data_source="synthetic",
                        created_by=self.user,
                    )
                )
            db.commit()
            self.customer = customer.id

    def site(self, quote: list[tuple[Any, ...]] | None, *, lacks: bool = False) -> int:
        """quote = [(이름, 두께, 길이, 수량)]. None이면 견적이 없다."""
        self.count += 1
        with Session(self.engine) as db:
            site = Site(
                site_no=f"C-1-{self.count:03d}",
                customer_id=self.customer,
                name=f"시험 현장 {self.count}",
                first_seen_on=date(2026, 12, 1),
                drawing_lacks_values=lacks,
                data_source="synthetic",
                created_by=self.user,
            )
            db.add(site)
            db.flush()
            if quote is not None:
                members = MemberList(
                    site_id=site.id,
                    source="manual",
                    status="confirmed",
                    data_source="synthetic",
                    created_by=self.user,
                )
                db.add(members)
                db.flush()
                # 최종이 아닌 앞 판은 정답이 아니다
                for revision, is_final in ((1, False), (2, True)):
                    head = SiteQuote(
                        site_id=site.id,
                        revision=revision,
                        quote_date=date(2026, 12, 2),
                        member_list_id=members.id,
                        is_complete=True,
                        is_final=is_final,
                        data_source="synthetic",
                        created_by=self.user,
                    )
                    db.add(head)
                    db.flush()
                    for number, (name, thickness, length, quantity) in enumerate(quote, start=1):
                        db.add(
                            SiteQuoteLine(
                                quote_id=head.id,
                                line_no=number,
                                kind="member",
                                name=name,
                                quote_spec_code=f"SQ-100x50x{thickness}",
                                length_mm=Decimal(length),
                                quantity=Decimal(quantity if is_final else 1),
                            )
                        )
                    db.add(
                        SiteQuoteLine(quote_id=head.id, line_no=99, kind="transport", name="운반비")
                    )
            db.commit()
            return site.id

    def drawing(
        self,
        site_id: int,
        current: list[dict[str, Any]] | None,
        autodesk: list[dict[str, Any]] | str | None,
        *,
        name: str = "plan.dwg",
        kind: str = "original",
        rule: str = "r1",
        content: bytes = b"EZDXF_META",
    ) -> int:
        """current None = 지금 방식이 실패. autodesk 글자 = 실패 사유, None = 아직 읽지 않음."""
        self.count += 1
        with Session(self.engine) as db:
            cad_file = CadFile(
                file_name=name,
                file_size=1,
                file_sha256=f"{self.count:064d}",
                file_format=name.rsplit(".", 1)[1],
                data_source="synthetic",
                uploaded_by=self.user,
            )
            db.add(cad_file)
            db.flush()
            db.add(CadFileContent(file_id=cad_file.id, content=content))
            db.add(
                SiteDrawing(
                    site_id=site_id, cad_file_id=cad_file.id, kind=kind, created_by=self.user
                )
            )
            db.add(CadJob(file_id=cad_file.id, status="failed" if current is None else "succeeded"))
            if current is not None:
                db.add(
                    CadExtraction(
                        file_id=cad_file.id,
                        entity_counts={},
                        text_count=0,
                        dimension_count=0,
                        layer_count=0,
                        warnings=[],
                        member_lines=current,
                        member_rule_version="r1",
                    )
                )
            if isinstance(autodesk, str):
                db.add(CadAutodeskRun(file_id=cad_file.id, status="error", reason=autodesk))
            elif autodesk is not None:
                db.add(
                    CadAutodeskRun(
                        file_id=cad_file.id,
                        status="ok",
                        features={},
                        member_lines=autodesk,
                        member_rule_version=rule,
                    )
                )
            db.commit()
            return cad_file.id


@pytest.fixture
def client(make_client: MakeClient, test_engine: Engine) -> TestClient:
    return admin_client(make_client, test_engine)


@pytest.fixture
def maker(client: TestClient, test_engine: Engine) -> Maker:
    return Maker(test_engine)


def compare(client: TestClient, site_id: int) -> dict[str, Any]:
    response = client.get(f"/qte/sites/{site_id}/autodesk")
    assert response.status_code == 200, response.text
    return dict(response.json())


# ---------------------------------------------------------------- 셈


def test_match_needs_spec_length_and_quantity() -> None:
    """QTE-02: 규격(두께까지)·길이(±1mm)·수량이 모두 같아야 맞은 줄이고, 견적서 줄 수로 센다."""
    truth = {
        (*SPEC, Decimal(2000)): Truth("기둥", Decimal(10), 2),
        (*SPEC, Decimal(3000)): Truth("보", Decimal(5), 1),
        (*SPEC, Decimal(4000)): Truth("퍼린", Decimal(7), 1),
    }
    thin = (*SPEC[:3], Decimal("2.1"))
    lines = found(
        ((*SPEC, Decimal(2001)), 10),  # 반올림 차이는 받아들인다
        ((*SPEC, Decimal(3000)), 4),  # 수량 다름
        ((*thin, Decimal(4000)), 7),  # 두께 다름
        ((*SPEC, Decimal(5000)), 1),  # 견적서에 없음
    )
    assert matched_lines(truth, lines) == 2
    assert matched_lines(truth, lines, any_thickness=True) == 3
    assert len(pair(truth, lines)) == 2


def test_one_found_group_is_used_once() -> None:
    """QTE-02 실패 경로: 추출 묶음 하나로 이웃한 견적서 줄 두 개를 맞히지 않는다."""
    truth = {
        (*SPEC, Decimal(2000)): Truth("가", Decimal(4), 1),
        (*SPEC, Decimal(2001)): Truth("나", Decimal(4), 1),
    }
    assert matched_lines(truth, found(((*SPEC, Decimal(2000)), 4))) == 1
    assert matched_lines(truth, {}) == 0


# ---------------------------------------------------------------- 현장 하나


def test_site_compare_shows_both_methods_against_final_quote(
    client: TestClient, maker: Maker
) -> None:
    """QTE-02: 최종 견적서의 줄마다 두 방식의 이름·수량이 나란히 나오고, 점수는 같은 기준이다."""
    site_id = maker.site([("기둥", "2.3", 2000, 10), ("보", "2.3", 3000, 5)])
    maker.drawing(
        site_id,
        [line("G1", 2000, 10), line("G2", 3000, 4)],
        [line("G1", 2000, 10), line("G2", 3000, 5), line("G9", 700, 1)],
    )
    # 원본이 있으면 작업본은 어느 방식에도 쓰지 않는다
    maker.drawing(site_id, [line("W", 9000, 9)], None, name="copy.dwg", kind="work_copy")
    body = compare(client, site_id)
    assert (body["state"], body["quote_lines"], len(body["drawings"])) == ("ready", 2, 1)
    assert (body["current"]["matched"], body["autodesk"]["matched"]) == (1, 2)
    assert (body["current"]["extra_groups"], body["autodesk"]["extra_groups"]) == (0, 1)
    column, beam, extra = body["rows"]
    assert (column["quote"]["name"], column["current"]["name"]) == ("기둥", "G1")
    assert column["current"]["matches"] is column["autodesk"]["matches"] is True
    assert (beam["current"]["matches"], beam["autodesk"]["matches"]) == (False, True)
    assert extra["quote"] is None and extra["current"] is None
    assert (extra["autodesk"]["name"], extra["autodesk"]["matches"]) == ("G9", None)


@pytest.mark.parametrize(
    ("quote", "current", "autodesk", "changes", "state"),
    [
        (None, [], [], {}, "no_quote"),
        ([("기둥", "2.3", 2000, 1)], [], None, {}, "not_read"),
        ([("기둥", "2.3", 2000, 1)], [], [], {"rule": "r0"}, "rule_version"),
        ([("기둥", "2.3", 2000, 1)], [], [], {"name": "plan.pdf"}, "not_dwg"),
        # DXF도 견줄 수 있다(남은 까닭은 견적서가 없는 것뿐이다)
        (None, [], [], {"name": "plan.dxf"}, "no_quote"),
    ],
)
def test_sites_that_cannot_be_compared_have_no_score(
    client: TestClient,
    maker: Maker,
    quote: list[tuple[Any, ...]] | None,
    current: list[Any],
    autodesk: list[Any] | None,
    changes: dict[str, Any],
    state: str,
) -> None:
    """QTE-02 실패 경로: 조건이 갖춰지지 않은 현장은 점수를 내지 않고 이유를 보인다."""
    site_id = maker.site(quote)
    maker.drawing(site_id, current, autodesk, **changes)
    body = compare(client, site_id)
    assert (body["state"], body["current"], body["autodesk"]) == (state, None, None)


def test_failed_reading_counts_as_nothing_found(client: TestClient, maker: Maker) -> None:
    """QTE-02 실패 경로: 읽지 못한 방식도 분모에 들어간다(빼서 점수를 올리지 않는다)."""
    quote = [("기둥", "2.3", 2000, 10)]
    first = maker.site(quote)
    maker.drawing(first, [line("G1", 2000, 10)], "job_failedInstructions")
    second = maker.site(quote)
    maker.drawing(second, None, [line("G1", 2000, 10)])
    one, two = compare(client, first), compare(client, second)
    assert one["state"] == two["state"] == "ready"
    assert (one["autodesk"]["matched"], one["autodesk"]["failed_drawings"]) == (0, 1)
    assert (two["current"]["matched"], two["current"]["failed_drawings"]) == (0, 1)
    summary = client.get("/qte/site-autodesk/summary").json()["all"]
    assert summary["quote_lines"] == 2
    assert summary["current"]["matched"] == summary["autodesk"]["matched"] == 1


# ---------------------------------------------------------------- 요약과 표시


def test_summary_has_all_and_without_lacking_sites(
    client: TestClient, maker: Maker, test_engine: Engine
) -> None:
    """QTE-02: 도면에 길이·수량이 없다고 표시한 현장은 따로 묶여, 전체와 뺀 결과가 모두 나온다."""
    good = maker.site([("기둥", "2.3", 2000, 10)])
    maker.drawing(good, [line("G1", 2000, 10)], [line("G1", 2000, 10)])
    lacking = maker.site([("보", "2.3", 3000, 5), ("보", "2.1", 3100, 5)])
    maker.drawing(lacking, [], [line("G2", 3000, 5)])
    # Autodesk로 읽어 본 적이 없는 현장은 요약에 나오지 않는다
    maker.drawing(maker.site(None), [], None)
    before = client.get("/qte/site-autodesk/summary").json()
    assert before["all"] == before["without_lacking"]
    marked = client.put(
        f"/qte/sites/{lacking}/drawing-values", json={"lacks_values": True}, headers=CSRF
    )
    assert marked.status_code == 200 and marked.json()["lacks_values"] is True
    body = client.get("/qte/site-autodesk/summary").json()
    everything, rest = body["all"], body["without_lacking"]
    assert (everything["sites"], everything["quote_lines"]) == (2, 3)
    assert (everything["current"]["matched"], everything["autodesk"]["matched"]) == (1, 2)
    assert (rest["sites"], rest["quote_lines"]) == (1, 1)
    assert (rest["current"]["matched"], rest["autodesk"]["matched"]) == (1, 1)
    assert [s["lacks_values"] for s in body["sites"]] == [False, True]
    assert len(audit_rows(test_engine, "site.drawing_values_marked")) == 1


# ---------------------------------------------------------------- 읽기 요청과 권한


def test_request_queues_input_drawings_once(
    client: TestClient, maker: Maker, test_engine: Engine
) -> None:
    """QTE-01: 이 현장에서 쓰는 DWG만 대기열에 들어가고, 기다리는 동안은 또 넣지 않는다."""
    site_id = maker.site(None)
    original = maker.drawing(site_id, [], None)
    maker.drawing(site_id, [], None, name="copy.dwg", kind="work_copy")
    with override_settings(company="testco", **APS):
        made = client.post(f"/qte/sites/{site_id}/autodesk", headers=CSRF)
        again = client.post(f"/qte/sites/{site_id}/autodesk", headers=CSRF)
    assert made.status_code == 202, made.text
    assert again.status_code == 409
    with Session(test_engine) as db:
        assert [r.file_id for r in db.scalars(select(CadAutodeskRun))] == [original]
    assert len(audit_rows(test_engine, "site.autodesk_requested")) == 1


def test_request_failures(client: TestClient, maker: Maker, make_client: MakeClient) -> None:
    """QTE-01 실패 경로: 도면 없음·시연용 아님 400, 연결 안 됨 503, 없는 현장 404, 실제 환경."""
    site_id = maker.site(None)
    path = f"/qte/sites/{site_id}/autodesk"
    assert client.post(path, headers=CSRF).status_code == 400
    maker.drawing(site_id, [], None)
    assert client.post(path, headers=CSRF).status_code == 503
    assert client.post("/qte/sites/999999/autodesk", headers=CSRF).status_code == 404
    maker.drawing(site_id, [], None, name="other.dwg", content=b"AC1032")
    with override_settings(company="testco", **APS):
        refused = client.post(path, headers=CSRF)
    assert refused.status_code == 400 and "시연용 도면만" in refused.json()["detail"]
    assert (
        cad_autodesk.availability(aps_settings(data_kind="real")) == "environment"
    )  # 실제 도면은 허락한 환경에서만 나간다


def test_viewer_can_look_but_not_change(
    maker: Maker, make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-02 실패 경로: 조회 역할은 볼 수만 있고 로그인하지 않으면 401이다."""
    site_id = maker.site(None)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    allowed = viewer.get(f"/qte/sites/{site_id}/autodesk").status_code
    assert allowed == viewer.get("/qte/site-autodesk/summary").status_code
    assert viewer.post(f"/qte/sites/{site_id}/autodesk", headers=CSRF).status_code == 403
    changed = viewer.put(
        f"/qte/sites/{site_id}/drawing-values", json={"lacks_values": True}, headers=CSRF
    )
    assert changed.status_code == 403
    assert make_client().get(f"/qte/sites/{site_id}/autodesk").status_code == 401


def test_company_without_sites_gets_404(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-02 실패 경로: 현장 단위 견적을 쓰지 않는 회사에서는 없는 주소다."""
    monkeypatch.setattr(qte_site_api, "profile_for", profile_for)
    assert client.get("/qte/site-autodesk/summary").status_code == 404
    assert client.get("/qte/sites/1/autodesk").status_code == 404


def test_result_keeps_member_lines_and_rule_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-01: 추출 프로그램이 낸 부재 줄과 규칙 버전을 그대로 받아 둔다(없는 회사는 None)."""
    result: dict[str, Any] = {"features": {}, "member_lines": [line("G1", 2000, 1)]}

    def fake_extract(settings: Settings, dxf: Path, out_dir: Path, file_name: str) -> StepResult:
        (out_dir / "result.json").write_text(json.dumps(result), "utf-8")
        return StepResult(returncode=0, timed_out=False, elapsed_ms=1, peak_rss_kb=1)

    monkeypatch.setattr(cad_autodesk, "extract", fake_extract)
    for folder, version in (("a", "r1"), ("b", None)):
        if version:
            result["member_rule_version"] = version
        else:
            result.pop("member_rule_version"), result.pop("member_lines")
        (tmp_path / folder).mkdir()
        values = cad_autodesk._read_result(
            aps_settings(), tmp_path / "r.dxf", tmp_path / folder, "x"
        )
        assert values.member_rule_version == version
        assert (values.member_lines is None) is (version is None)
