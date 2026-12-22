// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.domain

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** What the homeserver's `preview_url` knows about a page (Open Graph). [imageMxc] is a file the SERVER already stored. */
@Serializable
data class LinkPreview(
    val url: String,
    val title: String? = null,
    val description: String? = null,
    val imageMxc: String? = null,
    val siteName: String? = null,
)

private val URL_REGEX = Regex("""https?://[^\s<>"']+""", RegexOption.IGNORE_CASE)
private const val TRAILING_PUNCTUATION = ".,;:!?)]}\"'"
private const val MAX_URL_LENGTH = 2000

/** The first `http(s)://` link of [text] (trailing sentence punctuation removed), or `null`. */
fun firstPreviewUrl(text: String): String? {
    val raw = URL_REGEX.find(text)?.value ?: return null
    val url = raw.trimEnd { it in TRAILING_PUNCTUATION }
    val host = url.substringAfter("://").substringBefore('/').substringBefore('?').substringBefore('#')
    if (host.isBlank() || '.' !in host || url.length > MAX_URL_LENGTH) return null
    return url
}

/** Every `http(s)://` link of [text] as (range in [text], cleaned url), same cleaning rules as [firstPreviewUrl]. */
fun previewUrlRanges(text: String): List<Pair<IntRange, String>> =
    URL_REGEX.findAll(text).mapNotNull { m ->
        val url = m.value.trimEnd { it in TRAILING_PUNCTUATION }
        val host = url.substringAfter("://").substringBefore('/').substringBefore('?').substringBefore('#')
        if (host.isBlank() || '.' !in host || url.length > MAX_URL_LENGTH) null
        else m.range.first until (m.range.first + url.length) to url
    }.toList()

private fun JsonObject.text(key: String): String? =
    (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()?.takeIf { it.isNotEmpty() }

/** The server's Open Graph answer -> a card, or `null` when it carries nothing worth showing. */
fun parseLinkPreview(url: String, json: JsonObject): LinkPreview? {
    val title = json.text("og:title")
    val description = json.text("og:description")
    val image = json.text("og:image")?.takeIf { it.startsWith("mxc://") }
    if (title == null && description == null && image == null) return null
    return LinkPreview(url, title, description?.take(400), image, json.text("og:site_name"))
}

/**
 * Whether a link preview may be requested at all. The preview goes through OUR homeserver, which then
 * fetches the page: the server learns the URL. So it is never asked for a chat that is end-to-end
 * encrypted (the server must not learn what is inside it), nor for a phone-only SMS chat (that text
 * never leaves the device), and only when the person left the setting on.
 */
fun linkPreviewAllowed(settingEnabled: Boolean, roomEncrypted: Boolean, phoneOnlyRoom: Boolean): Boolean =
    settingEnabled && !roomEncrypted && !phoneOnlyRoom
