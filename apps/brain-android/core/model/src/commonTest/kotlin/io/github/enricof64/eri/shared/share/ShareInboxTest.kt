// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.share

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ShareInboxTest {
    private fun m(text: String? = null, subject: String? = null, note: String? = null, files: List<ShareManifestFile> = emptyList(), at: Long = 1000) =
        ShareManifest(app = "chat", createdAt = at, text = text, subject = subject, note = note, files = files)

    @Test fun manifestRoundTripsAndIgnoresUnknownKeys() {
        val back = ShareInbox.parse(ShareInbox.encode(m(text = "hi", files = listOf(ShareManifestFile("a.pdf", "A.pdf", "application/pdf", 10)))))
        assertEquals("hi", back?.text)
        assertEquals("A.pdf", back?.files?.single()?.name)
        assertNotNull(ShareInbox.parse("""{"v":1,"app":"note","text":"x","future":true}"""))
    }

    @Test fun garbageAndOtherVersionsAreRejected() {
        assertNull(ShareInbox.parse("not json"))
        assertNull(ShareInbox.parse("""{"v":2,"text":"x"}"""))
    }

    @Test fun expiresAfterThreeDays() {
        assertFalse(ShareInbox.expired(m(at = 0), ShareInbox.MAX_AGE_SECONDS))
        assertTrue(ShareInbox.expired(m(at = 0), ShareInbox.MAX_AGE_SECONDS + 1))
    }

    @Test fun noteTextPutsTheSubjectAsHeading() {
        assertEquals("# Title\n\nbody", ShareInbox.noteText(m(text = " body ", subject = "Title")))
        assertEquals("Title is here", ShareInbox.noteText(m(text = "Title is here", subject = "Title")))
        assertEquals("Only subject", ShareInbox.noteText(m(subject = "Only subject")))
        assertEquals("https://x.org/a", ShareInbox.noteText(m(text = "https://x.org/a")))
        assertNull(ShareInbox.noteText(m(text = "  ")))
    }

    @Test fun taskTitleIsTheFirstLineCut() {
        assertEquals("Buy milk", ShareInbox.taskTitle(m(text = "Buy milk\nand eggs")))
        assertEquals(300, ShareInbox.taskTitle(m(text = "x".repeat(500)))?.length)
        assertNull(ShareInbox.taskTitle(m(text = "   ")))
        assertNull(ShareInbox.taskTitle(m()))
    }

    @Test fun chatShareKeepsTheNoteTheTextAndTheFiles() {
        val c = ShareInbox.chatShare(
            m(text = "https://x.org/r", note = "Summarise", files = listOf(ShareManifestFile("0-a.pdf", "a.pdf", "application/pdf", 1234))),
            folder = "/group/Inbox/chat/u1/",
        )!!
        assertTrue(c.text.startsWith("Summarise"))
        assertTrue("https://x.org/r" in c.text)
        assertEquals("/group/Inbox/chat/u1/0-a.pdf", c.files.single().uri)
        assertEquals("application/pdf", c.files.single().mime)
    }

    @Test fun chatShareNothingUsableIsNull() {
        assertNull(ShareInbox.chatShare(m(), "/f"))
        assertNull(ShareInbox.chatShare(m(files = listOf(ShareManifestFile("e.txt", "e.txt", "text/plain", 0))), "/f"))
    }

    @Test fun chatShareCapsFilesAtFive() {
        val files = (1..7).map { ShareManifestFile("$it.png", "$it.png", "image/png", 10) }
        val c = ShareInbox.chatShare(m(files = files), "/f")!!
        assertEquals(ShareLimits.MAX_FILES, c.files.size)
        assertEquals(2, c.rejected.size)
    }
}
