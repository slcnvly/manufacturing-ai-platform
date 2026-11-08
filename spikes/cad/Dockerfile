# T1 CAD spike 전용 이미지 (버리는 실험 코드, CI 대상 아님, backend와 의존성 분리)
#
# LibreDWG(GPL)는 우리 코드에 링크하지 않는다. dwg2dxf 실행 파일만 만들어
# Python에서 subprocess로 호출한다.

# ---- 1단계: LibreDWG 0.14 소스 빌드 ----
FROM debian:trixie-slim AS libredwg

# GNU 배포본 libredwg-0.14.tar.xz
# 이 SHA256은 고정 전에 GNU 서명(.sig)과 GNU keyring(gnu-keyring.gpg)으로 진위를 검증한 값이다.
# 서명 키: 38A4 167B 0DB6 9E49 C5F7 216C B8C2 8866 AB27 A7A2 (검증 절차는 docs/spikes/cad-spike-01.md)
ARG LIBREDWG_VERSION=0.14
ARG LIBREDWG_SHA256=62ebb73b984f865960f20ed26619ea5f8789d5e3fd088fa40a2598384da81275

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl xz-utils build-essential pkg-config python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
RUN curl -fsSLO "https://ftp.gnu.org/gnu/libredwg/libredwg-${LIBREDWG_VERSION}.tar.xz" \
    && echo "${LIBREDWG_SHA256}  libredwg-${LIBREDWG_VERSION}.tar.xz" | sha256sum -c - \
    && tar xf "libredwg-${LIBREDWG_VERSION}.tar.xz" \
    && cd "libredwg-${LIBREDWG_VERSION}" \
    && ./configure --prefix=/opt/libredwg --disable-bindings --disable-static \
    && make -j"$(nproc)" \
    && make install \
    && /opt/libredwg/bin/dwg2dxf --version

# ---- 2단계: 분석 실행 환경 ----
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/
COPY --from=libredwg /opt/libredwg /opt/libredwg

# poppler-utils: PDF 첫 페이지 이미지화(pdftoppm, 별도 명령으로만 호출)
# fonts-nanum: 렌더링 PNG에서 한글이 네모로 나오지 않게 하기 위함
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils fonts-nanum \
    && rm -rf /var/lib/apt/lists/* \
    && echo /opt/libredwg/lib > /etc/ld.so.conf.d/libredwg.conf && ldconfig

ARG HOST_UID=1000
ARG HOST_GID=1000

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:/opt/libredwg/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/mpl

RUN groupadd --non-unique --gid "${HOST_GID}" app \
    && useradd --non-unique --uid "${HOST_UID}" --gid "${HOST_GID}" --create-home app \
    && mkdir -p /opt/venv /src \
    && chown app:app /opt/venv /src

USER app
WORKDIR /src

COPY --chown=app:app pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-cache --no-install-project
