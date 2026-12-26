# syntax=docker/dockerfile:1
# Multi-stage image for the QWAN Python package and `qwan` CLI.
# Build from the repository root:
#   docker build -f packaging/Dockerfile -t qwan:2.0.0 .

ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /src

RUN python -m pip install --upgrade pip build

COPY pyproject.toml README.md ./
COPY cli ./cli

# Build the qwan wheel from the source tree, then resolve and build every
# runtime dependency into /wheels so the runtime stage installs offline.
RUN python -m build --wheel --outdir /dist \
    && mkdir -p /wheels \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels /dist/qwan-*.whl \
    && cp /dist/qwan-*.whl /wheels/

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

ARG QWAN_VERSION=2.0.0
ARG VCS_REF=unknown
ARG BUILD_DATE=unknown

LABEL org.opencontainers.image.title="qwan" \
      org.opencontainers.image.description="Self-contained neural retrieval and inference CLI (Textual TUI + Rich console)" \
      org.opencontainers.image.version="${QWAN_VERSION}" \
      org.opencontainers.image.source="https://github.com/DaniPostma/qwan" \
      org.opencontainers.image.url="https://github.com/DaniPostma/qwan" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system qwan \
    && useradd --system --gid qwan --create-home --home-dir /home/qwan --shell /usr/sbin/nologin qwan

COPY --from=builder /wheels /tmp/wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/tmp/wheels "qwan==${QWAN_VERSION}" \
    && rm -rf /tmp/wheels

# Man page and shell completions for interactive container use.
COPY packaging/man/qwan.1 /usr/share/man/man1/qwan.1
COPY packaging/completions/qwan.bash /usr/share/bash-completion/completions/qwan
COPY packaging/completions/qwan.zsh /usr/share/zsh/vendor-completions/_qwan
COPY packaging/completions/qwan.fish /usr/share/fish/vendor_completions.d/qwan.fish

USER qwan
WORKDIR /home/qwan

ENTRYPOINT ["qwan"]
CMD ["--help"]
