"""현장 도면 → 부재 목록 초안 테스트 (QTE-01, QTE-02). 도면과 값은 모두 가상이다.

인식 정확도를 재는 테스트가 아니다. 가상 현장 도면(부재표·단품도 두 방식)으로 규칙이 적힌 대로
돌고 초안 → 검토 → 다시 만들기 흐름이 이어지는지를 본다. 회사 이름은 적지 않는다
(현장 단위 견적 구조와 가상 현장 도면 생성기가 있는 회사를 찾아 쓴다).

- 정상 경로: 두 방식의 도면에서 부재 줄이 읽힘, 올리기 → 처리 → 초안(출처·알림·대응표 표시),
  고친 줄 표시, 손대지 않은 초안은 다시 만들 때 바뀌고 손댄 초안은 새 판이 됨,
  원본이 있으면 작업본을 안 씀.
- 실패 경로: 쓰기 권한 없음 403, 로그인 안 함 401, 다른 구조의 회사 404, 없는 현장 404,
  잘못된 종류 422, 없는 줄 번호 422, 부재 줄이 없는 도면은 초안 없음(409),
  종류를 모르는 규격은 빼고 알림.
"""

import importlib
import io
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from app.config import get_settings
from simulator.company_modules import company_module
from tests.companies.onetouch.test_qte_site_api import _company, _customers, _post
from tests.companies.onetouch.test_qte_site_quote_api import _site
from tests.flow_helpers import run_worker
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]

CODE = _company(True)
site_cad: Any = company_module(CODE, "site_cad")
assert site_cad is not None
rules: Any = __import__(load_profile(CODE).drawing.rules_module, fromlist=["member_lines"])


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=CODE):
        yield


def _work(engine: Engine) -> int:
    return run_worker(engine, get_settings().model_copy(update={"company": CODE}))


def _dxf(doc: Any) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _upload(
    client: TestClient, site_id: int, content: bytes, name: str, kind: str = "original", **form: str
) -> Any:
    return client.post(
        f"/qte/sites/{site_id}/drawings",
        files={"file": (name, content, "application/octet-stream")},
        data={"kind": kind, **form},
        headers=CSRF,
    )


def _add(
    client: TestClient, site_id: int, content: bytes, name: str, kind: str = "original", **form: str
) -> dict[str, Any]:
    response = _upload(client, site_id, content, name, kind, **form)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _key(line: dict[str, Any]) -> tuple[Any, ...]:
    return (
        line["shape"],
        line["height"],
        line["width"],
        line["thickness"],
        line["length_mm"],
        line["quantity"],
        line["mark"],
    )


def _drawings(client: TestClient, site_id: int) -> list[dict[str, Any]]:
    response = client.get(f"/qte/sites/{site_id}/drawings")
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


def _lists(client: TestClient, site_id: int) -> list[dict[str, Any]]:
    response = client.get(f"/qte/sites/{site_id}/member-lists")
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


def _list(client: TestClient, list_id: int) -> dict[str, Any]:
    response = client.get(f"/qte/member-lists/{list_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


def _redraft(client: TestClient, site_id: int) -> Any:
    return client.post(f"/qte/sites/{site_id}/member-lists/draft", headers=CSRF)


def _short(line: dict[str, Any]) -> tuple[str, int, int]:
    return (line["name"], int(float(line["length_mm"])), int(float(line["quantity"])))


def _as_input(line: dict[str, Any], **changes: Any) -> dict[str, Any]:
    body = {
        "from_line_no": line["line_no"],
        "zone": line["zone"],
        "name": line["name"],
        "spec_code": line["spec_code"],
        "length_mm": line["length_mm"],
        "quantity": line["quantity"],
        "is_punched": line["is_punched"],
    }
    return {**body, **changes}


@pytest.mark.parametrize(
    ("style", "origin"), [("table_document", "table"), ("piece_document", "dimension")]
)
def test_qte01_member_rules_read_both_drawing_styles(style: str, origin: str) -> None:
    """QTE-01: 부재표 방식과 단품도 방식의 가상 도면에서 생성기가 적은 부재 줄이 그대로 읽힌다."""
    found = rules.member_lines(getattr(site_cad, style)())
    assert sorted(map(_key, found)) == sorted(map(_key, site_cad.expected_members()))
    assert {line["origin"] for line in found} == {origin}


@pytest.mark.parametrize(
    ("text", "shape"),
    [
        ("SQ100*50*2.3T(POSMAC)", "square_tube"),
        ("sq 100x100x3.2t", "square_tube"),
        ("ㅁ-100x100x2.3T", "square_tube"),
        ("C100*50*20*2.3T", "c_channel"),
        ("90x90x4.0t", ""),
    ],
)
def test_qte01_member_rules_read_square_tube_marks(text: str, shape: str) -> None:
    """QTE-01 (r6): "SQ" 표기도 각관으로 읽는다. 머리글이 없는 규격은 종류를 모르는 그대로다."""
    package = rules.__name__.rsplit(".", 1)[0]
    parsed = importlib.import_module(f"{package}.member_rules").parse_spec(text)
    assert parsed is not None and parsed.shape == shape


def test_qte01_member_rules_inline_text_total_and_unknown_shape() -> None:
    """QTE-01: 한 글자 표기는 글자 출처로 읽고, 합계 줄·부재가 아닌 줄은 읽지 않는다.

    종류를 알 수 없는 규격은 종류를 비워서 낸다(초안에서 뺀다).
    """
    doc = site_cad.table_document(site_cad.DEMO_MEMBERS[:3])
    msp = doc.modelspace()
    for y, text in (
        (-3000, "K1 2,400mm 6ea"),
        (-3300, "가상 PL 500mm 4ea"),
        (-5000, "90x90x4.0t"),
        (-5300, "K2 1,200mm 2ea"),
    ):
        msp.add_text(text, dxfattribs={"height": 100}).set_placement((0, y))
    found = rules.member_lines(doc)
    by_mark = {line["mark"]: line for line in found}
    assert len(found) == 5 and "합계" not in by_mark
    k1, k2 = by_mark["K1"], by_mark["K2"]
    assert (k1["origin"], k1["length_mm"], k1["quantity"]) == ("text", 2400, 6)
    assert (k2["shape"], k2["height"], k2["thickness"]) == ("", 90, "4.0")


def test_qte01_site_drawing_makes_member_list_draft(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-01·02: 현장에 도면을 올리고 처리가 끝나면 부재 목록 초안이 생긴다.

    줄마다 출처와 근거가 남고, 대응표가 있는 규격은 견적 규격이 함께 보인다.
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    # 도면 규격 하나만 기준정보에 미리 있고, 그 규격은 대응표로 얇은 규격이 된다(가상 값)
    thick = site_cad.CHANNEL
    spec = {"shape": thick.shape, "height": str(thick.height), "width": str(thick.width)}
    _post(client, "/qte/member-specs", {**spec, "spec_code": "가상-도면", "thickness": "3.0"})
    _post(client, "/qte/member-specs", {**spec, "spec_code": "가상-견적", "thickness": "2.8"})
    mapping = {"drawing_spec_code": "가상-도면", "quote_spec_code": "가상-견적"}
    _post(client, "/qte/spec-mappings", {**mapping, "customer_code": first})

    made = _add(client, site["id"], site_cad.table_dxf_bytes(), "가상_부재표.dxf")
    assert made["job_status"] == "queued" and made["member_line_count"] is None
    assert _lists(client, site["id"]) == []
    assert _work(test_engine) == 1

    (drawing,) = _drawings(client, site["id"])
    assert (drawing["job_status"], drawing["member_line_count"]) == ("succeeded", 6)
    assert (drawing["kind"], drawing["rule_version"]) == ("original", rules.MEMBER_RULE_VERSION)
    (summary,) = _lists(client, site["id"])
    assert (summary["source"], summary["status"], summary["line_count"]) == ("rule", "draft", 6)
    assert summary["edited_count"] == 0 and summary["edited_at"] is None
    draft = _list(client, summary["id"])
    lines = draft["lines"]
    expected = {(m["mark"], m["length_mm"], m["quantity"]) for m in site_cad.expected_members()}
    assert {_short(x) for x in lines} == expected
    assert {x["origin"] for x in lines} == {"table"}
    assert all(x["cad_file_id"] == drawing["cad_file_id"] for x in lines)
    assert all("가상_부재표.dxf" in x["basis"] for x in lines)
    # 대응표: 미리 있던 도면 규격의 줄만 견적 규격이 바뀐다
    mapped = [x for x in lines if x["mapping_applied"]]
    assert len(mapped) == 3
    assert {(x["spec_code"], x["quote_spec_code"]) for x in mapped} == {("가상-도면", "가상-견적")}
    assert all(x["quote_spec_code"] == x["spec_code"] for x in lines if x not in mapped)
    # 기준정보에 없던 규격 둘은 단중 없이 더해졌다
    notes = " ".join(draft["notes"])
    assert "고객 원본 도면 1개" in notes and "규격 2개를 단중 없이" in notes
    specs = client.get("/qte/member-specs").json()["items"]
    added = [s for s in specs if s["spec_code"] not in ("가상-도면", "가상-견적")]
    assert len(added) == 2 and all(s["unit_weight_kg_per_m"] is None for s in added)
    drafted = audit_rows(test_engine, "member_list.drafted")
    assert [r["after"]["line_count"] for r in drafted] == [6]
    assert len(audit_rows(test_engine, "site_drawing.added")) == 1


def test_qte02_edited_lines_are_marked_and_edited_draft_is_kept(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-02: 초안에서 고친 줄·넣은 줄이 표시된다. 손댄 초안은 그대로 두고 새 판을 만든다.

    손대지 않은 초안은 다시 만들면 그 판의 줄이 바뀐다.
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    _add(client, site["id"], site_cad.table_dxf_bytes(), "a.dxf")
    _work(test_engine)
    (summary,) = _lists(client, site["id"])
    list_id = summary["id"]
    # 손대지 않은 초안: 다시 만들면 같은 판이다
    again = _redraft(client, site["id"])
    assert again.status_code == 201 and again.json()["id"] == list_id
    lines = _list(client, list_id)["lines"]
    extra = {
        "name": "가상 추가",
        "spec_code": lines[0]["spec_code"],
        "length_mm": "1000",
        "quantity": "1",
    }
    # 첫 줄은 수량을 고치고, 둘째 줄은 빼고, 한 줄을 새로 넣는다
    body = {"lines": [_as_input(lines[0], quantity="99"), *map(_as_input, lines[2:]), extra]}
    saved = client.put(f"/qte/member-lists/{list_id}", json=body, headers=CSRF)
    assert saved.status_code == 200, saved.text
    out = saved.json()
    assert [(x["is_edited"], x["origin"]) for x in out["lines"]] == [
        (True, "table"),
        *[(False, "table")] * 4,
        (False, "manual"),
    ]
    assert out["edited_count"] == 2 and out["edited_at"] is not None
    assert out["lines"][0]["basis"] == lines[0]["basis"]
    # 같은 줄 번호를 두 번 잇거나 없는 줄 번호를 대면 거부하고 바뀌지 않는다
    for bad in (
        [_as_input(out["lines"][0]), _as_input(out["lines"][0])],
        [_as_input(out["lines"][0], from_line_no=77)],
    ):
        refused = client.put(f"/qte/member-lists/{list_id}", json={"lines": bad}, headers=CSRF)
        assert refused.status_code == 422, refused.text
    assert _list(client, list_id)["line_count"] == 6
    # 손댄 초안은 그대로 두고 새 판을 만든다
    new = _redraft(client, site["id"])
    assert new.status_code == 201 and new.json()["id"] != list_id
    assert [x["line_count"] for x in _lists(client, site["id"])] == [6, 6]
    assert _short(_list(client, list_id)["lines"][0])[2] == 99


def test_qte02_pasted_lines_and_auto_kept_counts(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-02: 붙여 넣은 줄은 출처가 "붙여넣기"로 남고, 자동 줄 가운데 그대로 남은 수를 센다.

    도면이 없어도 붙여넣기만으로 목록을 만들 수 있다. 모르는 넣는 방법은 거부한다(422).
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    _add(client, site["id"], site_cad.table_dxf_bytes(), "a.dxf")
    _work(test_engine)
    (summary,) = _lists(client, site["id"])
    assert (summary["auto_count"], summary["auto_kept_count"]) == (6, 6)
    lines = _list(client, summary["id"])["lines"]
    code = lines[0]["spec_code"]
    pasted = {"name": "가상 붙임", "spec_code": code, "length_mm": "900", "quantity": "4"}
    body = {
        "lines": [
            _as_input(lines[0], length_mm="5300"),
            *map(_as_input, lines[1:5]),  # 여섯째 줄은 뺀다
            {**pasted, "entered_by": "paste"},
            {**pasted, "name": "가상 손입력", "length_mm": "800"},
        ]
    }
    saved = client.put(f"/qte/member-lists/{summary['id']}", json=body, headers=CSRF)
    assert saved.status_code == 200, saved.text
    out = saved.json()
    assert [x["origin"] for x in out["lines"]] == [*["table"] * 5, "paste", "manual"]
    # 자동 줄 5개가 남았고 그 가운데 4개가 그대로다(하나는 고쳤고 하나는 뺐다)
    assert (out["auto_count"], out["auto_kept_count"], out["edited_count"]) == (5, 4, 3)
    # 다시 저장해도 붙여 넣은 줄의 출처는 그대로다
    again = {"lines": [_as_input(x) for x in out["lines"]]}
    kept = client.put(f"/qte/member-lists/{summary['id']}", json=again, headers=CSRF).json()
    assert [x["origin"] for x in kept["lines"]] == [*["table"] * 5, "paste", "manual"]
    wrong = {"lines": [{**pasted, "entered_by": "scan"}]}
    refused = client.put(f"/qte/member-lists/{summary['id']}", json=wrong, headers=CSRF)
    assert refused.status_code == 422
    # 도면 없는 현장: 붙여넣기만으로 만든다
    other = _site(client, first, "가상 현장 둘")
    made = _post(
        client,
        f"/qte/sites/{other['id']}/member-lists",
        {"lines": [{**pasted, "entered_by": "paste"}]},
    )
    assert made["lines"][0]["origin"] == "paste" and made["auto_count"] == 0


def test_qte01_original_drawings_win_and_later_file_replaces(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-01: 원본이 없으면 작업본으로 만들고, 원본이 오면 원본만 쓴다.

    도면이 여럿이면 날짜가 늦은 도면의 줄이 이긴다.
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    members = site_cad.DEMO_MEMBERS
    _add(client, site["id"], site_cad.piece_dxf_bytes(members[:3]), "작업본.dxf", "work_copy")
    _work(test_engine)
    (summary,) = _lists(client, site["id"])
    draft = _list(client, summary["id"])
    assert draft["line_count"] == 3 and "원본이 없어 작업본 1개" in " ".join(draft["notes"])
    assert {x["origin"] for x in draft["lines"]} == {"dimension"}
    # 원본 두 장: 뒤의 날짜 도면이 같은 규격·길이 줄의 수량을 바꾼다
    changed = (site_cad.SiteMember("G1", members[0].spec, members[0].length_mm, 7), members[4])
    first_file = site_cad.table_dxf_bytes(members[:4])
    _add(client, site["id"], first_file, "원본1.dxf", file_date="2026-04-01")
    second_file = site_cad.piece_dxf_bytes(changed)
    _add(client, site["id"], second_file, "원본2.dxf", file_date="2026-04-20")
    assert _work(test_engine) == 2
    (summary,) = _lists(client, site["id"])  # 손대지 않았으므로 같은 판을 바꾼다
    draft = _list(client, summary["id"])
    notes = " ".join(draft["notes"])
    assert "고객 원본 도면 2개" in notes and "작업본 1개는 쓰지 않았습니다" in notes
    by_name = {x["name"]: x for x in draft["lines"]}
    assert draft["line_count"] == 5
    assert (_short(by_name["G1"])[2], by_name["G1"]["origin"]) == (7, "dimension")
    assert by_name["G2"]["origin"] == "table"


def test_qte01_site_drawing_failures(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-01 실패 경로: 권한·없는 현장·잘못된 종류, 부재 줄이 없는 도면, 종류를 모르는 규격."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    site_id = site["id"]
    data = site_cad.table_dxf_bytes()
    assert _upload(client, 999999, data, "a.dxf").status_code == 404
    assert _upload(client, site_id, data, "a.dxf", "copy").status_code == 422
    assert _upload(client, site_id, b"", "a.dxf").status_code == 400
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert _upload(viewer, site_id, data, "a.dxf").status_code == 403
    assert _redraft(viewer, site_id).status_code == 403
    assert viewer.get(f"/qte/sites/{site_id}/drawings").status_code == 200
    assert make_client().get(f"/qte/sites/{site_id}/drawings").status_code == 401
    assert scalar(test_engine, "SELECT count(*) FROM site_drawings") == 0
    assert scalar(test_engine, "SELECT count(*) FROM cad_files") == 0

    # 부재 줄이 없는 도면: 처리는 되지만 초안은 생기지 않는다
    from ezdxf.filemanagement import new as new_document

    bare = new_document("R2010", setup=True)
    bare.modelspace().add_text("가상 도면", dxfattribs={"height": 100})
    _add(client, site_id, _dxf(bare), "빈.dxf")
    _work(test_engine)
    (drawing,) = _drawings(client, site_id)
    assert (drawing["job_status"], drawing["member_line_count"]) == ("succeeded", 0)
    assert _lists(client, site_id) == []
    assert _redraft(client, site_id).status_code == 409

    # 종류를 알 수 없는 규격의 줄은 빼고 알린다
    doc = site_cad.table_document(site_cad.DEMO_MEMBERS[:3])
    for y, text in ((-5000, "90x90x4.0t"), (-5300, "K2 1,200mm 2ea")):
        doc.modelspace().add_text(text, dxfattribs={"height": 100}).set_placement((0, y))
    _add(client, site_id, _dxf(doc), "섞임.dxf")
    _work(test_engine)
    (summary,) = _lists(client, site_id)
    draft = _list(client, summary["id"])
    assert draft["line_count"] == 3
    assert "알 수 없는 규격의 줄 1개" in " ".join(draft["notes"])


def _no_label(text: str) -> bool:
    return "가상" not in text and "synthetic" not in text.lower()


def test_qte01_generated_site_names_and_drawings_have_no_synthetic_word() -> None:
    """QTE-01~03: 생성기의 현장·규격·품목·파일 이름과 도면 글자에 "가상"·"synthetic"이 없다.

    2026-12-23 PM 결정: 화면에 표시하지 않는다(생성기 자료인지는 행의 data_source로 구분한다).
    검사 자체가 표시를 잡아내는지도 함께 본다(옛 머리글은 통과하지 못한다).
    """
    flow: Any = company_module(CODE, "site_flow")
    names = [
        flow.SITE_NAME,
        flow.LARGE_SITE_NAME,
        flow.QUOTE_SPEC,
        *flow.UNIT_ITEM,
        *(code for code, _, _ in flow.SPECS),
        site_cad.TABLE_FILE_NAME,
        site_cad.PIECE_FILE_NAME,
        site_cad.RATE_FILE_NAME,
    ]
    for doc in (site_cad.table_document(), site_cad.piece_document()):
        texts = [entity.dxf.text for entity in doc.modelspace().query("TEXT")]
        assert texts
        names.extend(texts)
    assert all(name.strip() and _no_label(name) for name in names)
    assert flow.SITE_NAME != flow.LARGE_SITE_NAME
    assert not _no_label("가상 현장 도면 (synthetic) - 실제 도면 아님")
    assert not _no_label("Synthetic drawing")


def test_qte01_synthetic_site_flow_reaches_a_complete_quote(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-01~03: 가상 현장 흐름(기준정보 → 현장 → 도면 2장 → 초안)이 한 벌만 만들어지고,

    그 초안을 확정하면 빠진 입력값 없이 견적이 나온다(협의 단가·일반 단가 출처가 함께 있다).
    """
    from tests.flow_helpers import ClientCaller

    flow: Any = company_module(CODE, "site_flow")
    client = admin_client(make_client, test_engine)
    _customers(client, test_engine)
    api = ClientCaller(client)
    made = flow.run(api, lambda: _work(test_engine))
    assert "부재 목록 초안 6줄" in made[0]
    assert "이미 있습니다" in flow.run(api, lambda: _work(test_engine))[0]
    (site,) = client.get("/qte/sites").json()["items"]
    (summary,) = _lists(client, site["id"])
    draft = _list(client, summary["id"])
    assert {x["origin"] for x in draft["lines"]} == {"table", "dimension"}
    assert sum(1 for x in draft["lines"] if x["mapping_applied"]) == 3
    assert not [n for n in draft["notes"] if "단중 없이" in n]
    done = client.post(f"/qte/member-lists/{summary['id']}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    body = {"quote_date": "2026-04-07", "member_list_id": summary["id"]}
    quote = _post(client, f"/qte/sites/{site['id']}/quotes", body)
    assert quote["is_complete"] is True and quote["missing_inputs"] == []
    assert {x["rate_source"] for x in quote["lines"]} == {"customer", "general"}


def test_qte01_large_drawing_limits_come_from_company_profile(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-01: 큰 도면 상한은 회사 프로필의 기본값이고, 설정값으로 따로 준 값이 이긴다.

    상한이 없는 회사는 코드 기본값 그대로다. 상한을 넘는 파일은 거부한다(413, 남는 것 없음).
    """
    from app.company import with_cad_limits

    base = get_settings()
    limits = load_profile(CODE).cad_limits
    assert limits, "이 회사 프로필에 도면 상한이 있어야 한다"
    applied = with_cad_limits(base.model_copy(update={"company": CODE}))
    for name, value in limits.items():
        assert getattr(applied, name) == value, name
    assert applied.cad_job_stale_seconds > (
        applied.cad_convert_timeout_seconds + applied.cad_extract_timeout_seconds
    )
    explicit = base.model_copy(update={"company": CODE, "cad_extract_timeout_seconds": 77})
    assert with_cad_limits(explicit).cad_extract_timeout_seconds == 77
    other = base.model_copy(update={"company": _company(False)})
    assert with_cad_limits(other) is other
    # 관리 화면에는 실제로 적용되는 값이 보인다
    client = admin_client(make_client, test_engine)
    shown = {x["name"]: x["value"] for x in client.get("/adm/system-settings").json()["limits"]}
    assert shown["추출 시간 상한"] == str(limits["cad_extract_timeout_seconds"])
    # 설정값으로 낮춘 상한을 넘는 파일은 거부한다
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    data = site_cad.table_dxf_bytes()
    with override_settings(company=CODE, cad_upload_max_file_bytes=len(data) - 1):
        assert _upload(client, site["id"], data, "큰.dxf").status_code == 413
        assert scalar(test_engine, "SELECT count(*) FROM cad_files") == 0
    with override_settings(company=CODE, cad_upload_max_file_bytes=len(data)):
        assert _add(client, site["id"], data, "큰.dxf")["job_status"] == "queued"


def test_qte01_site_drawing_closed_for_other_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01: 현장 단위 견적 구조가 없는 회사에는 현장 도면 주소가 없다(404)."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(False)):
        assert client.get("/qte/sites/1/drawings").status_code == 404
        assert _upload(client, 1, site_cad.table_dxf_bytes(), "a.dxf").status_code == 404
        assert _redraft(client, 1).status_code == 404
    assert scalar(test_engine, "SELECT count(*) FROM cad_files") == 0
