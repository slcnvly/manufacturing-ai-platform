"""이미 들어 있는 생성기 자료의 옛 표시 지우기 (ADM-04, 2026-12-23 PM 결정).

내부 구분(data_source, 번호의 V 접두어)과 감사 로그·계정은 그대로여야 한다.
"""

import hashlib
import io

import pytest
from ezdxf.filemanagement import new as new_dxf
from ezdxf.filemanagement import read as read_dxf
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import CadExtraction, CadFile, CadFileContent, Customer, Item
from simulator import eto, relabel
from tests.helpers import create_user, execute
from tests.trace_helpers import make_order, scalar


def test_adm04_clean_text_pairs_then_leftover() -> None:
    """짝은 긴 것부터 바꾸고, 짝에 없는 표시 낱말은 낱말만 지운다 (ADM-04)."""
    phrases = (*relabel.COMMON, ("가상 반응기", "반응기"))
    assert relabel.clean_text("가상 고객사 1", phrases) == eto.CUSTOMER_NAMES[0]
    assert relabel.clean_text("가상거래처 가나산업", phrases) == "가나산업"
    assert relabel.clean_text("가상 품목 브래킷", phrases) == "브래킷"
    assert relabel.clean_text("가상 반응기 1000L", phrases) == "반응기 1000L"
    answer = "문서에 없음. (가상(synthetic) 데이터 기준)"
    assert relabel.clean_text(answer, phrases) == "문서에 없음."
    # 짝에 없는 이름: 낱말만 지운다
    assert relabel.clean_text("가상 자재창고", phrases) == "자재창고"
    assert relabel.clean_text("VD-0001_가상.dxf", phrases) == "VD-0001_.dxf"
    assert relabel.clean_text("가상", phrases) == relabel.ONLY_MARK
    # 표시가 없는 글자는 빈칸 하나도 건드리지 않는다
    assert relabel.clean_text("  두 칸  띄운 글자 ", phrases) == "  두 칸  띄운 글자 "
    for sample in ("가상 고객사 3", "Synthetic 견적", "(가상) 설비", "가상_자료.xlsx"):
        assert relabel.MARK.search(relabel.clean_text(sample, phrases)) is None, sample


def test_adm04_relabel_changes_names_and_keeps_internal_marks(test_engine: Engine) -> None:
    """글자 열·JSON 열의 표시만 지우고 data_source·번호·감사 로그·계정은 그대로 둔다 (ADM-04)."""
    order_id = make_order(test_engine, "VSO-T-0001", remarks="가상 데이터(생성기)")
    with Session(test_engine) as db, db.begin():
        db.add(
            Customer(customer_code="VC-01", customer_name="가상 고객사 1", data_source="synthetic")
        )
        db.add(
            Item(
                item_code="ITM-0003",
                item_name="가상 품목 브래킷",
                default_unit="EA",
                data_source="synthetic",
            )
        )
    execute(
        test_engine,
        "INSERT INTO audit_logs (action, target_type, target_id, after, request_id)"
        " VALUES ('test.made', 'customer', '1', '{\"name\": \"가상 고객사 1\"}'::jsonb, 'r1')",
    )
    with Session(test_engine) as db:
        before = relabel.relabel(db, test_engine, relabel.COMMON, apply=False)
    assert before["customers"] == {"found": 2, "left": 2}
    assert before["items"]["found"] == 1 and before["production_orders"]["found"] == 1
    assert "audit_logs" not in before and "users" not in before
    # check는 아무것도 고치지 않는다
    old = "SELECT count(*) FROM customers WHERE customer_name LIKE '가상%'"
    assert scalar(test_engine, old) == 2

    with Session(test_engine) as db, db.begin():
        done = relabel.relabel(db, test_engine, relabel.COMMON, apply=True)
    assert all(table["left"] == 0 for table in done.values()), done
    names = scalar(
        test_engine, "SELECT string_agg(customer_name, '|' ORDER BY customer_code) FROM customers"
    )
    assert names == f"{eto.CUSTOMER_NAMES[0]}|고객사 T1"
    assert scalar(test_engine, "SELECT item_name FROM items") == "브래킷"
    row = scalar(
        test_engine,
        "SELECT order_no || '/' || data_source || '/' || product_name || '/'"
        " || coalesce(remarks, '') FROM production_orders WHERE id = :id",
        id=order_id,
    )
    assert row == "VSO-T-0001/synthetic/탱크/"
    # 내부 구분과 지난 기록은 그대로다
    kept = "SELECT count(*) FROM customers WHERE data_source = 'synthetic'"
    assert scalar(test_engine, kept) == 2
    assert scalar(test_engine, "SELECT after->>'name' FROM audit_logs") == "가상 고객사 1"
    with Session(test_engine) as db:
        assert relabel.relabel(db, test_engine, relabel.COMMON, apply=False) == {}


def test_adm04_relabel_refuses_real_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """실패 경로: 실제 데이터 환경에서는 돌지 않는다 (ADM-04)."""
    real = get_settings().model_copy(update={"data_kind": "real"})
    monkeypatch.setattr("app.config.get_settings", lambda: real)
    assert relabel.main(["apply"]) == 2
    assert "가상 데이터 환경에서만" in capsys.readouterr().err


def test_adm04_relabel_refuses_to_run_without_hangul_font(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """실패 경로: 한글 글꼴이 없는 곳(도면 처리 컨테이너가 아닌 곳)에서는 돌지 않는다 (ADM-04)."""
    execute(
        test_engine,
        "INSERT INTO customers (customer_code, customer_name, data_source)"
        " VALUES ('VC-1', '가상 고객사 1', 'synthetic')",
    )
    monkeypatch.setattr(relabel, "hangul_font_available", lambda: False)
    for command in ("check", "apply"):
        assert relabel.main([command]) == 2
        assert "cad-worker" in capsys.readouterr().err
    # 아무것도 고치지 않았다
    assert scalar(test_engine, "SELECT customer_name FROM customers") == "가상 고객사 1"


def test_adm04_relabel_runs_where_hangul_font_exists(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """글꼴이 있는 곳에서는 돈다 (ADM-04)."""
    monkeypatch.setattr(relabel, "hangul_font_available", lambda: True)
    monkeypatch.setattr("app.db.get_engine", lambda: test_engine)
    assert relabel.main(["check"]) == 0
    assert '"command": "check"' in capsys.readouterr().out


def test_adm04_company_phrases_missing_module_is_empty() -> None:
    """회사 폴더에 짝 모듈이 없으면 공통 짝만 쓴다 (ADM-04)."""
    assert relabel.company_phrases("no_such_company") == ()


def test_adm04_json_values_cleaned_but_internal_keys_kept() -> None:
    """JSON 안의 글자도 고치되, 내부 구분 값이 든 키는 그대로 둔다 (ADM-04)."""
    value = {"name": "가상 고객사 2", "data_source": "synthetic", "rows": [{"note": "가상 값"}]}
    cleaned = relabel._clean_json(value, relabel.COMMON)
    assert cleaned == {
        "name": eto.CUSTOMER_NAMES[1],
        "data_source": "synthetic",
        "rows": [{"note": relabel.ONLY_MARK}],
    }
    assert relabel._marked(value) and not relabel._marked(cleaned)


OLD_TITLE = "가상 도면(synthetic) - 시험"


def _dxf(title: str, circles: int = 2) -> bytes:
    """글자 하나와 원 몇 개가 든 작은 DXF."""
    doc = new_dxf("R2010")
    msp = doc.modelspace()
    for n in range(circles):
        msp.add_circle((n * 10, 0), radius=5)
    msp.add_text(title, dxfattribs={"height": 5})
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _add_drawing(
    engine: Engine, user_id: int, name: str, raw: bytes, file_format: str = "dxf"
) -> int:
    with Session(engine) as db, db.begin():
        file = CadFile(
            file_name=name,
            file_size=len(raw),
            file_sha256=hashlib.sha256(raw).hexdigest(),
            file_format=file_format,
            data_source="synthetic",
            uploaded_by=user_id,
        )
        db.add(file)
        db.flush()
        db.add(CadFileContent(file_id=file.id, content=raw))
        return file.id


def _drawing(engine: Engine, file_id: int) -> tuple[CadFile, bytes]:
    with Session(engine) as db:
        file = db.get_one(CadFile, file_id)
        raw = bytes(db.get_one(CadFileContent, file_id).content)
        db.expunge(file)
        return file, raw


def test_adm04_relabel_drawings_rewrites_text_inside_generated_dxf(test_engine: Engine) -> None:
    """생성기 도면 원본 안의 글자만 새 글자로 바뀌고 도형 수·크기·해시가 맞는다 (ADM-04, QTE-01)."""
    user_id = create_user(test_engine, "relabel_admin", role="admin")
    first = _add_drawing(test_engine, user_id, "VD-1.dxf", _dxf(OLD_TITLE))
    piece = _add_drawing(test_engine, user_id, "piece.dxf", _dxf(OLD_TITLE, circles=3))
    clean = _add_drawing(test_engine, user_id, "VD-2.dxf", _dxf("NOTE", circles=4))
    _, clean_before = _drawing(test_engine, clean)
    phrases = ((OLD_TITLE, "NOTE : ALL DIMENSIONS IN MM"),)
    by_file = {"piece.dxf": ((OLD_TITLE, "PIECE LIST"),)}

    with Session(test_engine) as db, db.begin():
        assert relabel.relabel_drawings(db, phrases, by_file, apply=False) == {
            "found": 2,
            "left": 2,
        }
    assert OLD_TITLE.encode() in _drawing(test_engine, first)[1]  # check는 고치지 않는다

    with Session(test_engine) as db, db.begin():
        assert relabel.relabel_drawings(db, phrases, by_file, apply=True) == {
            "found": 2,
            "left": 0,
        }
    file, raw = _drawing(test_engine, first)
    text = raw.decode("utf-8")
    assert relabel.MARK.search(text) is None
    assert "NOTE : ALL DIMENSIONS IN MM" in text
    assert file.file_size == len(raw)
    assert file.file_sha256 == hashlib.sha256(raw).hexdigest()
    assert file.data_source == "synthetic"  # 내부 구분은 그대로
    assert len(read_dxf(io.StringIO(text)).modelspace()) == 3  # 원 2 + 글자 1
    # 파일마다 다른 글자(회사 모듈의 DRAWING_PHRASES)가 먼저 쓰인다
    assert "PIECE LIST" in _drawing(test_engine, piece)[1].decode("utf-8")
    # 표시가 없던 도면은 그대로다
    assert _drawing(test_engine, clean)[1] == clean_before
    with Session(test_engine) as db, db.begin():
        assert relabel.relabel_drawings(db, phrases, by_file, apply=True) == {
            "found": 0,
            "left": 0,
        }


def test_adm04_relabel_drawings_leaves_what_it_cannot_fix(test_engine: Engine) -> None:
    """글자로 읽히지 않는 도면과 DXF로 읽히지 않는 본문은 고치지 않고 left로 센다 (ADM-04)."""
    user_id = create_user(test_engine, "relabel_admin2", role="admin")
    binary = b"%PDF-1.4\n\xff\xfe SYNTHETIC DRAWING \xff"
    broken = "0\nSECTION\n가상 도면\n".encode()
    pdf = _add_drawing(test_engine, user_id, "VD-3.pdf", binary, "pdf")
    bad = _add_drawing(test_engine, user_id, "VD-4.dxf", broken)

    with Session(test_engine) as db, db.begin():
        assert relabel.relabel_drawings(db, (), {}, apply=True) == {"found": 2, "left": 2}
    assert _drawing(test_engine, pdf)[1] == binary
    assert _drawing(test_engine, bad)[1] == broken


def _add_preview(engine: Engine, file_id: int, svg: str) -> None:
    with Session(engine) as db, db.begin():
        db.add(
            CadExtraction(
                file_id=file_id,
                entity_counts={},
                text_count=1,
                dimension_count=0,
                layer_count=1,
                warnings=["그대로"],
                preview_svg=svg,
            )
        )


def _extraction(engine: Engine, file_id: int) -> CadExtraction:
    with Session(engine) as db:
        row = db.get_one(CadExtraction, file_id)
        db.expunge(row)
        return row


def test_adm04_redraw_previews_replaces_old_picture_only(test_engine: Engine) -> None:
    """원본을 고친 뒤 미리보기 그림만 다시 그린다. 읽은 값 쪽 열은 그대로다 (ADM-04, QTE-01)."""
    settings = get_settings()
    user_id = create_user(test_engine, "relabel_admin3", role="admin")
    file_id = _add_drawing(test_engine, user_id, "VD-5.dxf", _dxf(OLD_TITLE))
    _add_preview(test_engine, file_id, "<svg>옛 그림</svg>")

    with Session(test_engine) as db, db.begin():
        assert relabel.redraw_previews(db, settings, apply=False) == {"found": 1, "left": 1}
    assert _extraction(test_engine, file_id).preview_svg == "<svg>옛 그림</svg>"

    with Session(test_engine) as db, db.begin():
        relabel.relabel_drawings(db, ((OLD_TITLE, "NOTE"),), {}, apply=True)
        assert relabel.redraw_previews(db, settings, apply=True) == {"found": 1, "left": 0}
    row = _extraction(test_engine, file_id)
    assert row.preview_svg is not None and "<svg" in row.preview_svg
    assert row.preview_svg != "<svg>옛 그림</svg>"
    assert row.preview_bytes == len(row.preview_svg.encode("utf-8"))
    assert row.warnings == ["그대로"] and row.text_count == 1
    # 같은 원본은 같은 그림이 된다: 다시 세면 0이다
    with Session(test_engine) as db, db.begin():
        assert relabel.redraw_previews(db, settings, apply=False) == {"found": 0, "left": 0}


def test_adm04_redraw_previews_counts_drawings_it_cannot_draw(test_engine: Engine) -> None:
    """그릴 수 없는 원본은 그림을 그대로 두고 left로 센다 (ADM-04)."""
    user_id = create_user(test_engine, "relabel_admin4", role="admin")
    file_id = _add_drawing(test_engine, user_id, "VD-6.dxf", b"0\nSECTION\nbroken\n")
    _add_preview(test_engine, file_id, "<svg>옛 그림</svg>")
    with Session(test_engine) as db, db.begin():
        assert relabel.redraw_previews(db, get_settings(), apply=True) == {"found": 1, "left": 1}
    assert _extraction(test_engine, file_id).preview_svg == "<svg>옛 그림</svg>"


def test_adm04_company_drawing_phrases_missing_module_is_empty() -> None:
    """회사 폴더에 모듈이 없으면 도면별 짝은 비어 있다 (ADM-04)."""
    assert relabel.company_drawing_phrases("no_such_company") == {}
