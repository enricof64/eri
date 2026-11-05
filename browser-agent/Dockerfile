# browser-agent (ERI's browser, SPEC §157): headless Chromium driven by
# brain-assist through Playwright. The same image runs the egress proxy
# (`python -m browser_agent.proxy`, compose service `browser-egress`).
# Build context = repository root: docker build -f browser-agent/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md).
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app
COPY browser-agent/requirements.lock /app/requirements.lock
RUN --mount=type=cache,target=/root/.cache/pip pip install --disable-pip-version-check --require-hashes -r /app/requirements.lock
# Chromium: the headless shell build that THIS Playwright version pins (the
# version in requirements.lock fixes the browser revision), plus the system
# libraries it needs (apt, not version-pinned: see docs/dev/pinning.md).
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN python -m playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* \
 && chmod -R a+rX /ms-playwright
COPY browser-agent/browser_agent /app/browser_agent
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp \
    BROWSER_PROFILES_DIR=/data/profiles
# Saved logins (encrypted) live in /data: mount a volume there.
RUN mkdir -p /data && chown 65534:65534 /data
USER 65534:65534
EXPOSE 8000 3128
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "browser_agent.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
