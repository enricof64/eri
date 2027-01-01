// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** What the person asks of the editor: change the document, or only look at it (a reader, or a choice). */
enum class EditMode(val wire: String) { EDIT("edit"), VIEW("view") }

/** The `form` of an edit session: the editor's address without the token, and the fields to POST (keeps the token out of the editor's access log). */
@Serializable
data class EditForm(val action: String = "", val method: String = "POST", val fields: Map<String, JsonElement> = emptyMap())

/**
 * The answer of `POST .../edit-session`. [expiresAt] is Unix SECONDS; [accessTokenTtl] is an absolute time in MILLISECONDS (the
 * protocol's way) and goes to the editor as it is. The token is a secret: [toString] never shows it, and nothing logs this object.
 */
@Serializable
data class EditSession(
    @SerialName("editor_url") val editorUrl: String = "",
    @SerialName("expires_at") val expiresAt: Long = 0,
    @SerialName("access_token") val accessToken: String = "",
    @SerialName("access_token_ttl") val accessTokenTtl: Long = 0,
    @SerialName("wopi_src") val wopiSrc: String = "",
    val mode: String = "edit",
    val form: EditForm? = null,
) {
    override fun toString(): String = "EditSession(mode=$mode, expiresAt=$expiresAt, token=<hidden>)"
}

/** What the WebView is told to load: [url], and [postBody] (form-urlencoded) when the token goes in a POST instead of the address. */
class EditorLoad(val url: String, val postBody: String?, val origin: String) {
    override fun toString(): String = "EditorLoad(origin=$origin, post=${postBody != null})" // never the url (it may hold the token) nor the body
}

/** The pure rules of editing office documents in the apps; the screens and the WebView host only apply them. */
object OfficeEditing {
    /** The kinds the server opens (`docx xlsx pptx odt ods odp csv txt`); the server answers 415 for anything else, whatever this says. */
    val EDITABLE = setOf("docx", "xlsx", "pptx", "odt", "ods", "odp", "csv", "txt")

    /** The kinds "New document" can make: the server writes a blank docx, xlsx or pptx. */
    enum class NewKind(val ext: String) { DOCUMENT("docx"), SPREADSHEET("xlsx"), PRESENTATION("pptx") }

    fun extension(name: String): String = name.substringAfterLast('.', "").lowercase()

    /** Whether to offer Edit/View for [name]: a hint only, so the person is not shown a button that must fail. */
    fun editable(name: String): Boolean = extension(name) in EDITABLE

    /** [name] with the extension of [kind]: `Report` and `Report.docx` both give `Report.docx`; another extension is kept in the name. */
    fun withExtension(name: String, kind: NewKind): String {
        val n = name.trim()
        return if (n.endsWith("." + kind.ext, ignoreCase = true)) n else "$n.${kind.ext}"
    }

    /** The name shown first in the "new document" box (the person edits it). */
    fun defaultName(kind: NewKind, base: String): String = "$base.${kind.ext}"

    /**
     * How the editor page is loaded. With the server's `form` (action + POST) the token travels in a request body, not in the address
     * (so it stays out of access logs); an older answer without it falls back to [EditSession.editorUrl]. Null when the answer holds no
     * usable address (the screen then says the editor is not available).
     */
    fun loadFor(s: EditSession): EditorLoad? {
        val f = s.form
        if (f != null && f.action.isNotBlank() && f.method.equals("POST", ignoreCase = true) && s.accessToken.isNotEmpty()) {
            val origin = originOf(f.action) ?: return null
            val fields = LinkedHashMap<String, String>()
            for ((k, v) in f.fields) (v as? JsonPrimitive)?.let { fields[k] = it.contentOrNull ?: it.toString() }
            if (fields["access_token"].isNullOrEmpty()) fields["access_token"] = s.accessToken
            return EditorLoad(f.action, fields.entries.joinToString("&") { enc(it.key) + "=" + enc(it.value) }, origin)
        }
        val origin = originOf(s.editorUrl) ?: return null
        return EditorLoad(s.editorUrl, null, origin)
    }

    /** `https://host:port` of [url]; null for anything that is not an http(s) address. Only https is accepted unless [allowHttp] (a lab). */
    fun originOf(url: String, allowHttp: Boolean = true): String? {
        val m = Regex("^(https?)://([^/?#\\s]+)", RegexOption.IGNORE_CASE).find(url.trim()) ?: return null
        val scheme = m.groupValues[1].lowercase()
        val auth = m.groupValues[2].lowercase()
        // user info (`good.example@evil.example`) and backslashes are how an address is made to look like another host: never an origin
        if ('@' in auth || '\\' in auth) return null
        if (scheme == "http" && !allowHttp) return null
        val host = if (scheme == "https") auth.removeSuffix(":443") else auth.removeSuffix(":80")
        return "$scheme://$host"
    }

    /** Whether the WebView may go to [url]: same origin as the editor, nothing else (a link in a document opens in the system browser instead). */
    fun sameOrigin(url: String, origin: String): Boolean = originOf(url)?.let { it == originOf(origin) } == true

    // ---- token renewal ----
    /** The server's token life is 60 s to 3600 s: a clock that disagrees with the server is clamped to that, never trusted blindly. */
    const val MIN_LIFE_MS = 60_000L
    const val MAX_LIFE_MS = 3_600_000L
    /** Renew this long before the end (half the life for the shortest tokens). */
    const val RENEW_MARGIN_MS = 60_000L
    const val MIN_RENEW_DELAY_MS = 5_000L
    /** Between failed renewals. */
    const val RETRY_MS = 10_000L

    /** Milliseconds from the moment the session was received ([nowMs]) to the moment to ask for a new one. */
    fun renewDelayMs(expiresAtSec: Long, nowMs: Long): Long {
        val life = (expiresAtSec * 1000 - nowMs).coerceIn(MIN_LIFE_MS, MAX_LIFE_MS)
        val margin = minOf(RENEW_MARGIN_MS, life / 2)
        return (life - margin).coerceAtLeast(MIN_RENEW_DELAY_MS)
    }

    /**
     * The script that hands the editor a new token (run in the editor page with `evaluateJavascript`; it is not a bridge: nothing in
     * the page can call back). The message names are the editor's postMessage API; they are kept in ONE place because they could not
     * be tried against a real editor yet (docs/dev/eri-files-wopi.md, "Apps"). [origin] is the only target the message may reach.
     */
    fun tokenScript(s: EditSession, origin: String): String = script(tokenObject(s), origin)

    /** The postMessage text (JSON) that hands the editor a new token: what a host page sends to the editor's frame (the Mac), same names as [tokenScript]. */
    fun tokenMessage(s: EditSession): String = FilesJson.encodeToString(JsonElement.serializer(), tokenObject(s))

    private fun tokenObject(s: EditSession): JsonElement = kotlinx.serialization.json.buildJsonObject {
        put("MessageId", JsonPrimitive("Action_ResetAccessToken"))
        put("SendTime", JsonPrimitive(0))
        put("Values", kotlinx.serialization.json.buildJsonObject {
            put("token", JsonPrimitive(s.accessToken))
            put("token_ttl", JsonPrimitive(s.accessTokenTtl))
        })
    }

    private fun script(msg: JsonElement, origin: String): String =
        "(function(){window.postMessage(JSON.stringify(${FilesJson.encodeToString(JsonElement.serializer(), msg)}),${FilesJson.encodeToString(JsonElement.serializer(), JsonPrimitive(origin))});})();"

    /** The script that asks the editor to save before the screen closes (same channel and same caveat as [tokenScript]). */
    fun saveScript(origin: String): String = script(saveObject(), origin)

    /** The postMessage text (JSON) that asks the editor to save: see [tokenMessage]. */
    fun saveMessage(): String = FilesJson.encodeToString(JsonElement.serializer(), saveObject())

    private fun saveObject(): JsonElement = kotlinx.serialization.json.buildJsonObject {
        put("MessageId", JsonPrimitive("Action_Save"))
        put("SendTime", JsonPrimitive(0))
        put("Values", kotlinx.serialization.json.buildJsonObject {
            put("DontTerminateEdit", JsonPrimitive(true))
            put("DontSaveIfUnmodified", JsonPrimitive(true))
        })
    }

    /** Reasons the editor could not be opened, in the person's terms; the screen has one text per reason. */
    enum class Problem { UNSUPPORTED_TYPE, TOO_LARGE, NOT_ALLOWED, UNAVAILABLE, BUSY, NOT_FOUND, NAME_EXISTS, OFFLINE, OTHER }

    fun problemOf(e: FilesError): Problem = when {
        e is FilesError.Other && e.code == "unsupported_type" -> Problem.UNSUPPORTED_TYPE
        e is FilesError.Other && e.status == 415 -> Problem.UNSUPPORTED_TYPE
        e is FilesError.TooLarge || (e is FilesError.Other && e.status == 413) -> Problem.TOO_LARGE
        e is FilesError.Forbidden || e is FilesError.Unauthorized || e is FilesError.CapabilityMissing -> Problem.NOT_ALLOWED
        e is FilesError.Other && e.code == "editor_unavailable" -> Problem.UNAVAILABLE
        e is FilesError.Busy -> Problem.BUSY
        e is FilesError.Unsupported -> Problem.UNAVAILABLE
        e is FilesError.NotFound || e is FilesError.ParentMissing -> Problem.NOT_FOUND
        e is FilesError.NameExists -> Problem.NAME_EXISTS
        e is FilesError.Unreachable || e is FilesError.Timeout -> Problem.OFFLINE
        else -> Problem.OTHER
    }

    /** Whether a closed editor left a new revision of the item: a plain comparison of the revision the person opened with the one now. */
    fun saved(before: FileItem, after: FileItem): Boolean = after.contentRev > before.contentRev || (after.etag.isNotEmpty() && after.etag != before.etag)

    private fun enc(s: String): String = buildString {
        for (b in s.encodeToByteArray()) {
            val c = b.toInt() and 0xff
            if ((c in 'a'.code..'z'.code) || (c in 'A'.code..'Z'.code) || (c in '0'.code..'9'.code) || c == '-'.code || c == '_'.code || c == '.'.code || c == '~'.code) append(c.toChar())
            else append('%').append("0123456789ABCDEF"[c shr 4]).append("0123456789ABCDEF"[c and 15])
        }
    }
}
