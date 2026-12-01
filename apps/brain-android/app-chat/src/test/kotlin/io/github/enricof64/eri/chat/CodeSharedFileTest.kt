// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.SharedDownloads
import io.github.enricof64.eri.chat.conversation.SharedFile
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// SPEC §137: the «File condiviso» card of ERI Code (parity with the web, tests/code-shared.test.mjs). Fictional data only.
class CodeSharedFileTest {
    private val sid = "c0ffee00c0ffee00c0ffee00c0ffee00"
    private fun card(fid: String = "0123456789ab", name: String = "app-foss-release.apk", session: String? = sid) = ChatStep(
        id = "share-$fid", kind = ChatStep.SHARED_FILE, name = name, fileId = fid, session = session,
        size = 12_900_000, mime = SharedFile.APK_MIME, note = "release", status = "ok")

    @Test fun theStepParsesFromTheRunnersJson() {
        val s = BrainJson.decodeFromString(ChatStep.serializer(), """{"id":"share-0123456789ab","kind":"shared_file",
            "name":"report.pdf","file_id":"0123456789ab","session":"$sid","size":8,"mime":"application/pdf",
            "note":"the audit","text":"report.pdf · 8 B","status":"ok"}""")
        assertEquals("0123456789ab", s.fileId)
        assertEquals(8L, s.size)
        assertEquals("the audit", s.note)
        assertEquals(listOf(SharedFile(sid, "0123456789ab", "report.pdf", 8, "application/pdf", "the audit")),
            StepTimeline.sharedFiles(listOf(s)))
    }

    @Test fun cardsComeOutOfTheTimelineNotIntoThePill() {
        val steps = StepTimeline.apply(listOf(ChatStep(id = "t", kind = ChatStep.TOOL, name = "share_file", status = "ok")), card())
        assertEquals(2, steps.size)                                   // kept live
        assertEquals(listOf<Class<*>>(TimelineRow.Tool::class.java), StepTimeline.rows(steps).map { it::class.java })
        assertEquals(1, StepTimeline.summary(steps).count)            // the card is not a «passaggio»
        val f = StepTimeline.sharedFiles(steps).single()
        assertTrue(f.isApk)
        assertEquals("app-foss-release.apk", f.name)
    }

    @Test fun malformedOrRepeatedCardsAreDropped() {
        val out = StepTimeline.sharedFiles(listOf(card(), card(), card(fid = "../x"), card(fid = "ba9876543210", session = null),
            card(fid = "ba9876543210", session = "../s")))
        assertEquals(listOf("0123456789ab"), out.map { it.fileId })
        assertFalse(SharedFile(sid, "0123456789ab", "notes.pdf", 1, "application/pdf", "").isApk)
    }

    @Test fun sizesPeopleRead() {
        assertEquals("512 B", StepTimeline.bytes(512))
        assertEquals("84 KB", StepTimeline.bytes(86_000))
        assertEquals("12.3 MB", StepTimeline.bytes(12_900_000))
        assertEquals("1.30 GB", StepTimeline.bytes((1.3 * 1024 * 1024 * 1024).toLong()))
        assertEquals("", StepTimeline.bytes(null))
        assertEquals("", StepTimeline.bytes(-1))
    }

    @Test fun downloadNamesStayPlain() {
        assertEquals("app-foss-release.apk", SharedDownloads.safeName("app-foss-release.apk"))
        assertEquals("passwd", SharedDownloads.safeName("../../etc/passwd"))
        assertEquals("my_report.pdf", SharedDownloads.safeName("my report.pdf"))
        assertEquals("file", SharedDownloads.safeName("..."))
    }
}
