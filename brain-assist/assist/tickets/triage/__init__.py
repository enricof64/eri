# SPDX-License-Identifier: MPL-2.0
"""Issue triage (SPEC §1002, ADR 0016): reproduce a stranger's public issue in a sandbox and answer it with a template.

Layout: ``config`` (modes, limits), ``gate`` (who and what is triaged, the cheap heuristics, the data wrapper),
``schema`` (the structured result), ``templates`` (the only public texts), ``sanitize`` (the summary filter, which
fails closed), ``runner`` (the sandbox interface and the command allowlist), ``service`` (the orchestration),
``send`` (the checks made again when the reply is sent).
"""
