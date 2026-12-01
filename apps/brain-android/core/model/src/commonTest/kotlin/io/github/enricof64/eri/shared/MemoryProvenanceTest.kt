// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryPatch
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.shared.model.MemoryReview
import kotlinx.serialization.builtins.ListSerializer
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §166: the `provenance` mem0-api attaches to a memory, read by the app. */
class MemoryProvenanceTest {

    private val items = BrainJson.decodeFromString(ListSerializer(MemoryItem.serializer()), """[
        {"id":"m1","memory":"La cauzione è di 1.800 €","user_id":"alice","updated_at":"2026-10-01",
         "provenance":{"kind":"conversation","said_by":null,"conversation_id":"c-9","status":"conflict","needs_review":true,
           "conflicts":[{"doc_id":"d1","title":"Contratto%20affitto.pdf","page":4,"memory_value":"1.800 €","document_value":"euro 1.500,00"}]}},
        {"id":"m2","memory":"Il mutuo dura 240 mesi","updated_at":"2026-11-05",
         "provenance":{"kind":"document","doc_id":"/dav/Offerta.pdf","title":"Offerta.pdf","page":2,"confidence":0.93}},
        {"id":"m3","memory":"Ama il jazz","provenance":{"kind":"conversation","said_by":"assistant","confirmed_at":"2026-11-06T10:00:00+00:00"}},
        {"id":"m4","memory":"vecchio server"}
    ]""")

    @Test fun labelsBadgesAndConflict() {
        val (m1, m2, m3, m4) = items
        assertEquals("da una chat", MemoryProvenanceUi.sourceLabel(m1))
        assertEquals("in conflitto", MemoryProvenanceUi.badge(m1))
        assertEquals("In conflitto con «Contratto affitto.pdf» p. 4: la memoria dice 1.800 €, il documento euro 1.500,00",
            MemoryProvenanceUi.conflictLine(m1))
        assertEquals("dal documento «Offerta.pdf» p. 2", MemoryProvenanceUi.sourceLabel(m2))
        assertNull(MemoryProvenanceUi.badge(m2))
        assertEquals(93, MemoryProvenanceUi.confidencePct(m2))
        assertEquals("/dav/Offerta.pdf", MemoryProvenanceUi.documentId(m2))
        assertNull(MemoryProvenanceUi.documentId(m1))
        assertEquals("confermato", MemoryProvenanceUi.badge(m3))
        assertEquals("fonte sconosciuta", MemoryProvenanceUi.sourceLabel(m4))     // older server: no provenance
        assertNull(MemoryProvenanceUi.badge(m4))
    }

    @Test fun reviewOrderAndConfirm() {
        assertEquals(listOf("m1", "m2"), MemoryProvenanceUi.sortReview(listOf(items[1], items[0])).map { it.id })
        assertEquals(listOf("m1", "m2", "m3"), MemoryProvenanceUi.sortReview(listOf(items[2], items[1], items[0])).map { it.id })
        val done = MemoryProvenanceUi.confirmed(items[0], "2026-11-06")
        assertFalse(MemoryProvenanceUi.hasConflict(done))
        assertTrue(MemoryProvenanceUi.isConfirmed(done))
        assertEquals("confermato", MemoryProvenanceUi.badge(done))
        val r = BrainJson.decodeFromString(MemoryReview.serializer(), """{"results":[{"id":"x","memory":"y"}],"counts":{"conflicts":0,"unconfirmed":1}}""")
        assertEquals(1, r.counts["unconfirmed"])
    }

    @Test fun correctionSendsConfirm() {
        assertEquals("""{"text":"nuovo","confirm":true}""", BrainJson.encodeToString(MemoryPatch.serializer(), MemoryPatch("nuovo", true)))
    }
}
