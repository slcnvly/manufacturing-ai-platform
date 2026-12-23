"""생성기 도면 원본 안의 옛 머리글 고치기 — 이 회사의 짝 (ADM-04, QTE-01, 2026-12-23)."""

from simulator import relabel
from simulator.onetouch import site_cad
from simulator.onetouch.relabel import _OLD_TITLE

PHRASES = (*relabel.COMMON, *relabel.company_phrases("onetouch"))
BY_FILE = relabel.company_drawing_phrases("onetouch")


def _old(now: str, title: str) -> str:
    """지금 생성기가 만든 도면에서 머리글만 옛 글자로 되돌린 본문(예전에 올린 파일의 모양)."""
    assert title in now
    return now.replace(title, _OLD_TITLE)


def test_adm04_old_drawings_become_what_generator_writes_now() -> None:
    """부재표·단품도의 옛 머리글이 지금의 머리글로 바뀌고 나머지는 그대로다 (ADM-04, QTE-01)."""
    for raw, title, name in (
        (site_cad.table_dxf_bytes(), site_cad.TABLE_TITLE, site_cad.TABLE_FILE_NAME),
        (site_cad.piece_dxf_bytes(), site_cad.PIECE_TITLE, site_cad.PIECE_FILE_NAME),
    ):
        now = raw.decode("utf-8")
        old = _old(now, title)
        assert relabel.MARK.search(old) is not None
        fixed = relabel.clean_drawing_text(old, (*BY_FILE.get(name, ()), *PHRASES))
        # 머리글 말고는 한 글자도 달라지지 않는다(도형·치수 그대로)
        assert fixed == now
        assert relabel.MARK.search(fixed) is None


def test_adm04_piece_drawing_needs_its_own_pair() -> None:
    """파일별 짝이 없으면 단품도에 부재표 머리글이 들어간다 — 그래서 파일별 짝을 둔다 (ADM-04)."""
    now = site_cad.piece_dxf_bytes().decode("utf-8")
    without = relabel.clean_drawing_text(_old(now, site_cad.PIECE_TITLE), PHRASES)
    assert without != now
    assert site_cad.PIECE_TITLE not in without
    assert site_cad.PIECE_FILE_NAME in BY_FILE
    assert site_cad.TABLE_FILE_NAME not in BY_FILE
