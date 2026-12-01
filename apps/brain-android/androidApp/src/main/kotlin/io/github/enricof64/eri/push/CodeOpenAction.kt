// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.push

import io.github.enricof64.eri.shared.model.ApprovalPush
import io.github.enricof64.eri.shared.nav.ChatLink
import io.github.enricof64.eri.shared.push.PushMessage

/**
 * «Apri» / "Open" on ERI Code notifications (P3): a push whose deep link is
 * `brain://code/<sid>`, and an approval whose `open_link` is one, open the
 * session in the chat app (through [io.github.enricof64.eri.MainActivity], which hands it
 * over with `ChatHandoff.openCode`). Pure rules, unit-tested.
 */
object CodeOpenAction {
    /** The session a plain notification opens, or null (not a Code link, malformed id). */
    fun sessionOf(msg: PushMessage): String? = ChatLink.codeSessionId(msg.deepLink)

    /** The session an approval request opens, or null. */
    fun sessionOf(a: ApprovalPush): String? = ChatLink.codeSessionId(a.openLink)

    /**
     * The conversation an approval request comes from (`open_link`
     * `brain://chat/<id>`, any agent): «Apri» continues there, where the card
     * shows every parameter. Null for a Code session or without a link.
     */
    fun conversationOf(a: ApprovalPush): String? =
        if (sessionOf(a) != null) null else ChatLink.conversationId(a.openLink)

    /** The link «Apri» launches (validated again: only a well-formed `brain://code/<id>`). */
    fun link(sessionId: String): String? = ChatLink.codeUri(sessionId)

    /**
     * PendingIntent request codes: the content intent of a notification uses its
     * id, «Apri» the next one. Approval requests use nid (detail), nid+1
     * (Approva), nid+2 (Nega): «Apri» is nid+3. Same code = Android merges them.
     */
    fun notificationRequestCode(notifId: Int): Int = notifId + 1
    fun approvalRequestCode(nid: Int): Int = nid + 3
}
