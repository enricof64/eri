# SPDX-License-Identifier: AGPL-3.0-only
"""Project agents (design 2026-12-05-business-projects, section 11).

Every project has a virtual default agent ``project:<pid>:default``: no row, no
storage, scope = the project. ``policy`` decides, from who speaks and through which
channel, which tools are declared and which memory scopes may be resolved
(structurally, never by the prompt); ``virtual`` holds the identity, the prompt and the
authorisation check; ``mail`` is only the interface for per-project addresses until the
mail profiles (#1105) land.
"""
