"""도면을 그릴 때 쓰는 글꼴(QTE-01, QTE-02).

도면이 가리키는 글꼴(SHX 등)은 서버에 없다. 그대로 그리면 한글이 □로 나오므로, 그림(Vision용 PNG,
SVG 미리보기)을 그릴 때는 글꼴을 나눔고딕 하나로 바꾼다(글자 모양은 원본과 다를 수 있다).
나눔고딕은 도면 처리 이미지(cad-worker)에만 들어 있다(backend/Dockerfile.cad, Dockerfile.prod).
"""

from typing import Any

HANGUL_FONT = "NanumGothic.ttf"


def hangul_font_available() -> bool:
    """이 실행 환경에 한글 글꼴이 있는가(도면 처리 이미지에서만 참)."""
    from ezdxf.fonts import fonts

    return bool(fonts.font_manager.has_font(HANGUL_FONT))


def use_hangul_font() -> None:
    """이 프로세스에서 ezdxf가 그리는 모든 글자를 나눔고딕으로 그리게 한다(한 번만 바꾼다)."""
    from ezdxf.fonts import fonts

    if getattr(fonts.make_font, "hangul_font", False):
        return
    original = fonts.make_font

    def make_font(font_name: str, cap_height: float, width_factor: float = 1.0) -> Any:
        return original(HANGUL_FONT, cap_height, width_factor)

    make_font.hangul_font = True  # type: ignore[attr-defined]
    fonts.make_font = make_font
