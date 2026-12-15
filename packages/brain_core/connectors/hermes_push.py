# SPDX-License-Identifier: MPL-2.0
"""Push webhook — outbound webhook for proactive notifications.

The key stays `hermes-push` (rows in the user registry use it; it is a stored
identifier, not a product reference). The webhook is brain-assist's
`/v1/internal/push/<route>`, or any receiver that takes the same body and the
same HMAC signature.

The only connector that *writes outward* instead of reading: it has no
documents to import, so list/fetch stay unimplemented for good.
It lives in the catalog because it shares everything else: field schema,
validation, secret masking, the settings UI.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class HermesPush(Connector):
    key = "hermes-push"
    label = "Notifiche push"
    icon = "🔔"
    category = "notifiche"
    scope = SCOPE_PER_USER
    summary = "Recapito delle notifiche proattive (webhook push di ERI, o un ricevitore compatibile)."
    docs = "https://github.com/enricof64/eri/blob/main/docs/operate/configuration.md"
    unlocks = "Proactive notifications (reminders, the brief) sent to your phone."
    order = 80

    fields = [
        field("url", "URL webhook", "url", required=True),
        field("secret", "HMAC secret", "secret"),
    ]
    # Legacy env names HERMES_PUSH_URL / HERMES_PUSH_SECRET are still read (registry.LEGACY_ENV).
    env = {"url": "ERI_PUSH_URL", "secret": "ERI_PUSH_SECRET"}
    consumers = ["eri-brain-api", "eri-brain-ingest"]

    # TODO: outbound connector — if a `send()` interface is ever needed, add it
    # to base.Connector as optional, not simulated with list/fetch.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("hermes-push è un connettore in uscita: non importa documenti")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("hermes-push è un connettore in uscita: non importa documenti")
