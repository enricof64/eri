// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/**
 * Sends a DRAFT card the server made for the person (an unsubscribe note, an answer to an invitation) exactly as it stands: this is the
 * person's own tap on «Send», after they read who it goes to and what it says. The server gives the send its usual undo window.
 */
suspend fun MailBackend.sendReviewedCard(a: ComposeAnswer): CardView =
    cardSend(a.cardId, a.nonce, SendMode.NOW, a.card.account, CardFields(a.card.to, a.card.cc, a.card.subject, a.card.body))
