// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.model.ClientMessage
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class AttachmentRulesTest {
    private fun att(uri: String, size: Long? = 10, name: String = uri) = PendingAttachment(uri, uri, name, "text/plain", size)

    @Test fun smallFileIsOneMessageWithStandardBase64() {
        val m = AttachmentRules.messages("t", AttachmentBytes("a.txt", "text/plain", "hello!?".encodeToByteArray())).single()
        assertIs<ClientMessage.File>(m)
        // the same text java.util.Base64 gives (standard alphabet, padded): Android sends this exact string
        assertEquals("aGVsbG8hPw==", m.dataB64)
    }

    @Test fun bigFileIsStartChunksEnd() {
        val bytes = ByteArray(AttachmentRules.CHUNK_BYTES * 2 + 5) { it.toByte() }
        val ms = AttachmentRules.messages("t", AttachmentBytes("big.bin", "application/octet-stream", bytes))
        assertIs<ClientMessage.FileStart>(ms.first())
        assertEquals(bytes.size.toLong(), (ms.first() as ClientMessage.FileStart).size)
        assertEquals(3, ms.filterIsInstance<ClientMessage.FileChunk>().size)
        assertIs<ClientMessage.FileEnd>(ms.last())
        @OptIn(kotlin.io.encoding.ExperimentalEncodingApi::class)
        val back = ms.filterIsInstance<ClientMessage.FileChunk>().flatMap { kotlin.io.encoding.Base64.Default.decode(it.dataB64).toList() }
        assertContentEquals(bytes, back.toByteArray())
    }

    @Test fun exactlyAtTheSingleMessageLimitStaysOneMessage() {
        assertEquals(1, AttachmentRules.messages("t", AttachmentBytes("a", "x/y", ByteArray(AttachmentRules.SINGLE_MESSAGE_BYTES))).size)
        assertTrue(AttachmentRules.messages("t", AttachmentBytes("a", "x/y", ByteArray(AttachmentRules.SINGLE_MESSAGE_BYTES + 1))).size > 1)
    }

    @Test fun addKeepsAtMostFiveSkipsDuplicatesAndTooBig() {
        var cur = emptyList<PendingAttachment>()
        val r1 = AttachmentRules.add(cur, listOf(att("1"), att("1"), att("2"), att("big", AttachmentRules.MAX_BYTES + 1)))
        assertEquals(listOf("1", "2"), r1.list.map { it.id })
        assertEquals(setOf(AttachmentRules.Issue.TOO_BIG), r1.issues)
        cur = r1.list
        val r2 = AttachmentRules.add(cur, listOf(att("3"), att("4"), att("5"), att("6")))
        assertEquals(5, r2.list.size)
        assertEquals(setOf(AttachmentRules.Issue.TOO_MANY), r2.issues)
        assertEquals(AttachmentRules.Added(r2.list, emptySet()), AttachmentRules.add(r2.list, emptyList()))
    }

    @Test fun exactlyFiftyMegabytesIsAccepted() {
        assertTrue(AttachmentRules.add(emptyList(), listOf(att("x", AttachmentRules.MAX_BYTES))).issues.isEmpty())
    }

    @Test fun imagesAreToldFromFilesInHistory() {
        assertEquals("image", PendingAttachment("i", "u", "p.jpg", "image/jpeg", 1).toHistory().kind)
        assertEquals("file", att("f").toHistory().kind)
    }

    @Test fun serverLimitsReplaceTheConstantsAndFallBack() {
        try {
            AttachmentRules.configure(2, 10L)
            val r = AttachmentRules.add(emptyList(), listOf(att("a"), att("b"), att("c"), att("big", 11L)))
            assertEquals(2, r.list.size)
            assertEquals(setOf(AttachmentRules.Issue.TOO_MANY, AttachmentRules.Issue.TOO_BIG), r.issues)
            AttachmentRules.configure(null, 0L)
            assertEquals(AttachmentRules.MAX_FILES, AttachmentRules.maxFiles)
            assertEquals(AttachmentRules.MAX_BYTES, AttachmentRules.maxBytes)
        } finally { AttachmentRules.configure(null, null) }
    }
}

class AttachmentReadGuardTest {
    @Test fun anOversizedFileIsRefusedBeforeItIsLoaded() {
        assertEquals(AttachmentRules.ReadCheck.TOO_BIG, AttachmentRules.checkReadable(51L * 1024 * 1024, limit = 50L * 1024 * 1024))
        assertEquals(AttachmentRules.ReadCheck.OK, AttachmentRules.checkReadable(50L * 1024 * 1024, limit = 50L * 1024 * 1024))
        assertEquals(AttachmentRules.ReadCheck.OK, AttachmentRules.checkReadable(0, limit = 10))
    }

    @Test fun aMissingFileIsUnreadableNotTooBig() {
        assertEquals(AttachmentRules.ReadCheck.UNREADABLE, AttachmentRules.checkReadable(null, limit = 10))
        assertEquals(AttachmentRules.ReadCheck.UNREADABLE, AttachmentRules.checkReadable(-1, limit = 10))
    }

    @Test fun aPickerThatCannotLimitIsCappedButStillTellsTooMany() {
        val (kept, surplus) = AttachmentRules.capPicked(listOf("a", "b", "c", "d", "e"), room = 2)
        assertEquals(listOf("a", "b", "c"), kept)
        assertEquals(listOf("d", "e"), surplus)
        val items = kept.map { PendingAttachment(it, it, it, "text/plain", 1) }
        assertEquals(setOf(AttachmentRules.Issue.TOO_MANY), AttachmentRules.add(emptyList(), items.take(1)).issues + AttachmentRules.add(List(AttachmentRules.maxFiles - 2) { PendingAttachment("x$it", "x$it", "x", "text/plain", 1) }, items).issues)
    }

    @Test fun withinRoomNothingIsDropped() {
        val (kept, surplus) = AttachmentRules.capPicked(listOf("a", "b"), room = 5)
        assertEquals(listOf("a", "b"), kept)
        assertEquals(emptyList(), surplus)
        assertEquals(listOf("a"), AttachmentRules.capPicked(listOf("a", "b"), room = 0).first.take(1))
    }
}
