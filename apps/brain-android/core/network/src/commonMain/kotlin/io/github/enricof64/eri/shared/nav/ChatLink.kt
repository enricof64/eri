// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.nav

/**
 * Links into the chat app (SPEC §16.2): `brain://chat/<conversation id>`.
 *
 * A conversation id comes from the server (32 hex characters today) but a deep
 * link can come from anywhere, so both ends check it: the app that builds the
 * link refuses a malformed id, the chat app ignores one. Only letters, digits,
 * `_` and `-` (at most [MAX_ID_LENGTH], the server's limit): nothing that could
 * change the path of the REST call the chat app makes with it (`/`, `..`, `%`).
 */
object ChatLink {
    const val MAX_ID_LENGTH = 64

    /**
     * Where to get the chat app when it is not installed: the project's GitHub releases, filtered to the
     * chat app's tags (`chat-vX.Y.Z`). The one place this URL is defined; no server has to publish a page.
     */
    const val DOWNLOAD_URL = "https://github.com/enricof64/eri/releases?q=chat-v"

    private val ID = Regex("^[A-Za-z0-9_-]{1,$MAX_ID_LENGTH}$")

    fun isValidId(id: String?): Boolean = id != null && ID.matches(id)

    /** `brain://chat/<id>`, or null for an invalid [conversationId]. */
    fun conversationUri(conversationId: String?): String? =
        conversationId?.takeIf(::isValidId)?.let { "${BrainRoute.SCHEME}://chat/$it" }

    /** `brain://code/<id>` (an ERI Code session), or null for an invalid [sessionId]. */
    fun codeUri(sessionId: String?): String? =
        sessionId?.takeIf(::isValidId)?.let { "${BrainRoute.SCHEME}://code/$it" }

    /**
     * `brain://projects[/invites][?folder=<id>]` (SPEC §832): the Projects area of the chat app, for a route
     * ERI Brain hands over. Null for a malformed [folderId].
     */
    fun projectsUri(folderId: String?, invites: Boolean): String? {
        if (folderId != null && !isValidId(folderId)) return null
        return "${BrainRoute.SCHEME}://projects" + (if (invites) "/invites" else "") + (folderId?.let { "?folder=$it" } ?: "")
    }

    /** The ERI Code session a deep link opens (`brain://code/<id>`), or null (not a code link, no id, malformed id). */
    fun codeSessionId(raw: String?): String? = (BrainRoute.parse(raw) as? BrainRoute.Code)?.sessionId

    /** The conversation a deep link opens, or null (not a chat link, no id, malformed id). */
    fun conversationId(raw: String?): String? = (BrainRoute.parse(raw) as? BrainRoute.Chat)?.conversationId

    /**
     * Where «Open» on an approval notification leads: the conversation that asked
     * (`brain://chat/<id>`, where the card shows every parameter) or the ERI Code
     * session (`brain://code/<id>`), rebuilt from a validated id; null otherwise.
     */
    fun approvalOpenLink(raw: String?): String? =
        codeSessionId(raw)?.let(::codeUri) ?: conversationId(raw)?.let(::conversationUri)
}
