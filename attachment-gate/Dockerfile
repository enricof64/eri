# attachment-gate: quarantine + antivirus client + launcher of the one-shot sandbox for inbound e-mail attachments.
# It parses NOTHING itself: hostile bytes are only ever opened inside the attachment-sandbox image.
# --no-access-log: a sender's address must not end up in `docker logs`.
# DOCKER_HOST must point at a restricted Docker proxy (design doc, "Deployment"), never at the raw socket.
# Build context = repository root: docker build -f attachment-gate/Dockerfile .
FROM docker:27.5.1-cli@sha256:851f91d241214e7c6db86513b270d58776379aacc5eb9c4a87e5b47115e3065c AS dockercli

# Base image pinned to version AND digest (docs/dev/pinning.md).
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
WORKDIR /app
COPY attachment-gate/requirements.lock .
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock
COPY packages/brain_core/__init__.py /app/brain_core/__init__.py
COPY packages/brain_core/attachments /app/brain_core/attachments
COPY attachment-gate/attachment_gate /app/attachment_gate
RUN useradd -u 10002 -M -s /usr/sbin/nologin gate && mkdir -p /state && chown 10002:10002 /state
USER 10002
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
EXPOSE 8795
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8795/health', timeout=4)"
CMD ["python", "-m", "uvicorn", "attachment_gate.server:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8795", "--no-access-log"]
