# syntax=docker/dockerfile:1
# Runtime image for prebuilt QWAN artifacts.
#
# Build from the repository root after the release workflow publishes
# qwan-2.0.0-linux-x86_64.tar.gz and SHA256SUMS:
#   docker build -f packaging/Dockerfile \
#     --build-arg QWAN_SHA256="$(awk '$2=="qwan-2.0.0-linux-x86_64.tar.gz" {print $1}' SHA256SUMS)" \
#     -t ghcr.io/danipostma/qwan:2.0.0 .
#
# No compiler or build toolchain is used to build this image: it fetches,
# verifies, and installs the prebuilt runtime bundle only.

ARG QWAN_VERSION=2.0.0
ARG QWAN_ARTIFACT_URL=https://github.com/DaniPostma/qwan/releases/download/v2.0.0/qwan-2.0.0-linux-x86_64.tar.gz
ARG QWAN_SHA256=0000000000000000000000000000000000000000000000000000000000000000

FROM python:3.12-slim-bookworm AS runtime

ARG QWAN_VERSION
ARG QWAN_ARTIFACT_URL
ARG QWAN_SHA256
ARG VCS_REF=unknown
ARG BUILD_DATE=unknown

LABEL org.opencontainers.image.title="qwan" \
      org.opencontainers.image.description="Local-first neural retrieval engine with the qwan CLI and qwan-studio workbench" \
      org.opencontainers.image.version="${QWAN_VERSION}" \
      org.opencontainers.image.source="https://github.com/DaniPostma/qwan" \
      org.opencontainers.image.url="https://github.com/DaniPostma/qwan" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    QWAN_HOME=/opt/qwan \
    PATH="/opt/qwan/bin:${PATH}"

RUN groupadd --system qwan \
    && useradd --system --gid qwan --create-home --home-dir /home/qwan --shell /usr/sbin/nologin qwan

WORKDIR /opt/qwan

ADD ${QWAN_ARTIFACT_URL} /tmp/qwan-artifact.tar.gz

RUN set -eux; \
    printf '%s  %s\n' "${QWAN_SHA256}" /tmp/qwan-artifact.tar.gz | sha256sum -c -; \
    tar -xzf /tmp/qwan-artifact.tar.gz -C /opt/qwan; \
    rm -f /tmp/qwan-artifact.tar.gz; \
    test -x /opt/qwan/bin/qwan; \
    test -x /opt/qwan/bin/qwan-studio; \
    chmod 0755 /opt/qwan/bin/qwan /opt/qwan/bin/qwan-studio; \
    for helper in qwan-compile qwan-run; do \
        if [ -f "/opt/qwan/bin/${helper}" ]; then chmod 0755 "/opt/qwan/bin/${helper}"; fi; \
    done; \
    ln -sf /opt/qwan/bin/qwan /usr/local/bin/qwan; \
    ln -sf /opt/qwan/bin/qwan-studio /usr/local/bin/qwan-studio; \
    if [ -f /opt/qwan/bin/qwan-compile ]; then ln -sf /opt/qwan/bin/qwan-compile /usr/local/bin/qwan-compile; fi; \
    if [ -f /opt/qwan/bin/qwan-run ]; then ln -sf /opt/qwan/bin/qwan-run /usr/local/bin/qwan-run; fi

USER qwan
WORKDIR /home/qwan

# Both commands are on PATH. Run `docker run --rm <image> qwan --version`
# or override the default command with `qwan-studio --no-tui --plain`.
CMD ["qwan-studio", "--help"]
