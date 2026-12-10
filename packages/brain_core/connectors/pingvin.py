# SPDX-License-Identifier: AGPL-3.0-only
"""Pingvin Share X: the person's OWN account, for public download links made «as me» (SPEC §863).

Not a document source: nothing is ingested. The connector only holds each person's Pingvin credentials, which
brain-assist reads on the person's own behalf when they ask for a link «as me» instead of the operator's service
account. The password is stored like every other per-user secret (sealed by the connector registry), is never in the
model's context, the ledger, a log or git, and only that person's own conversation can use it.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Pingvin(Connector):
    key = "pingvin"
    images = ('pingvin-share',)
    default_port = 3000
    label = "Pingvin Share"
    icon = "🔗"
    category = "documenti"
    scope = SCOPE_PER_USER
    summary = ("Your own Pingvin Share X account, so ERI can make public download links as you "
               "(links appear under your account in Pingvin). Without it ERI uses the server's shared account.")
    docs = "https://github.com/smp46/pingvin-share-x"
    unlocks = "Share links made as you, with your own Pingvin quota."
    order = 177

    fields = [
        field("url", "Pingvin URL", "url", required=True, placeholder="http://pingvin:3000",
              help="The address brain-assist reaches Pingvin at."),
        field("public_url", "Public URL", "url", placeholder="https://share.example",
              help="Base of the links people receive; leave empty to use the URL above."),
        field("username", "Username", "text", required=True,
              help="Your Pingvin username. An account with two-factor (TOTP) is refused: ERI cannot answer the prompt."),
        field("password", "Password", "secret", required=True,
              help="Your Pingvin password. Stored sealed; ERI never shows it to the model."),
    ]
    env = {}
    consumers = ["brain-assist"]

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("pingvin: no ingestor, only credentials for the share-link tools")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("pingvin: no ingestor, only credentials for the share-link tools")
