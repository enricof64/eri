"""Canali di ERI oltre all'app (P9): WhatsApp e modello identita'/ruoli.

- `identity`: chi scrive -> ruolo (owner, partner, couple_group, secretary),
  scope del Second Brain, strumenti, variante del prompt.
- `secretary_tools`: strumenti del ruolo segretario (leave_message,
  check_availability), registrati in REGISTRY ma fuori da CANONICAL: l'app
  non li vede mai.
- `whatsapp`: adattatore verso il sidecar `wa-bridge`.

Questo pacchetto non deve importare l'orchestratore al livello del modulo
(`tools/__init__` importa `secretary_tools`): gli import pesanti stanno dentro
le funzioni.
"""
