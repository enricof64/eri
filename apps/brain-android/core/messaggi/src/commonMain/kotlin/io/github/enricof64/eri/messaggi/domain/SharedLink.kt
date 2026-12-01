// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** What a bridge itself says about a link or a shared post: title, caption, thumbnail, canonical URL.
 *
 * Read from the event content only (SPEC §720): no request to the homeserver's `preview_url` and none to the linked
 * site, so the phone (and the server) learn nothing more than the bridge already put in the room. [imageMxc] is a file
 * the homeserver already stores. [kind] tells a post/reel shared inside a chat apart from an ordinary linked page.
 */
@Serializable
data class SharedLink(
    val url: String,
    val kind: Kind = Kind.LINK,
    val title: String? = null,
    val description: String? = null,
    val imageMxc: String? = null,
    val siteName: String? = null,
) {
    @Serializable
    enum class Kind { LINK, POST, REEL }

    /** True when the link is on Instagram (the card then says «Apri su Instagram»). */
    val isInstagram: Boolean get() = hostOf(url).let { it == "instagram.com" || it.endsWith(".instagram.com") }
}

private const val MAX_TITLE = 160
private const val MAX_DESCRIPTION = 400
private const val MAX_URL = 2000

internal fun hostOf(url: String): String =
    url.substringAfter("://", "").substringBefore('/').substringBefore('?').substringBefore('#')
        .substringAfterLast('@').substringBefore(':').lowercase()

private fun JsonObject.text(key: String): String? =
    (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()?.takeIf { it.isNotEmpty() }

private fun safeUrl(raw: String?): String? {
    val u = raw?.trim() ?: return null
    if (u.length > MAX_URL) return null
    val lower = u.lowercase()
    if (!(lower.startsWith("https://") || lower.startsWith("http://"))) return null
    return u.takeIf { hostOf(it).contains('.') }
}

/**
 * A link card carried by the event itself, or `null` for an ordinary message.
 *
 * Two shapes (both written by the mautrix bridges, see SPEC §720):
 *  - **Shared post / reel / story** (`m.image`, `m.video`, or `m.text` without a thumbnail): `external_url` plus
 *    `com.beeper.meta.full_post_title` / `fi.mau.instagram.xma_fetch_status` / `com.beeper.unresolved_media`. [body]
 *    is the plain text of the card (title, subtitle, caption, URL), so it is split instead of shown twice.
 *    A reel is `unresolved_media.media_type == "video"` or a `/reel/` URL.
 *  - **Link preview** (`m.text`): the first `com.beeper.linkpreviews` entry (`og:*`).
 */
fun parseSharedLink(msgtype: String, content: JsonObject, body: String): SharedLink? {
    val external = safeUrl(content.text("external_url"))
    val unresolved = content["com.beeper.unresolved_media"] as? JsonObject
    val xma = content.text("fi.mau.instagram.xma_fetch_status")
    val fullTitle = content.text("com.beeper.meta.full_post_title")
    if (external != null && (fullTitle != null || unresolved != null || xma != null || hostOf(external).endsWith("instagram.com"))) {
        val isReel = unresolved?.text("media_type") == "video" || Regex("/reels?/").containsMatchIn(external.substringBefore('?'))
        val info = content["info"] as? JsonObject
        val image = when (msgtype) {
            "m.image" -> content.text("url")
            "m.video" -> info?.text("thumbnail_url")
            else -> null
        }?.takeIf { it.startsWith("mxc://") }
        val (title, description) = splitCardBody(body, external, fullTitle)
        return SharedLink(
            url = external, kind = if (isReel) SharedLink.Kind.REEL else SharedLink.Kind.POST,
            title = title, description = description, imageMxc = image, siteName = "Instagram".takeIf { hostOf(external).endsWith("instagram.com") },
        )
    }
    if (msgtype == "m.text") {
        val first = (content["com.beeper.linkpreviews"] as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
        val url = safeUrl(first.text("matched_url") ?: first.text("og:url") ?: first.text("canonical_url")) ?: return null
        val title = first.text("og:title")?.take(MAX_TITLE)
        val description = first.text("og:description")?.take(MAX_DESCRIPTION)
        val image = first.text("og:image")?.takeIf { it.startsWith("mxc://") }
        if (title == null && description == null && image == null) return null
        return SharedLink(url, SharedLink.Kind.LINK, title, description, image, first.text("og:site_name"))
    }
    return null
}

/** Title and the rest of an XMA body: the lines, minus the canonical URL line the bridge appends. */
internal fun splitCardBody(body: String, url: String, fullTitle: String?): Pair<String?, String?> {
    val bare = url.substringBefore('?').trimEnd('/')
    val lines = body.lines().map { it.trim() }.filter { it.isNotEmpty() && it.substringBefore('?').trimEnd('/') != bare }
    val title = (fullTitle ?: lines.firstOrNull())?.take(MAX_TITLE)
    val rest = lines.filter { it != title && it != fullTitle }.joinToString("\n").take(MAX_DESCRIPTION).takeIf { it.isNotBlank() }
    return title to rest
}
