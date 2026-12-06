# attachment-sandbox: the throw-away worker that opens ONE attachment. Never a long-lived service:
# attachment-gate starts it per file with --network none --read-only --cap-drop ALL (see
# packages/brain_core/attachments/sandbox.py) and it is removed when it exits.
# Build context = repository root: docker build -f attachment-sandbox/Dockerfile .
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app
COPY attachment-sandbox/requirements.lock .
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock
COPY packages/brain_core/__init__.py /app/brain_core/__init__.py
COPY packages/brain_core/attachments /app/brain_core/attachments
# Unprivileged user with no home and no shell; the gate also passes --user, this is the default if it does not.
RUN useradd -u 65532 -M -s /usr/sbin/nologin sandbox && python -m compileall -q /app/brain_core
USER 65532
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "-m", "brain_core.attachments.worker"]
