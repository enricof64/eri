// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import io.github.enricof64.eri.messaggi.data.str
import kotlinx.serialization.json.JsonObject

/** msgtypes that carry a file and can have a caption (SPEC §697). */
private val CAPTIONABLE = setOf("m.image", "m.video", "m.audio", "m.file")

/**
 * The caption of a media event, per the Matrix rule (spec 1.10): when `filename` is present AND differs from
 * `body`, `body` is the caption (shown under the media) and `filename` is the file name. When `filename` is
 * absent or equal to `body`, `body` is just the file name and there is no caption. If `format` is
 * `org.matrix.custom.html` and a `formatted_body` exists, the caption is its plain-text rendering
 * ([htmlToPlainText]: tags dropped, nothing is ever interpreted, so it is safe by construction).
 * Null for any other msgtype.
 */
fun mediaCaption(msgtype: String, content: JsonObject, body: String): String? {
    if (msgtype !in CAPTIONABLE) return null
    val filename = content.str("filename")?.takeIf { it.isNotBlank() } ?: return null
    if (filename == body || body.isBlank()) return null
    val html = content.str("formatted_body")?.takeIf { content.str("format") == "org.matrix.custom.html" && it.isNotBlank() }
    return (html?.let(::htmlToPlainText)?.takeIf { it.isNotBlank() } ?: body).trim()
}

private val ENTITIES = mapOf("&amp;" to "&", "&lt;" to "<", "&gt;" to ">", "&quot;" to "\"", "&#39;" to "'", "&apos;" to "'", "&nbsp;" to " ")
private val BLOCK_TAGS = Regex("""(?i)<\s*(br|/p|/div|/li|/h[1-6]|/tr)\b[^>]*>""")
private val LINK = Regex("""(?is)<a\s[^>]*href\s*=\s*["']([^"']*)["'][^>]*>(.*?)</a>""")
private val ANY_TAG = Regex("""<[^>]*>""")

/** Plain text of a small HTML fragment (a `formatted_body`): block ends become newlines, a link keeps its target
 * when the visible text differs («text (https://…)», http/https only), every other tag is dropped, entities are
 * decoded. Never executes or renders markup. */
fun htmlToPlainText(html: String): String {
    var s = LINK.replace(html) { m ->
        val href = m.groupValues[1].trim()
        val text = ANY_TAG.replace(m.groupValues[2], "").trim()
        val safe = href.startsWith("https://") || href.startsWith("http://")
        if (safe && text != href && text.isNotEmpty()) "$text ($href)" else if (safe && text.isEmpty()) href else text
    }
    s = BLOCK_TAGS.replace(s, "\n")
    s = ANY_TAG.replace(s, "")
    for ((k, v) in ENTITIES) s = s.replace(k, v)
    return s.lines().joinToString("\n") { it.trimEnd() }.replace(Regex("\n{3,}"), "\n\n").trim()
}
