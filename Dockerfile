FROM python:3.12-slim-bookworm@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d AS common
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd -g 10001 prismocr && useradd -u 10001 -g 10001 -M prismocr \
    && install -d -m 700 -o 10001 -g 10001 /data /deletions /run/prismocr

FROM common AS web
COPY server/web.lock /tmp/requirements.txt
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt
COPY --chown=10001:10001 server ./server
COPY --chown=10001:10001 web/prismocr.html web/prismocr.js web/styles.css ./web/
COPY --chmod=0644 LICENSE THIRD_PARTY.md /usr/share/doc/prismocr/
COPY --chmod=0644 LICENSES/MIT.txt /usr/share/doc/prismocr/LICENSES/MIT.txt
RUN chmod 0755 /usr/share/doc/prismocr /usr/share/doc/prismocr/LICENSES
USER 10001:10001
CMD ["python", "-m", "uvicorn", "server.prismocr:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

FROM common AS worker
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*
COPY server/worker.lock /tmp/requirements.txt
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt
COPY --chown=10001:10001 server ./server
RUN python -m server.fetch_models
RUN python -m server.fetch_export_font
COPY --chmod=0644 LICENSE THIRD_PARTY.md /usr/share/doc/prismocr/
COPY --chmod=0644 LICENSES/MIT.txt /usr/share/doc/prismocr/LICENSES/MIT.txt
RUN chmod 0755 /usr/share/doc/prismocr /usr/share/doc/prismocr/LICENSES
USER 10001:10001
CMD ["python", "-m", "uvicorn", "server.worker:app", "--uds", "/run/prismocr/worker.sock", "--no-proxy-headers"]
