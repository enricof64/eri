# Build context: the REPOSITORY ROOT.   docker build -f demo/llm-stub/Dockerfile .
# The model of the demo server (docker-compose.demo.yml): canned answers, no network. Base image pinned to version AND
# digest (docs/dev/pinning.md): the same one as noop-bridge.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app
COPY demo/llm-stub/stub.py /app/stub.py
RUN useradd -u 10002 -M -s /usr/sbin/nologin demo
USER 10002
ENV PYTHONUNBUFFERED=1
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"]
CMD ["python", "/app/stub.py"]
