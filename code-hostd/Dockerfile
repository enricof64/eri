# code-hostd: the root broker behind ERI Code's host_* tools (SPEC §27.7), in its OWN image.
#
# It runs `privileged` with `pid: host` and reaches the host with nsenter, so this image holds only what the broker
# executes: the Python standard library, nsenter (util-linux, already in the base image) and the modules of
# `code_runner` that `python -m code_runner.hostd` imports, eagerly or lazily. No pip packages (fastapi, uvicorn,
# httpx, pydantic, cryptography...), no docker CLI, no git: in nsenter mode every command runs with the HOST's
# binaries. The modules are COPIED from code-runner/code_runner, not moved or forked: the approval policy
# (readonly, fullauto, asklist, classic_params, autorules) stays in ONE place, used by the runner and the broker.
# tests/test_hostd_image.py fails when hostd starts importing a module that is not copied here, or a non-stdlib one.
#
# Build context = repository root: docker build -f code-hostd/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md), the same one as code-runner.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
# pip, setuptools and wheel are build tools: the broker never installs anything at run time.
RUN python -m pip uninstall -y -q pip setuptools wheel 2>/dev/null; \
    rm -rf /usr/local/lib/python3.14/ensurepip /root/.cache
WORKDIR /app
COPY code-runner/code_runner/__init__.py code-runner/code_runner/hostd.py code-runner/code_runner/hostops.py \
     code-runner/code_runner/hostplatform.py code-runner/code_runner/readonly.py code-runner/code_runner/pyreadonly.py \
     code-runner/code_runner/fullauto.py code-runner/code_runner/asklist.py code-runner/code_runner/classic_params.py \
     code-runner/code_runner/autorules.py code-runner/code_runner/approval_policy.py code-runner/code_runner/allowlist.py \
     code-runner/code_runner/hostfacts.py code-runner/code_runner/protectedwrite.py \
     /app/code_runner/
COPY apps/eri-cli/core/policy/platforms.json /app/code_runner/platforms.json
# read-only root in production: compile now, nothing is written at start
RUN python -m compileall -q /app/code_runner
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "code_runner.hostd"]
