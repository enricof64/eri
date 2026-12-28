// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.nav

/**
 * The link of a mail notification: `brain://mail` (the inbox), `brain://mail?mailbox=<id>` (one mailbox) or
 * `brain://mail/<mailbox>/<conversation>` (one conversation). Only opaque ids travel, never a subject or a sender. The ids are checked
 * ([isValidId]): anything else is dropped and the link opens the inbox. ERI Brain hands such a link to ERI Mail (its package), and
 * ERI Mail registers the same link in its manifest, so each app owns its own notifications.
 */
data class MailLink(val mailbox: String? = null, val conversation: String? = null) {
    /** The conversation can only be named together with its mailbox. */
    init { require(conversation == null || mailbox != null) }

    fun toUri(): String = when {
        mailbox == null -> "brain://mail"
        conversation == null -> "brain://mail?mailbox=${BrainUri.percentEncode(mailbox)}"
        else -> "brain://mail/${BrainUri.percentEncode(mailbox)}/${BrainUri.percentEncode(conversation)}"
    }

    companion object {
        const val HOST = "mail"
        private const val MAX_ID = 300

        fun isValidId(s: String?): Boolean = s != null && s.isNotEmpty() && s.length <= MAX_ID && s.none { it.isISOControl() || it.isWhitespace() || it == '/' || it == '\\' }

        /** Null when [raw] is not a `brain://mail` link. */
        fun parse(raw: String?): MailLink? {
            val u = raw?.let { BrainUri.parse(it) } ?: return null
            if (u.scheme != BrainRoute.SCHEME || u.host != HOST) return null
            val seg = u.pathSegments
            val mailbox = (seg.getOrNull(0) ?: u.query["mailbox"])?.takeIf(::isValidId) ?: return MailLink()
            val conv = seg.getOrNull(1)?.takeIf(::isValidId)
            return MailLink(mailbox, conv)
        }
    }
}
