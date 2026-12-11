# syntax=docker/dockerfile:1
# set by BuildKit per platform; picks the Home Assistant arch label at the end
ARG TARGETARCH=amd64
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
COPY requirements.txt /src/
RUN /venv/bin/pip install --require-hashes -r /src/requirements.txt
COPY pyproject.toml README.md LICENSE THIRD-PARTY-NOTICES.md /src/
COPY src /src/src
RUN /venv/bin/pip install --no-deps /src \
 && /venv/bin/pip uninstall -y pip

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS runtime
# version, revision and created labels are set by docker/metadata-action at release time
LABEL org.opencontainers.image.title="rdkb-modem-exporter" \
      org.opencontainers.image.description="Prometheus exporter, web UI and Home Assistant (MQTT) bridge for RDK-B cable gateways (Xfinity, Rogers, Cox, Shaw, Videotron XB6/XB7/XB8)" \
      org.opencontainers.image.source="https://github.com/mzac/rdkb-modem-exporter" \
      org.opencontainers.image.licenses="MIT" \
      io.hass.type="addon" \
      io.hass.version="2.2.0"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/venv/bin:$PATH DATA_DIR=/data
RUN groupadd -g 10001 rdkb && useradd -u 10001 -g 10001 -M -d /nonexistent -s /usr/sbin/nologin rdkb \
 && mkdir /data && chown 10001:10001 /data
COPY --from=build /venv /venv
# No USER line: as a Home Assistant add-on /data belongs to root, so the program starts as root, hands
# /data to uid 10001 and drops to it before it does anything else (addon.drop_privileges). Run it
# as 10001 yourself (docker --user, Kubernetes runAsUser, compose user) where you can.
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["rdkb-modem-exporter", "healthcheck"]
ENTRYPOINT ["rdkb-modem-exporter"]
CMD ["serve"]

# Home Assistant wants io.hass.arch in its own spelling, per platform of the multi-arch image
FROM runtime AS ha-amd64
LABEL io.hass.arch="amd64"
FROM runtime AS ha-arm64
LABEL io.hass.arch="aarch64"
FROM ha-${TARGETARCH}
