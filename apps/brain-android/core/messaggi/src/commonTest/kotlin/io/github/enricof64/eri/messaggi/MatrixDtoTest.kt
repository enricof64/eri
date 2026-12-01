// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.extractMatrixToPillPairs
import io.github.enricof64.eri.messaggi.data.mentionDisplayPairs
import io.github.enricof64.eri.messaggi.data.mentionMessageContent
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * "@" mention support (feature request: ERI Messaggi had zero mention support before this — no
 * "mention"/"m.mentions" anywhere in the module). The shapes below are verified against
 * mautrix-whatsapp's own bridgev2 source, read live off GitHub for this feature (2026-11-10), not
 * guessed from the Matrix spec alone:
 *  - RECEIVE: `pkg/msgconv/from-whatsapp.go`'s `addMentions` always writes the SAME resolved
 *    `displayname` into both the plain-text `body` (replacing the WhatsApp `"@<number>"` token,
 *    dropping the `@`) and a `formatted_body` matrix.to pill (keeping the `@` out of the anchor
 *    text too) — so a real incoming mention's pill inner text is always the exact literal
 *    substring already in `body`, with no leading `@`.
 *  - SEND: `pkg/msgconv/from-matrix.go`'s `convertPill` reads `formatted_body`'s pills to build
 *    the outgoing WhatsApp message — `m.mentions.user_ids` ALONE, with no pill, is never walked
 *    for a real WhatsApp mention; `m.mentions` only acts as an allow-list filter on pills that DO
 *    exist. Both are still sent (see [mentionMessageContent]'s own doc for why).
 */
class MatrixDtoTest {

    // ── [extractMatrixToPillPairs] / [JsonObject.mentionDisplayPairs] (RECEIVE) ──

    @Test fun extractsUserIdAndTextFromAMatrixToPill() {
        val html = """Ciao <a href="https://matrix.to/#/@marco:example.org">Marco</a>, tutto bene?"""
        assertEquals(listOf("@marco:example.org" to "Marco"), extractMatrixToPillPairs(html))
    }

    @Test fun extractsMultiplePillsInOrder() {
        val html = """<a href="https://matrix.to/#/@bob:example.org">Bob</a> e <a href="https://matrix.to/#/@alice:example.org">Alice</a>"""
        assertEquals(
            listOf("@bob:example.org" to "Bob", "@alice:example.org" to "Alice"),
            extractMatrixToPillPairs(html),
        )
    }

    @Test fun unescapesHtmlEntitiesInThePillText() {
        val html = """<a href="https://matrix.to/#/@team:example.org">Team &amp; Cantina</a>"""
        assertEquals(listOf("@team:example.org" to "Team & Cantina"), extractMatrixToPillPairs(html))
    }

    @Test fun deduplicatesRepeatedPillsForTheSameId() {
        val html = """<a href="https://matrix.to/#/@bob:example.org">Bob</a> ... <a href="https://matrix.to/#/@bob:example.org">Bob</a>"""
        assertEquals(listOf("@bob:example.org" to "Bob"), extractMatrixToPillPairs(html))
    }

    private fun mentionContent(formattedBody: String? = null, mentionedUserIds: List<String>? = null) = buildJsonObject {
        put("msgtype", "m.text")
        put("body", "placeholder")
        if (formattedBody != null) {
            put("format", "org.matrix.custom.html")
            put("formatted_body", formattedBody)
        }
        if (mentionedUserIds != null) {
            putJsonObject("m.mentions") { put("user_ids", JsonArray(mentionedUserIds.map { JsonPrimitive(it) })) }
        }
    }

    /** `content["m.mentions"]["user_ids"]` as a plain `List<String>` — a test-only helper so each
     * [mentionMessageContent] assertion below reads as one line, not a three-deep cast chain. */
    private fun JsonObject.mentionUserIds(): List<String> =
        (this["m.mentions"] as JsonObject)["user_ids"].let { it as JsonArray }.map { it.jsonPrimitive.content }

    @Test fun readsThePillWhenBothMMentionsAndAPillArePresent() {
        // The real, always-both shape `addMentions` produces.
        val content = mentionContent(
            formattedBody = """Ciao <a href="https://matrix.to/#/@marco:example.org">Marco</a>""",
            mentionedUserIds = listOf("@marco:example.org"),
        )
        assertEquals(listOf("@marco:example.org" to "Marco"), content.mentionDisplayPairs())
    }

    @Test fun fallsBackToTheBareUserIdWhenMMentionsHasNoMatchingPill() {
        // Defensive fallback only (see this file's own class doc) — not the shape a real
        // mautrix-whatsapp message ever actually carries.
        val content = mentionContent(mentionedUserIds = listOf("@ghost:example.org"))
        assertEquals(listOf("@ghost:example.org" to "@ghost:example.org"), content.mentionDisplayPairs())
    }

    @Test fun readsThePillAloneWithNoMMentionsKeyAtAll() {
        val content = mentionContent(formattedBody = """<a href="https://matrix.to/#/@marco:example.org">Marco</a>""")
        assertEquals(listOf("@marco:example.org" to "Marco"), content.mentionDisplayPairs())
    }

    @Test fun ignoresFormattedBodyWhenFormatIsNotHtml() {
        val content = buildJsonObject {
            put("msgtype", "m.text")
            put("body", "plain")
            put("formatted_body", """<a href="https://matrix.to/#/@marco:example.org">Marco</a>""")
        }
        assertEquals(emptyList(), content.mentionDisplayPairs())
    }

    @Test fun plainMessageWithNoMentionAtAllHasNoPairs() {
        assertEquals(emptyList(), mentionContent().mentionDisplayPairs())
    }

    // ── [mentionMessageContent] (SEND) ──

    @Test fun emptyMentionsKeepsTheExactPlainTextPayloadShape() {
        val content = mentionMessageContent("ciao a tutti", emptyList())
        assertEquals(setOf("msgtype", "body"), content.keys)
        assertEquals("m.text", content["msgtype"]?.jsonPrimitive?.content)
        assertEquals("ciao a tutti", content["body"]?.jsonPrimitive?.content)
    }

    @Test fun oneMentionAddsBothMMentionsAndAMatrixToPill() {
        val content = mentionMessageContent("Ciao @Marco, tutto ok?", listOf("@marco:example.org" to "@Marco"))
        assertEquals("org.matrix.custom.html", content["format"]?.jsonPrimitive?.content)
        val html = content["formatted_body"]?.jsonPrimitive?.content.orEmpty()
        assertTrue(html.contains("""<a href="https://matrix.to/#/@marco:example.org">@Marco</a>"""))
        assertEquals(listOf("@marco:example.org"), content.mentionUserIds())
        // Plain `body` is untouched — a non-HTML client still sees the exact typed text.
        assertEquals("Ciao @Marco, tutto ok?", content["body"]?.jsonPrimitive?.content)
    }

    @Test fun multipleMentionsAllAppearInMMentionsUserIds() {
        val content = mentionMessageContent(
            "Ciao @Bob e @Alice",
            listOf("@bob:example.org" to "@Bob", "@alice:example.org" to "@Alice"),
        )
        assertEquals(listOf("@bob:example.org", "@alice:example.org"), content.mentionUserIds())
    }

    @Test fun duplicateUserIdsAreDeduplicated() {
        val content = mentionMessageContent(
            "Ciao @Marco, ancora @Marco",
            listOf("@marco:example.org" to "@Marco", "@marco:example.org" to "@Marco"),
        )
        assertEquals(listOf("@marco:example.org"), content.mentionUserIds())
    }

    @Test fun htmlSpecialCharactersInTheBodyAreEscaped() {
        val content = mentionMessageContent("<script> & @Marco", listOf("@marco:example.org" to "@Marco"))
        val html = content["formatted_body"]?.jsonPrimitive?.content.orEmpty()
        assertTrue(html.contains("&lt;script&gt;"))
        assertTrue(html.contains("&amp;"))
    }
}
