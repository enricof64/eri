// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Artifact refs on archived messages and on the WebSocket (SPEC §18.1). Field names written by hand on purpose. */
class ArtifactModelsTest {

    @Test fun assistantMessageCarriesRefs() {
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"m2","role":"assistant","content":"Here it is",
            "artifacts":[{"id":"a1","version":2,"type":"mermaid","title":"Garden plan"},
                         {"id":"a2","version":1,"type":"code","title":"Sorter","language":"kotlin","future_field":true}]}""")
        assertEquals(listOf("a1", "a2"), m.artifacts.map { it.id })
        assertEquals(2, m.artifacts[0].version)
        assertEquals(ArtifactType.MERMAID, m.artifacts[0].kind)
        assertEquals("kotlin", m.artifacts[1].language)
        assertNull(m.artifacts[0].conversationId)
    }

    @Test fun messagesWithoutArtifactsStillDecode() {
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"m1","role":"user","content":"hi"}""")
        assertTrue(m.artifacts.isEmpty())
    }

    @Test fun artifactEvent() {
        val e = WsCodec.decodeServer("""{"type":"artifact","turn_id":"t1","artifact":{"id":"a1","version":3,"type":"chart",
            "title":"Rainfall","language":null,"conversation_id":"c1"}}""")
        assertIs<ServerMessage.ArtifactStored>(e)
        assertEquals("t1", e.turnId)
        assertEquals("c1", e.artifact.conversationId)
        assertEquals(3, e.artifact.version)
        assertEquals(ArtifactType.CHART, e.artifact.kind)
    }

    @Test fun doneListsTheTurnsArtifacts() {
        val d = WsCodec.decodeServer("""{"type":"done","turn_id":"t1","conversation_id":"c1","message_id":"m9",
            "artifacts":[{"id":"a1","version":3,"type":"chart","title":"Rainfall","conversation_id":"c1"}]}""")
        assertIs<ServerMessage.Done>(d)
        assertEquals(listOf("a1"), d.artifacts.map { it.id })
        val plain = WsCodec.decodeServer("""{"type":"done","turn_id":"t2"}""")
        assertIs<ServerMessage.Done>(plain)
        assertTrue(plain.artifacts.isEmpty())
    }

    @Test fun unknownTypeIsKeptAsString() {
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"m","artifacts":[{"id":"a","type":"hologram"}]}""")
        assertEquals("hologram", m.artifacts.single().type)
        assertNull(m.artifacts.single().kind)
    }

    @Test fun officeRefsDecodeAndUnknownTypesStillFallBack() {
        for ((wire, kind) in listOf("docx" to ArtifactType.DOCX, "xlsx" to ArtifactType.XLSX, "PPTX" to ArtifactType.PPTX)) {
            val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"m","artifacts":[{"id":"a","version":1,"type":"$wire","title":"File"}]}""")
            assertEquals(kind, m.artifacts.single().kind)
        }
        assertNull(ArtifactType.fromWire("odt"))
        assertNull(ArtifactType.fromWire(null))
    }

    @Test fun sentFileRefDecodesWithItsExtraKeys() {
        // SPEC §867: a file ERI hands over; the ref also carries name, size, mime and preview (unknown to the app, ignored)
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"m","artifacts":[{"id":"a","version":1,"type":"file","title":"Verbale.pdf","name":"Verbale.pdf","size":1234,"mime":"application/pdf","preview":true}]}""")
        assertEquals(ArtifactType.FILE, m.artifacts.single().kind)
        assertEquals("Verbale.pdf", m.artifacts.single().title)
    }

    @Test fun pdfRefDecodes() {
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"m","artifacts":[{"id":"a","version":1,"type":"pdf","title":"Report"}]}""")
        assertEquals(ArtifactType.PDF, m.artifacts.single().kind)
    }
}
