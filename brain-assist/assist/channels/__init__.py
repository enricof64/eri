# SPDX-License-Identifier: AGPL-3.0-only
"""ERI channels beyond the app (P9): WhatsApp and the identity/roles model.

- `identity`: who writes -> role (owner, partner, couple_group, secretary),
  Second Brain scope, tools, prompt variant.
- `secretary_tools`: tools of the secretary role (leave_message,
  check_availability), registered in REGISTRY but outside CANONICAL: the app
  never sees them.
- `whatsapp`: adapter towards the `wa-bridge` sidecar.

This package must not import the orchestrator at module level
(`tools/__init__` imports `secretary_tools`): heavy imports live inside
the functions.
"""
