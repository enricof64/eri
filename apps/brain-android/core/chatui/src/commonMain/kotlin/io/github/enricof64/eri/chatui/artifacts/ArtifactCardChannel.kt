// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * The channel OUT of an OpenUI card (#354), without any JavaScript bridge.
 *
 * At the top of a WebView the card's own script (server: render.py UI_BOOT,
 * nonce'd) cannot postMessage to the app, so a tapped follow-up NAVIGATES to
 * `https://artifact.invalid/__eri/card?m=<json>`. The navigation is refused
 * like every other ([ArtifactSandbox.isAllowedNavigation]); the URL is
 * only read, and only when ALL of these hold:
 * - the artifact shown is a `ui` card (never an `html` artifact, which runs
 *   the model's own script) and the navigation is the main frame's, from a tap
 *   ([parse]'s `fromGesture`);
 * - the message is exactly `{eri: "card/1", type: "followup", text}`, the text
 *   at most [MAX_TEXT] characters AND one of the follow-ups the server froze
 *   in the page ([followupsIn]); or `{eri, type: "action", id, form}` with
 *   the id of one of the page's frozen actions ([actionsIn]) and at most
 *   [MAX_FIELDS] short string fields;
 * - the [Limiter] lets it through (one per second, six per minute).
 * A follow-up is then sent as the person's next message. An action only
 * becomes `POST /v1/artifacts/{id}/action`: the server checks it again and
 * makes it an approval request. The card never runs anything.
 */
object ArtifactCardChannel {

    const val PREFIX = "${ArtifactSandbox.BASE_URL}__eri/card?m="
    const val PROTOCOL = "card/1"
    const val MAX_TEXT = 300
    const val MAX_URL = 4096
    const val MAX_FIELDS = 4
    const val MAX_FIELD = 200
    private val ACTION_ID = Regex("^a[1-9][0-9]?$")
    private val FIELD = Regex("^[a-z_]{1,20}$")

    sealed interface Message {
        data class FollowUp(val text: String) : Message
        data class Action(val id: String, val form: Map<String, String>) : Message
    }

    private val json = Json { isLenient = false }

    private fun norm(s: String) = s.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")

    private fun pageData(html: String): JsonObject? {
        val start = html.indexOf("id=\"artifact-data\">").takeIf { it >= 0 } ?: return null
        val from = start + "id=\"artifact-data\">".length
        val end = html.indexOf("</script>", from).takeIf { it > from } ?: return null
        return runCatching { json.parseToJsonElement(html.substring(from, end)) as? JsonObject }.getOrNull()
    }

    /** The follow-ups the server froze in the viewer page (its `artifact-data` JSON). */
    fun followupsIn(html: String): List<String> =
        (pageData(html)?.get("followups") as? JsonArray).orEmpty()
            .mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content?.let(::norm) }.take(4)

    /** The ids of the actions the server froze in the viewer page. */
    fun actionsIn(html: String): List<String> =
        (pageData(html)?.get("actions") as? JsonArray).orEmpty()
            .mapNotNull { ((it as? JsonObject)?.get("id") as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
            .filter { ACTION_ID.matches(it) }

    /** A validated message, or null (anything else: just a refused navigation). */
    fun parse(
        url: String?, artifactType: String, fromGesture: Boolean, mainFrame: Boolean,
        followups: List<String>, actions: List<String> = emptyList(),
    ): Message? {
        if (artifactType != "ui" || !fromGesture || !mainFrame) return null
        if (url == null || url.length > MAX_URL || !url.startsWith(PREFIX)) return null
        val raw = PercentDecoder.decode(url.removePrefix(PREFIX)) ?: return null
        val obj = runCatching { json.parseToJsonElement(raw) as? JsonObject }.getOrNull() ?: return null
        fun str(k: String) = (obj[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
        if (str("eri") != PROTOCOL) return null
        if (str("type") == "action") {
            if (obj.keys != setOf("eri", "type", "id", "form")) return null
            val id = str("id")?.takeIf { ACTION_ID.matches(it) && it in actions } ?: return null
            val f = obj["form"] as? JsonObject ?: return null
            if (f.size > MAX_FIELDS) return null
            val form = f.mapValues { (k, v) ->
                val s = (v as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (!FIELD.matches(k) || s == null || s.length > MAX_FIELD) return null
                s
            }
            return Message.Action(id, form)
        }
        if (obj.keys != setOf("eri", "type", "text") || str("type") != "followup") return null
        val text = str("text")?.takeIf { it.length <= MAX_TEXT }?.let(::norm) ?: return null
        return if (text.isNotEmpty() && text in followups) Message.FollowUp(text) else null
    }

    /** One message per [minMs], at most [perMinute] in a minute. */
    class Limiter(private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() }, private val minMs: Long = 1000, private val perMinute: Int = 6) {
        private val hits = ArrayDeque<Long>()

        fun allow(): Boolean {
            val t = now()
            while (hits.isNotEmpty() && t - hits.first() >= 60_000) hits.removeFirst()
            if (hits.isNotEmpty() && t - hits.last() < minMs) return false
            if (hits.size >= perMinute) return false
            hits.addLast(t)
            return true
        }
    }
}

/**
 * `URLDecoder.decode` without the JVM: `%XX` as UTF-8 bytes and a `+` as a space (what Android always did; the card page writes
 * `encodeURIComponent`, which never emits a raw `+`); null on a malformed sequence.
 */
internal object PercentDecoder {
    fun decode(s: String): String? {
        val out = ArrayList<Byte>(s.length)
        var i = 0
        while (i < s.length) {
            val ch = s[i]
            if (ch == '%') {
                if (i + 2 >= s.length) return null
                val hex = s.substring(i + 1, i + 3)
                if (!hex.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' }) return null
                val v = hex.toInt(16)
                out.add(v.toByte()); i += 3
            } else if (ch == '+') {
                out.add(' '.code.toByte()); i++
            } else {
                val b = ch.toString().encodeToByteArray()
                for (x in b) out.add(x)
                i++
            }
        }
        return try { out.toByteArray().decodeToString(throwOnInvalidSequence = true) } catch (_: Exception) { null }
    }
}
