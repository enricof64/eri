// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.text.CitationMarkers
import io.github.enricof64.eri.shared.text.CitationMarkers.Piece
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseChatMarkdown
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Inline citation markers and the wire of the sources (SPEC §37.1). */
class CitationsTest {

    private val S = CitationMarkers.START
    private val E = CitationMarkers.END

    @Test fun knownMarkersBecomeTokensUnknownOnesStayText() {
        val marked = CitationMarkers.mark("Il pane lievita [1][2], la pizza no [7].", setOf(1, 2))
        assertEquals("Il pane lievita ${S}1$E${S}2$E, la pizza no [7].", marked)
        assertEquals(
            listOf(Piece.Text("Il pane lievita "), Piece.Cite(1), Piece.Cite(2), Piece.Text(", la pizza no [7].")),
            CitationMarkers.pieces(marked),
        )
        assertEquals(listOf(1, 2), CitationMarkers.cited("a [2] b [1] c [2]", setOf(1, 2)).sorted())
        assertEquals(listOf(2, 1), CitationMarkers.cited("a [2] b [1] c [2]", setOf(1, 2)))
    }

    @Test fun markersInCodeAreLeftAlone() {
        val md = "Vedi `arr[1]` e ``x[2]`` qui [1].\n```kotlin\nval a = b[1]\n```\nfine [2]"
        val marked = CitationMarkers.mark(md, setOf(1, 2))
        assertEquals("Vedi `arr[1]` e ``x[2]`` qui ${S}1$E.\n```kotlin\nval a = b[1]\n```\nfine ${S}2$E", marked)
        val blocks = parseChatMarkdown(marked)
        assertEquals("val a = b[1]", assertIs<MdBlock.Code>(blocks[1]).text)
        // an unmatched backtick does not hide the rest of the line
        assertEquals("a ` b ${S}1$E", CitationMarkers.mark("a ` b [1]", setOf(1)))
    }

    @Test fun nothingKnownChangesNothing() {
        val md = "Testo [1] e [link](https://x.org)"
        assertEquals(md, CitationMarkers.mark(md, emptySet()))
        assertEquals(listOf(Piece.Text(md)), CitationMarkers.pieces(md))
        // a numbered markdown link to a known source is the chip (its URL is the source's)
        assertEquals("a ${S}1$E b", CitationMarkers.mark("a [1](https://x.org/p) b", setOf(1)))
    }

    @Test fun sourcesDecodeFromTheHistoryAndTolerateUnknownFields() {
        val page = BrainJson.decodeFromString(ConversationPage.serializer(), """
            {"conversation":{"id":"c1"},"messages":[
              {"id":"m1","role":"assistant","content":"Pane [1] e bolletta [2].","sources":[
                {"n":1,"kind":"web","title":"Ricetta","url":"https://example.org/p","domain":"example.org","read":true,"favicon":"x"},
                {"n":2,"kind":"brain","title":"Bolletta","doc_id":"paperless:12","source":"paperless",
                 "link":"https://paperless.example/documents/12/details","user_id":"alice","score":0.9}]},
              {"id":"m0","role":"user","content":"ciao"}]}
        """.trimIndent())
        val (web, doc) = page.messages[0].sources
        assertEquals(ChatSource(n = 1, kind = "web", title = "Ricetta", url = "https://example.org/p", domain = "example.org", read = true), web)
        assertTrue(doc.isBrain)
        assertEquals("paperless:12", doc.docId)
        assertEquals("alice", doc.userId)
        assertNull(doc.url)
        assertEquals(emptyList<ChatSource>(), page.messages[1].sources)
        // a minimal source still decodes
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"x","sources":[{"n":3}]}""")
        assertEquals(ChatSource(n = 3), m.sources.single())
    }

    @Test fun sourcesComeWithDone() {
        val done = assertIs<ServerMessage.Done>(WsCodec.decodeServer(
            """{"type":"done","turn_id":"t1","message_id":"m1","sources":[{"n":1,"kind":"web","title":"T","url":"https://a.it","domain":"a.it"}]}"""))
        assertEquals("https://a.it", done.sources.single().url)
        assertEquals(emptyList<ChatSource>(), assertIs<ServerMessage.Done>(WsCodec.decodeServer("""{"type":"done","turn_id":"t1"}""")).sources)
        val delta = assertIs<ServerMessage.ReasoningDelta>(WsCodec.decodeServer("""{"type":"reasoning_delta","turn_id":"t1","id":"r1","delta":"…"}"""))
        assertEquals("r1", delta.id)
    }

    @Test fun chatPrefsDefaultToShowingTheThought() {
        assertEquals(true, BrainJson.decodeFromString(ChatPrefs.serializer(), "{}").showThinking)
        assertEquals(false, BrainJson.decodeFromString(ChatPrefs.serializer(), """{"show_thinking":false,"x":1}""").showThinking)
    }
}
