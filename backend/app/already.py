"""이미 있는 것을 또 만들려고 할 때의 응답 (QTE-03, PRC-01).

같은 자료의 견적, 같은 수주의 작업지시가 실수로 두 번 생기지 않게, 새로 만들기 전에 사람에게 묻는다.
서버는 409와 함께 이미 있는 것의 번호를 주고, 화면은 "이어서 하기"와 "새로 만들기"를 보인다.
새로 만들기를 고르면 화면이 again=true를 보낸다.
"""

from fastapi import Request
from fastapi.responses import JSONResponse

ALREADY_EXISTS_CODE = "already_exists"


class AlreadyExists(Exception):
    def __init__(self, detail: str, existing_id: int, label: str) -> None:
        super().__init__(detail)
        self.detail = detail
        self.existing_id = existing_id
        self.label = label


async def already_exists_response(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AlreadyExists)
    return JSONResponse(
        status_code=409,
        content={
            "detail": exc.detail,
            "code": ALREADY_EXISTS_CODE,
            "existing": {"id": exc.existing_id, "label": exc.label},
        },
    )
