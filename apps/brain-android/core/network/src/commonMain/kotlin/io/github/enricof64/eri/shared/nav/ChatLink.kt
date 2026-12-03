// SPDX-License-Identifier: AGPL-3.0-only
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

    /** Where a server publishes the chat app's APK (an Obtainium-friendly page), relative to its URL. */
    const val DOWNLOAD_PATH = "/app/eri-chat/"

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

    /**
     * The page where [serverUrl] publishes the chat app (`<server>/app/eri-chat/`),
     * or null when the server URL is not an http(s) URL. Query and fragment are dropped.
     */
    fun downloadPage(serverUrl: String?): String? {
        val s = serverUrl?.trim().orEmpty()
        val lower = s.lowercase()
        if (!lower.startsWith("https://") && !lower.startsWith("http://")) return null
        val base = s.substringBefore('#').substringBefore('?').trimEnd('/')
        val host = base.substringAfter("://", "").substringBefore('/')
        if (host.isEmpty() || base.any { it.isWhitespace() }) return null
        return base + DOWNLOAD_PATH
    }
}
