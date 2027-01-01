"""Autodesk로 도면(DWG·DXF)을 읽어 지금 방식과 견주기 (QTE-01, QTE-02).

Autodesk Platform Services(APS)의 Automation API(AutoCAD)가 원본을 열어 DXF로 내보내고, 그 DXF에
지금과 같은 추출 규칙(app/cad_extract.py + 회사 도면 정의)을 적용한다. 그래서 달라지는 것은
"도면을 누가 읽는가"뿐이다. 결과는 cad_autodesk_runs에만 남기고, 지금 읽은 값·검토 결과·BOM은
바꾸지 않는다.

- 보내도 되는 도면은 여기서 막는다(설정으로 풀 수 없다): 실제 자료 환경은 회사 프로필이 허락한
  회사만(autodesk_real_drawings), 가상 환경은 생성기가 만든 도면만(blocked_drawing).
- 외부로 나가는 것: 도면 원본 하나. 이름은 뜻 없는 글자로 바꿔 보낸다(파일 이름을 보내지 않는다).
- 처리가 끝나면(실패해도) Autodesk 저장소의 도면과 결과를 바로 지운다. 저장소 자체도 24시간이 지나면
  스스로 지우는 종류(transient)로 만든다.
- 무료 한도: 이번 달 처리 시간이 한도의 일정 비율(APS_STOP_PERCENT)에 닿기 전에 스스로 멈춘다.
  시작할 때 상한 시간을 미리 잡아 두므로, 끊기거나 시간을 못 받은 실행도 쓴 것으로 센다.
- 키는 cad-worker에만 있다. 로그와 DB에는 사유 코드만 남긴다(응답 원문·주소를 남기지 않는다).
"""

import base64
import hashlib
import json
import logging
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.cad_processing import JobFailed, _extract_error, extract
from app.company import drawing_spec, profile_for, with_cad_limits
from app.config import Settings
from app.models import CadAutodeskRun, CadFile, CadFileContent

logger = logging.getLogger(__name__)

API = "https://developer.api.autodesk.com"
DA = f"{API}/da/us-east/v3"
SCOPES = "code:all bucket:create data:read data:write data:create"
ENGINE = "Autodesk.AutoCAD+24_3"
# 원본 형식 → 작업 이름. AutoCAD는 입력 파일의 확장자로 여는 법을 정하므로 형식마다 따로 둔다
ACTIVITIES = {"dwg": "MesDwgToDxf", "dxf": "MesDxfToDxf"}
# 생성기(ezdxf)가 만든 도면에만 있는 표시. CAD 프로그램이 저장한 도면에는 없다
DEMO_MARK = b"EZDXF_META"
ALIAS = "prod"
# AutoCAD 명령줄: 대화 상자를 끄고 DXF(2018 형식, 소수 16자리)로 내보낸다
SCRIPT = "FILEDIA\n0\n_.DXFOUT\nresult.dxf\n_V\n2018\n16\n"
RESULT_NAME = "result.dxf"
DONE = "success"
WAITING = ("pending", "inprogress")
POLL_SECONDS = 3.0
# 대기열에서 기다리는 시간의 상한(처리 시간과 따로 센다. 한도를 쓰지 않는다)
QUEUE_WAIT_SECONDS = 600
URL_MINUTES = 60
READ_CHUNK = 1024 * 1024


class ApsError(Exception):
    """실패 사유 코드만 담는다(응답 원문·주소를 담지 않는다)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Transport(Protocol):
    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]: ...

    def download(self, url: str, target: Path, max_bytes: int) -> int: ...


class HttpTransport:
    """표준 라이브러리 HTTPS 전송. https가 아닌 주소는 부르지 않는다."""

    def __init__(self, timeout: float = 60.0) -> None:
        self._timeout = timeout

    def _open(self, request: urllib.request.Request) -> Any:
        if not request.full_url.startswith("https://"):
            raise ApsError("bad_url")
        return urllib.request.urlopen(request, timeout=self._timeout)  # noqa: S310 (https만)

    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)  # noqa: S310
        try:
            with self._open(request) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.read()
        except (OSError, urllib.error.URLError):
            raise ApsError("connect") from None

    def download(self, url: str, target: Path, max_bytes: int) -> int:
        total = 0
        try:
            with self._open(urllib.request.Request(url)) as response, target.open("wb") as out:  # noqa: S310
                while chunk := response.read(READ_CHUNK):
                    total += len(chunk)
                    if total > max_bytes:
                        raise ApsError("result_too_large")
                    out.write(chunk)
        except (OSError, urllib.error.URLError):
            raise ApsError("download") from None
        return total


@dataclass(frozen=True)
class WorkItem:
    status: str
    # Autodesk가 세는 처리 시간(내려받기 시작 ~ 올리기 끝). 모르면 None
    seconds: Decimal | None


def _time(value: Any) -> datetime | None:
    try:
        # 소수점 아래 7자리(100나노초)로 온다. 마이크로초까지만 읽는다
        head, _, fraction = str(value).removesuffix("Z").partition(".")
        parsed = datetime.fromisoformat(f"{head}.{fraction[:6].ljust(6, '0')}")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)


def processing_seconds(stats: Any) -> Decimal | None:
    stats = stats if isinstance(stats, dict) else {}
    start = _time(stats.get("timeDownloadStarted"))
    end = _time(stats.get("timeUploadEnded")) or _time(stats.get("timeFinished"))
    if start is None or end is None or end < start:
        return None
    return Decimal((end - start) // timedelta(milliseconds=1)) / 1000


class ApsClient:
    """APS 호출 모음. 키는 생성자에서만 받고 저장·출력하지 않는다."""

    def __init__(self, client_id: str, client_secret: str, transport: Transport) -> None:
        self._id = client_id
        self._basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
        self._transport = transport
        self._token = ""
        self._token_until = 0.0
        digest = hashlib.sha256(client_id.encode()).hexdigest()[:16]
        self.bucket = f"cad_compare_{digest}"

    def activity_id(self, file_format: str) -> str:
        return f"{self._id}.{ACTIVITIES[file_format]}+{ALIAS}"

    def _bearer(self) -> str:
        if time.monotonic() >= self._token_until:
            form = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": SCOPES})
            status, raw = self._transport.request(
                "POST",
                f"{API}/authentication/v2/token",
                {
                    "Authorization": f"Basic {self._basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                form.encode("ascii"),
            )
            if status in (400, 401, 403):
                raise ApsError("auth")
            body = self._json(status, raw, "auth")
            self._token = str(body.get("access_token", ""))
            if not self._token:
                raise ApsError("auth")
            self._token_until = time.monotonic() + max(0, int(body.get("expires_in", 0)) - 120)
        return self._token

    @staticmethod
    def _json(status: int, raw: bytes, step: str) -> dict[str, Any]:
        if status == 429:
            raise ApsError("rate_limited")
        if not 200 <= status < 300:
            raise ApsError(f"{step}_{status}")
        if not raw.strip():
            return {}
        try:
            body = json.loads(raw)
        except ValueError:
            raise ApsError(f"{step}_bad_json") from None
        return body if isinstance(body, dict) else {}

    def _call(
        self,
        method: str,
        url: str,
        step: str,
        body: dict[str, Any] | None = None,
        accept: tuple[int, ...] = (),
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        sent = {"Authorization": f"Bearer {self._bearer()}", **(headers or {})}
        data = None
        if body is not None:
            sent["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        status, raw = self._transport.request(method, url, sent, data)
        return {} if status in accept else self._json(status, raw, step)

    def _object(self, key: str, tail: str = "") -> str:
        return f"{API}/oss/v2/buckets/{self.bucket}/objects/{urllib.parse.quote(key)}{tail}"

    # ---- 준비(한 번)

    def setup(self, monthly_hours: int) -> None:
        """저장소, 작업 정의, 월 처리 시간 상한을 만든다. 이미 있으면(409) 그대로 쓴다."""
        self._call(
            "POST",
            f"{API}/oss/v2/buckets",
            "bucket",
            {"bucketKey": self.bucket, "policyKey": "transient"},
            accept=(409,),
        )
        for file_format, name in ACTIVITIES.items():
            self._setup_activity(file_format, name)
        # Autodesk 쪽에도 상한을 걸어 둔다(다른 DB에서 돌린 몫까지 합쳐 막힌다)
        self._call(
            "PUT",
            f"{DA}/servicelimits/me",
            "servicelimit",
            {"frontendLimits": {"limitMonthlyProcessingTimeInHours": monthly_hours}},
        )

    def _setup_activity(self, file_format: str, name: str) -> None:
        self._call(
            "POST",
            f"{DA}/activities",
            "activity",
            {
                "id": name,
                "engine": ENGINE,
                "commandLine": [
                    '$(engine.path)\\accoreconsole.exe /i "$(args[HostDwg].path)" '
                    '/s "$(settings[script].path)"'
                ],
                "parameters": {
                    "HostDwg": {
                        "verb": "get",
                        "required": True,
                        "localName": f"input.{file_format}",
                    },
                    "Result": {"verb": "put", "required": True, "localName": RESULT_NAME},
                },
                "settings": {"script": {"value": SCRIPT}},
            },
            accept=(409,),
        )
        self._call(
            "POST",
            f"{DA}/activities/{name}/aliases",
            "alias",
            {"id": ALIAS, "version": 1},
            accept=(409,),
        )

    # ---- 도면마다

    def upload(self, key: str, content: bytes) -> None:
        url, upload_key = self._upload_url(key)
        status, _ = self._transport.request("PUT", url, {}, content)
        if status != 200:
            raise ApsError(f"upload_{status}")
        self._complete(key, upload_key)

    def _upload_url(self, key: str) -> tuple[str, str]:
        body = self._call(
            "GET",
            self._object(key, f"/signeds3upload?minutesExpiration={URL_MINUTES}"),
            "upload_url",
        )
        urls = body.get("urls")
        if not isinstance(urls, list) or not urls or not body.get("uploadKey"):
            raise ApsError("upload_url_bad_json")
        return str(urls[0]), str(body["uploadKey"])

    def _complete(self, key: str, upload_key: str) -> None:
        self._call(
            "POST", self._object(key, "/signeds3upload"), "complete", {"uploadKey": upload_key}
        )

    def _download_url(self, key: str) -> str:
        body = self._call(
            "GET",
            self._object(key, f"/signeds3download?minutesExpiration={URL_MINUTES}"),
            "download_url",
        )
        if body.get("status") != "complete" or not body.get("url"):
            raise ApsError("download_url_not_ready")
        return str(body["url"])

    def start(
        self, file_format: str, source_key: str, result_key: str, limit_seconds: int
    ) -> tuple[str, str]:
        """작업을 건다. (작업 번호, 결과 올리기 열쇠)를 돌려준다."""
        result_url, upload_key = self._upload_url(result_key)
        body = self._call(
            "POST",
            f"{DA}/workitems",
            "workitem",
            {
                "activityId": self.activity_id(file_format),
                "limitProcessingTimeSec": limit_seconds,
                "arguments": {
                    "HostDwg": {"url": self._download_url(source_key), "verb": "get"},
                    "Result": {"url": result_url, "verb": "put"},
                },
            },
        )
        if not body.get("id"):
            raise ApsError("workitem_bad_json")
        return str(body["id"]), upload_key

    def workitem(self, item_id: str) -> WorkItem:
        body = self._call("GET", f"{DA}/workitems/{urllib.parse.quote(item_id)}", "status")
        return WorkItem(str(body.get("status", "")), processing_seconds(body.get("stats")))

    def cancel(self, item_id: str) -> None:
        self._call(
            "DELETE", f"{DA}/workitems/{urllib.parse.quote(item_id)}", "cancel", accept=(404,)
        )

    def fetch(self, key: str, upload_key: str, target: Path, max_bytes: int) -> None:
        self._complete(key, upload_key)
        self._transport.download(self._download_url(key), target, max_bytes)

    def delete(self, key: str) -> None:
        self._call("DELETE", self._object(key), "delete", accept=(404,))


# ---------------------------------------------------------------- 설정과 한도


def availability(settings: Settings) -> str | None:
    """Autodesk를 부를 수 없는 사유 코드. 부를 수 있으면 None."""
    if not profile_for(settings).autodesk_compare:
        return "not_offered"
    if settings.data_kind != "synthetic" and not profile_for(settings).autodesk_real_drawings:
        return "real_not_approved"
    if not settings.aps_enabled:
        return "disabled"
    if not (settings.aps_client_id.strip() and settings.aps_client_secret.get_secret_value()):
        return "no_key"
    if settings.data_kind not in settings.aps_allowed_environment_set:
        return "environment"
    spec = drawing_spec(settings)
    # 읽는 항목이 없어도 규칙 모듈이 부재 줄을 뽑는 회사가 있다
    if not spec.features and not spec.rules_module:
        return "no_definition"
    return None


def blocked_drawing(settings: Settings, content: bytes) -> str | None:
    """이 도면을 보낼 수 없는 사유 코드. 가상 환경에서는 생성기가 만든 도면만 보낸다.

    가상 환경(시연 서버)에 누가 실제 도면을 올려도 밖으로 나가지 않게 한다.
    """
    if settings.data_kind == "synthetic" and DEMO_MARK not in content:
        return "not_demo_drawing"
    return None


def default_client(settings: Settings) -> ApsClient | None:
    if availability(settings) is not None:
        return None
    secret = settings.aps_client_secret.get_secret_value()
    return ApsClient(settings.aps_client_id.strip(), secret, HttpTransport())


def month_start(now: datetime) -> datetime:
    """이번 달의 처음(UTC). 어느 시간대로 달을 나누는지는 공식 문서에 없다 [가정]."""
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def used_seconds(db: Session, now: datetime) -> Decimal:
    total = db.scalar(
        select(func.sum(CadAutodeskRun.processing_seconds)).where(
            CadAutodeskRun.started_at >= month_start(now)
        )
    )
    return Decimal(total or 0)


def stop_seconds(settings: Settings) -> Decimal:
    """이번 달에 쓸 수 있는 처리 시간(초) = 무료 한도 × 멈춤 비율."""
    return settings.aps_free_hours_per_month * 3600 * settings.aps_stop_percent / 100


def quota_left(db: Session, settings: Settings, now: datetime) -> bool:
    """한 건을 더 돌려도(상한 시간을 다 써도) 멈춤 선을 넘지 않는가."""
    return used_seconds(db, now) + settings.aps_timeout_seconds <= stop_seconds(settings)


# ---------------------------------------------------------------- 실행


def object_keys(settings: Settings, run: CadAutodeskRun) -> tuple[str, str]:
    """저장소에 올릴 (도면, 결과)의 이름. 같은 키를 쓰는 다른 서버의 실행과 겹치지 않는다.

    실행 번호는 DB마다 1부터 시작하므로 회사·환경·만든 시각을 함께 섞는다(내용은 드러나지 않는다).
    """
    made = run.created_at.astimezone(UTC).isoformat(timespec="microseconds")
    seed = f"{settings.company}|{settings.data_kind}|{run.id}|{made}"
    name = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    return f"{name}-source", f"{name}-result"


def _delete_objects(client: ApsClient, settings: Settings, run: CadAutodeskRun) -> bool:
    """도면과 결과를 지운다. 둘 다 지웠으면 True(없던 것도 지운 것으로 본다)."""
    done = True
    for key in object_keys(settings, run):
        for attempt in range(3):
            try:
                client.delete(key)
                break
            except ApsError as exc:
                if attempt == 2:
                    logger.error("autodesk object delete failed: %s", exc.reason)
                    done = False
    return done


def _wait(
    client: ApsClient, item_id: str, limit_seconds: int, sleep: Callable[[float], None]
) -> WorkItem:
    started = time.monotonic()
    waited = Decimal(0)
    while True:
        item = client.workitem(item_id)
        if item.status not in WAITING:
            return item
        waited += Decimal(str(POLL_SECONDS))
        elapsed = max(Decimal(str(time.monotonic() - started)), waited)
        if elapsed > QUEUE_WAIT_SECONDS + limit_seconds:
            client.cancel(item_id)
            raise ApsError("timeout")
        sleep(POLL_SECONDS)


@dataclass(frozen=True)
class ReadValues:
    features: dict[str, Any]
    # 부재 줄을 뽑지 않는 회사는 둘 다 None
    member_lines: list[Any] | None
    member_rule_version: str | None


def _read_result(settings: Settings, dxf: Path, work: Path, file_name: str) -> ReadValues:
    """Autodesk가 바꾼 DXF에 지금 방식과 같은 추출 프로그램·같은 회사 규칙을 적용한다."""
    out_dir = work / "out"
    out_dir.mkdir()
    step = extract(settings, dxf, out_dir, file_name)
    error = _extract_error(settings, step, "dwg")
    if error is not None:
        raise ApsError(f"extract_{error.code}"[:64])
    result = json.loads((out_dir / "result.json").read_text("utf-8"))
    features = result.get("features", {})
    return ReadValues(
        features={
            definition.name: {
                "value_text": (features.get(definition.name) or {}).get("value_text"),
                "value_number": (features.get(definition.name) or {}).get("value_number"),
            }
            for definition in drawing_spec(settings).features
        },
        member_lines=result.get("member_lines"),
        member_rule_version=result.get("member_rule_version"),
    )


def execute(
    db: Session,
    settings: Settings,
    client: ApsClient,
    run: CadAutodeskRun,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """대기 중이던 실행 하나를 끝까지 돌린다(상태는 running이어야 한다). commit까지 한다."""
    settings = with_cad_limits(settings)
    row = db.execute(
        select(CadFile.file_name, CadFile.file_format, CadFileContent.content)
        .join(CadFileContent, CadFileContent.file_id == CadFile.id)
        .where(CadFile.id == run.file_id)
    ).one()
    file_name, file_format, content = row
    started = time.monotonic()
    source_key, result_key = object_keys(settings, run)
    status, reason = "ok", None
    values: ReadValues | None = None
    # 작업을 걸기 전에 실패하면 처리 시간을 쓰지 않은 것이다
    submitted = False
    # 저장소에 손대기 전에 막은 도면은 지울 것도 없다(Autodesk를 부르지 않는다)
    touched = False
    try:
        try:
            if file_format not in ACTIVITIES:
                raise ApsError("format")
            if (blocked := blocked_drawing(settings, content)) is not None:
                raise ApsError(blocked)
            touched = True
            client.upload(source_key, content)
            submitted = True
            item_id, upload_key = client.start(
                file_format, source_key, result_key, settings.aps_timeout_seconds
            )
            item = _wait(client, item_id, settings.aps_timeout_seconds, sleep)
            if item.seconds is not None:
                run.processing_seconds = item.seconds
            if item.status != DONE:
                raise ApsError(f"job_{item.status}"[:64])
            with tempfile.TemporaryDirectory(prefix="aps-") as folder:
                work = Path(folder)
                dxf = work / RESULT_NAME
                client.fetch(result_key, upload_key, dxf, settings.aps_result_max_bytes)
                run.uploads_deleted = _delete_objects(client, settings, run)
                values = _read_result(settings, dxf, work, file_name)
        finally:
            if not run.uploads_deleted:
                run.uploads_deleted = not touched or _delete_objects(client, settings, run)
    except (ApsError, JobFailed) as exc:
        status, reason = "error", exc.reason if isinstance(exc, ApsError) else exc.code
    except Exception as exc:
        status, reason = "error", f"internal_{type(exc).__name__}"[:64]
    if not submitted:
        run.processing_seconds = Decimal(0)
    run.status, run.reason = status, reason
    if values is not None:
        run.features = values.features
        run.member_lines = values.member_lines
        run.member_rule_version = values.member_rule_version
    run.duration_ms = int((time.monotonic() - started) * 1000)
    run.finished_at = datetime.now(UTC)
    db.commit()
    if status == "error":
        logger.warning("autodesk run %s failed: %s", run.id, reason)


def recover_stale(db: Session, settings: Settings, client: ApsClient, now: datetime) -> int:
    """worker가 죽어 끝나지 않은 실행을 실패로 돌리고, 남은 도면을 지운다. 정리한 수."""
    margin = QUEUE_WAIT_SECONDS + settings.aps_timeout_seconds + 900
    stale = list(
        db.scalars(
            select(CadAutodeskRun)
            .where(
                CadAutodeskRun.status == "running",
                CadAutodeskRun.started_at < now - timedelta(seconds=margin),
            )
            .with_for_update(skip_locked=True)
        )
    )
    for run in stale:
        run.status, run.reason, run.finished_at = "error", "stale", now
        run.uploads_deleted = _delete_objects(client, settings, run)
    db.commit()
    return len(stale)


def run_next(
    engine: Engine,
    settings: Settings,
    client: ApsClient | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """대기 중인 실행을 하나 처리했으면 True. 연결되지 않은 환경에서는 아무것도 부르지 않는다."""
    if availability(settings) is not None:
        return False
    client = client or default_client(settings)
    if client is None:
        return False
    now = datetime.now(UTC)
    with Session(engine) as db:
        recover_stale(db, settings, client, now)
        run = db.scalars(
            select(CadAutodeskRun)
            .where(CadAutodeskRun.status == "queued")
            .order_by(CadAutodeskRun.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).one_or_none()
        if run is None:
            return False
        run.started_at = now
        if not quota_left(db, settings, now):
            run.status, run.reason, run.finished_at = "skipped", "quota", now
            db.commit()
            logger.warning("autodesk run %s skipped: quota", run.id)
            return True
        run.status = "running"
        # 끝날 때 실제 시간으로 바꾼다. 도중에 끊기면 상한만큼 쓴 것으로 남는다
        run.processing_seconds = Decimal(settings.aps_timeout_seconds)
        db.commit()
        execute(db, settings, client, run, sleep)
    return True


def enqueue(db: Session, file_id: int, requested_by: int | None) -> CadAutodeskRun | None:
    """대기열에 넣는다. 이미 기다리거나 도는 실행이 있으면 None(commit은 부른 쪽이 한다)."""
    waiting = db.scalar(
        select(CadAutodeskRun.id).where(
            CadAutodeskRun.file_id == file_id,
            CadAutodeskRun.status.in_(("queued", "running")),
        )
    )
    if waiting is not None:
        return None
    run = CadAutodeskRun(file_id=file_id, status="queued", requested_by=requested_by)
    db.add(run)
    db.flush()
    return run
