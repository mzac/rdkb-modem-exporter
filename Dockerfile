# syntax=docker/dockerfile:1
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
COPY requirements.txt /src/
RUN /venv/bin/pip install --require-hashes -r /src/requirements.txt
COPY pyproject.toml README.md LICENSE THIRD-PARTY-NOTICES.md /src/
COPY src /src/src
RUN /venv/bin/pip install --no-deps /src \
 && /venv/bin/pip uninstall -y pip

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
# version, revision and created labels are set by docker/metadata-action at release time
LABEL org.opencontainers.image.title="rdkb-modem-exporter" \
      org.opencontainers.image.description="Prometheus exporter, web UI and Home Assistant (MQTT) bridge for RDK-B cable gateways (Xfinity, Rogers, Cox, Shaw, Videotron XB6/XB7/XB8)" \
      org.opencontainers.image.source="https://github.com/mzac/rdkb-modem-exporter" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/venv/bin:$PATH DATA_DIR=/data
RUN groupadd -g 10001 rdkb && useradd -u 10001 -g 10001 -M -d /nonexistent -s /usr/sbin/nologin rdkb \
 && mkdir /data && chown 10001:10001 /data
COPY --from=build /venv /venv
USER 10001:10001
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["rdkb-modem-exporter", "healthcheck"]
ENTRYPOINT ["rdkb-modem-exporter"]
CMD ["serve"]
