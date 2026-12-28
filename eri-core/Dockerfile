# Build context: the REPOSITORY ROOT.
#   docker build -f eri-core/Dockerfile .
#
# THE CORE IMAGE. One image, one supervisor (`python -m eri_core`), and the processes it starts are ROLES, named by
# ERI_ROLES (default: api,rag,dashboard,mcp):
#
#   api        eri-brain-api   uvicorn  :8050   memories, journal, /v1/ask, users and tokens
#   rag        eri-rag-api     uvicorn  :8771   document search
#   mcp        eri-mcp         python   :8766 :8767 :8776 :8777   the Brain and Coding MCP listeners
#   dashboard  eri-brain-dashboard  nginx :8769 :8770   the web UI and the identity gate
#   auth       brain-auth      oauth2-proxy :4180   OIDC sign-in in front of the dashboard (opt-in, needs OIDC_*)
#
# Run the SAME image again with a subset, e.g. ERI_ROLES=mcp for an MCP that is exposed to the internet: that is the
# boundary (a role is not isolated from its neighbours inside one container, a container is).
#
# Not in here, on purpose: eri-brain-ingest (it parses untrusted files with LibreOffice and ffmpeg: its own heavy image
# and its own cgroup), brain-assist, PostgreSQL, the reranker. The per-service images (eri-brain-api, eri-rag-api,
# eri-mcp, eri-brain-dashboard) are unchanged and keep working: existing installs do not move.
#
# The three Python roles install ONE lock, the union of the three services' locks (scripts/lock-requirements.sh eri-core;
# the union has no version conflict: the three locks agree on every shared package).
# Base images pinned to version AND digest (docs/dev/pinning.md).
FROM quay.io/oauth2-proxy/oauth2-proxy:v7.15.5@sha256:8498b0d0ef0a7b29686414000a08aee467f02d0299c9ed1e006a8f33fc017916 AS oauth2proxy

FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

# nginx (the dashboard role) and envsubst (gettext-base) are Debian's; curl and libgomp1 are what the API image has.
RUN apt-get update && apt-get install -y --no-install-recommends curl libgomp1 nginx gettext-base \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*

COPY eri-core/requirements.lock .
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

# oauth2-proxy: a static Go binary, pinned by digest (same pin as the brain-auth service). Only the `auth` role runs it.
COPY --from=oauth2proxy /bin/oauth2-proxy /usr/local/bin/oauth2-proxy

# ── shared code. /app/packages must be exactly this path: eri-brain-api's brain_api/__init__.py hardcodes it.
COPY packages/ /app/packages/
COPY shared/rest_auth.py /app/rest_auth.py

# ── api and rag: both are `server.py`, so each has its own directory (and its own working directory at run time).
# The whole service directories, not file by file (2026-10-20, see eri-brain-api/Dockerfile). Tests are left out by .dockerignore.
COPY eri-brain-api/ /opt/eri/api/
COPY eri-rag-api/ /opt/eri/rag/

# ── mcp: laid out exactly as the eri-mcp image has it.
COPY shared/brain_auth.py /app/brain_auth.py
COPY shared/brain_oauth.py /app/brain_oauth.py
COPY shared/mcp_factory.py /app/mcp_factory.py
COPY shared/compat_env.py /app/compat_env.py
COPY packages/brain_core/modules.py /app/brain_modules.py
COPY eri-brain-mcp/ /app/brain_mcp/
COPY eri-coding-mcp/ /app/coding_mcp/
COPY eri-mcp/eri_mcp/ /app/eri_mcp/

# ── dashboard: the same files, to the same places, as eri-brain-dashboard/Dockerfile (tests/test_core_overlay.py keeps
# the two lists identical).
COPY eri-brain-dashboard/nginx.conf /etc/nginx/nginx.conf.template
COPY eri-brain-dashboard/gen-config.sh /etc/nginx/gen-config.sh
COPY eri-brain-dashboard/start.sh /etc/nginx/start.sh
COPY eri-brain-dashboard/files.html /usr/share/nginx/html/files.html
# ERI Finance, the new web UI: without this line /finance.html falls back to index.html (try_files)
COPY eri-brain-dashboard/finance.html /usr/share/nginx/html/finance.html
# ERI Mail, the new web client: without this line /mail.html falls back to index.html (try_files)
COPY eri-brain-dashboard/mail.html /usr/share/nginx/html/mail.html
# ERI Messages, the conversations as a page of its own (messages.html + js/messages-app): without these two lines /messages.html falls back to index.html (try_files)
COPY eri-brain-dashboard/messages.html /usr/share/nginx/html/messages.html
COPY eri-brain-dashboard/messages-manifest.json /usr/share/nginx/html/messages-manifest.json
COPY eri-brain-dashboard/index.html /usr/share/nginx/html/index.html
COPY eri-brain-dashboard/manifest.json /usr/share/nginx/html/manifest.json
COPY eri-brain-dashboard/sw.js /usr/share/nginx/html/sw.js
COPY eri-brain-dashboard/push-sw.js /usr/share/nginx/html/push-sw.js
COPY eri-brain-dashboard/chat.html /usr/share/nginx/html/chat.html
COPY eri-brain-dashboard/desktop-login.html /usr/share/nginx/html/desktop-login.html
# Second factor enrolment page (docs/operate/second-factor.md); without this line /second-factor.html falls back to index.html
COPY eri-brain-dashboard/second-factor.html /usr/share/nginx/html/second-factor.html
COPY eri-brain-dashboard/chat-manifest.json /usr/share/nginx/html/chat-manifest.json
COPY eri-brain-dashboard/css/ /usr/share/nginx/html/css/
COPY eri-brain-dashboard/js/ /usr/share/nginx/html/js/
COPY eri-brain-dashboard/icons/ /usr/share/nginx/html/icons/
COPY eri-brain-dashboard/locales/ /usr/share/nginx/html/locales/
COPY eri-brain-dashboard/vendor/ /usr/share/nginx/html/vendor/
COPY eri-brain-dashboard/fonts/ /usr/share/nginx/html/fonts/

COPY eri-core/eri_core/ /app/eri_core/

# The supervisor runs as root ONLY to hand each role its own account (Popen drops the uid and gid before exec): rag, mcp,
# dashboard (nginx) and auth each have one, so they do not share files, /proc/<pid>/environ or a uid. The API stays root, as the
# eri-brain-api image always has (it reads the connector key, mode 600, owned by whoever ran the installer: docs/operate/modular-core.md).
# What each non-root role writes is handed to its account: nginx's rendered configuration, config.js, temp and log directories
# and pid file (the logs go to the supervisor's pipe); /data/kuzu and /data/wiki stay root's, as in the API image.
RUN for u in eri-rag eri-mcp eri-web eri-auth; do useradd --system --no-create-home --shell /usr/sbin/nologin "$u"; done \
    && mkdir -p /data/kuzu /data/wiki /tmp/eri-core /run/eri-web /var/lib/nginx /var/log/nginx \
    && touch /etc/nginx/nginx.conf /usr/share/nginx/html/config.js \
    && ln -sf /dev/stdout /var/log/nginx/access.log && ln -sf /dev/stderr /var/log/nginx/error.log \
    && chown -R eri-web:eri-web /run/eri-web /var/lib/nginx /var/log/nginx /etc/nginx/nginx.conf /usr/share/nginx/html/config.js

ENV HOME=/tmp PYTHONPATH=/app PYTHONUNBUFFERED=1
# 8050 api, 8771 rag (internal), 8769 dashboard (LAN), 8770 dashboard behind the identity gate (NEVER publish it),
# 8766/8767/8776/8777 MCP listeners, 4180 auth. EXPOSE opens nothing.
EXPOSE 8050 8771 8769 8766 8767 8776 8777

# Every enabled role must be running and pass its own probe (api /health, rag /health, dashboard pages, the MCP listeners,
# auth /ping). The first start runs the database migrations: the start period is the API's.
HEALTHCHECK --interval=30s --timeout=15s --start-period=90s --retries=5 CMD ["python", "-m", "eri_core", "--check"]
STOPSIGNAL SIGTERM
CMD ["python", "-m", "eri_core"]
