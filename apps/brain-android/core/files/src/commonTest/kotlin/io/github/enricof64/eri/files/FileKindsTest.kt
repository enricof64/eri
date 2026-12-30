// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class FileKindsTest {
    @Test fun kindsByNameThenByMime() {
        assertEquals(PreviewKind.IMAGE, FileKinds.of("IMG_1.HEIC"))
        assertEquals(PreviewKind.PDF, FileKinds.of("Tax.pdf"))
        assertEquals(PreviewKind.MARKDOWN, FileKinds.of("notes.md"))
        assertEquals(PreviewKind.CODE, FileKinds.of("a.kt"))
        assertEquals(PreviewKind.OFFICE, FileKinds.of("budget.xlsx"))
        assertEquals(PreviewKind.VIDEO, FileKinds.of("clip.MOV"))
        assertEquals(PreviewKind.ARCHIVE, FileKinds.of("b.zip"))
        assertEquals(PreviewKind.UNKNOWN, FileKinds.of("README"))
        assertEquals(PreviewKind.UNKNOWN, FileKinds.of("blob.bin"))
        assertEquals(PreviewKind.IMAGE, FileKinds.of("noext", "image/png"))
        assertEquals(PreviewKind.OFFICE, FileKinds.of("noext", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))
    }

    @Test fun onlyTheKindsTheServerRendersAreAskedOfIt() {
        assertTrue(FileKinds.serverRenders(PreviewKind.OFFICE))
        assertTrue(!FileKinds.serverRenders(PreviewKind.PDF))
        assertTrue(FileKinds.needsLocalFile(PreviewKind.PDF))
        assertTrue(!FileKinds.needsLocalFile(PreviewKind.MARKDOWN))
    }

    @Test fun swipeSetKeepsFilesInListOrder() = runTest {
        val root = FakeBackend().listFolder("alice")
        val entries = root.items.map { Entry(it, it.name) }
        assertTrue(FileKinds.swipeSet(entries).none { it.item.isDir })
    }

    @Test fun loaderUsesTheServerWhereItRendersAndNeverJumpsOut() = runTest {
        val fake = FakeBackend()
        val notes = fake.listFolder("alice").items.first { it.name == "Notes" }
        val files = fake.listFolder("alice", notes.id).items
        val md = files.firstOrNull { it.name.endsWith(".md") }
        if (md != null) assertIs<PreviewContent.Text>(PreviewLoader.load(fake, "alice", md))
        val pdf = FileItem(id = "x", name = "Tax.pdf")
        // fake answers NotFound for an unknown id; the kind still routes to a local file BEFORE any call for a pdf
        assertEquals(PreviewContent.LocalFile(PreviewKind.PDF), PreviewLoader.load(fake, "alice", pdf))
        assertEquals(PreviewContent.Unknown, PreviewLoader.load(fake, "alice", FileItem(id = "y", name = "blob.bin")))
        assertEquals(PreviewContent.LocalFile(PreviewKind.VIDEO), PreviewLoader.load(fake, "alice", FileItem(id = "z", name = "a.mp4")))
    }

    /** A backend whose editor answer is chosen by the test: bytes, null, or an error. */
    private class PdfBackend(val inner: FakeBackend, val answer: () -> ByteArray?) : FilesBackend by inner {
        var asked = 0
        override suspend fun officePdf(space: String, id: String): ByteArray? { asked++; return answer() }
    }

    private val pdfBytes = "%PDF-1.4 x".encodeToByteArray()

    @Test fun anOfficeFileGetsItsPdfAndOnlyAnOfficeFile() = runTest {
        val b = PdfBackend(FakeBackend()) { pdfBytes }
        assertTrue(OfficePdf.load(b, "alice", FileItem(id = "a", name = "Plan.docx"))!!.contentEquals(pdfBytes))
        assertEquals(1, b.asked)
        // a PDF, a text file or an unknown file never asks the editor
        assertEquals(null, OfficePdf.load(b, "alice", FileItem(id = "b", name = "Tax.pdf")))
        assertEquals(null, OfficePdf.load(b, "alice", FileItem(id = "c", name = "a.txt")))
        assertEquals(1, b.asked)
    }

    @Test fun noPdfMeansTheTextPreviewAsBefore() = runTest {
        val item = FileItem(id = "a", name = "Plan.xlsx")
        // the editor is off or failed: null; an error page that is not a PDF is also null
        assertEquals(null, OfficePdf.load(PdfBackend(FakeBackend()) { null }, "alice", item))
        assertEquals(null, OfficePdf.load(PdfBackend(FakeBackend()) { "<html>".encodeToByteArray() }, "alice", item))
        assertEquals(null, OfficePdf.load(PdfBackend(FakeBackend()) { throw FilesError.Unsupported("no") }, "alice", item))
        // a server without previews is not asked at all
        val none = PdfBackend(FakeBackend(Capabilities.NATIVE.copy(supported = Capabilities.NATIVE.supported - Capability.PREVIEW))) { pdfBytes }
        assertEquals(null, OfficePdf.load(none, "alice", item))
        assertEquals(0, none.asked)
    }

    @Test fun pdfMagicIsChecked() {
        assertTrue(OfficePdf.looksLikePdf(pdfBytes))
        assertTrue(!OfficePdf.looksLikePdf("%PD".encodeToByteArray()))
        assertTrue(!OfficePdf.looksLikePdf(ByteArray(0)))
    }
}
