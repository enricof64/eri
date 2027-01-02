// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.PreviewKind
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class OfflinePreviewTest {
    /** A phone with the copies it is told about; nothing else. */
    private class Phone(
        val copy: CachedCopy? = null, val pdf: CachedCopy? = null,
        val bytes: ByteArray = ByteArray(0), val docXml: String? = null,
    ) : LocalFileHost by NoLocalFiles {
        override fun cachedCopy(space: String, item: FileItem) = copy
        override fun cachedPreviewPdf(space: String, item: FileItem) = pdf
        override fun readLocal(handle: String, maxBytes: Int): ByteArray? = bytes.takeIf { it.size <= maxBytes }
        override fun readZipEntry(handle: String, entry: String, maxBytes: Int): ByteArray? = docXml?.takeIf { entry == "word/document.xml" }?.encodeToByteArray()
        override fun canShow(kind: PreviewKind) = kind == PreviewKind.IMAGE || kind == PreviewKind.PDF
    }

    private fun item(name: String, etag: String = "1-aa", size: Long = 100) = FileItem(id = "i1", name = name, size = size, etag = etag)
    private val serverPage = "server"

    private suspend fun open(phone: LocalFileHost, it: FileItem, remote: suspend () -> String = { throw FilesError.Unreachable("offline") }, keep: () -> Unit = {}): Any =
        try { OfflinePreview.resolve(phone, "alice", it, remote, { lp -> lp }, keep) } catch (e: FilesError) { e }

    private val wordXml = """<w:document><w:body>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Letter</w:t></w:r></w:p>
        <w:p><w:r><w:t xml:space="preserve">Dear Nova, </w:t></w:r><w:r><w:t>R&amp;D is fine.</w:t></w:r></w:p>
        <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/></w:numPr></w:pPr><w:r><w:t>one</w:t></w:r></w:p>
        <w:p/><w:p><w:r><w:t></w:t></w:r></w:p></w:body></w:document>"""

    @Test fun aTextCopyOpensWithNoNetworkAndNoRequest() = runTest {
        var asked = false
        val r = open(Phone(copy = CachedCopy("/c/note.txt", true), bytes = "hello".encodeToByteArray()), item("note.txt"), { asked = true; "server" })
        assertEquals(LocalPreview.Text("hello", false, false, CopyNotice.NONE), r)
        assertTrue(!asked, "a copy of the last known revision needs no request (and no timeout)")
    }

    @Test fun aMarkdownCopyIsMarkdown() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/a.md", true), bytes = "# t".encodeToByteArray()), item("a.md"))
        assertEquals(true, (r as LocalPreview.Text).markdown)
    }

    @Test fun aPictureCopyIsDrawnFromTheFile() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/sunset.png", true)), item("sunset.png"))
        assertEquals(LocalPreview.File(PreviewKind.IMAGE, "/c/sunset.png", CopyNotice.NONE), r)
    }

    @Test fun aWordCopyShowsItsTextWithTheSavedNoticeWhenTheServerIsAway() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/letter.docx", true), docXml = wordXml), item("letter.docx"))
        val p = assertIs<LocalPreview.Doc>(r)
        assertEquals(CopyNotice.SAVED, p.notice)
        assertEquals(listOf(OfficeBlock.Heading(1, "Letter"), OfficeBlock.Para("Dear Nova, R&D is fine."), OfficeBlock.Item("one")), p.doc.blocks)
    }

    @Test fun aWordFileWithItsPreviewPdfShowsThePdf() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/letter.docx", true), pdf = CachedCopy("/p/letter.pdf", true), docXml = wordXml), item("letter.docx"))
        assertEquals(LocalPreview.File(PreviewKind.PDF, "/p/letter.pdf", CopyNotice.NONE), r)
    }

    @Test fun aWordCopyThatCannotBeReadLandsOnTheDetailsWithTheCopy() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/sheet.xlsx", true)), item("sheet.xlsx"))
        assertEquals(LocalPreview.File(PreviewKind.OFFICE, "/c/sheet.xlsx", CopyNotice.SAVED), r)
    }

    @Test fun anOlderCopyWithNoNetworkIsShownAsMaybeOld() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/note.txt", false), bytes = "old".encodeToByteArray()), item("note.txt", etag = "2-bb"))
        assertEquals(LocalPreview.Text("old", false, false, CopyNotice.MAYBE_OLD), r)
    }

    @Test fun anOlderCopyLosesToTheServerWhenItAnswers() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/note.txt", false), bytes = "old".encodeToByteArray()), item("note.txt", etag = "2-bb"), { serverPage })
        assertEquals(serverPage, r)
    }

    @Test fun noCopyAndNoNetworkIsTheErrorAsBefore() = runTest {
        assertIs<FilesError.Unreachable>(open(Phone(), item("note.txt")))
        assertIs<FilesError.Unreachable>(open(Phone(), item("letter.docx")))
    }

    @Test fun aSignInProblemIsNeverHiddenByACopy() = runTest {
        val r = open(Phone(copy = CachedCopy("/c/note.txt", false), bytes = "old".encodeToByteArray()), item("note.txt", etag = "2-bb"), { throw FilesError.Unauthorized() })
        assertIs<FilesError.Unauthorized>(r)
    }

    @Test fun withTheNetworkTheServerAnswersAndTheOpenedFileIsKept() = runTest {
        var kept = 0
        assertEquals(serverPage, open(Phone(), item("note.txt"), { serverPage }, { kept++ }))
        assertEquals(1, kept)
    }

    @Test fun aFileAlreadyHereIsNotDownloadedAgainAndAHugeOneIsNotKept() = runTest {
        var kept = 0
        open(Phone(copy = CachedCopy("/c/note.txt", true), bytes = ByteArray(2)), item("note.txt"), { serverPage }, { kept++ })
        open(Phone(), item("big.png", size = OfflinePreview.KEEP_MAX_BYTES + 1), { serverPage }, { kept++ })
        assertEquals(0, kept)
    }

    @Test fun otherKindsGoStraightToTheirOwnPath() = runTest {
        assertEquals(serverPage, open(Phone(copy = CachedCopy("/c/a.mp4", true)), item("a.mp4"), { serverPage }))
    }

    @Test fun docxTextSkipsEmptyParagraphsAndUnescapes() {
        assertEquals(3, DocxText.parse(wordXml).blocks.size)
        assertEquals(emptyList(), DocxText.parse("not xml").blocks)
    }

    @Test fun aWriteErrorBelongsToItsFolderAndClearsByItself() {
        assertTrue(NoticeRules.autoClears(WriteNotice.Failed(FilesError.NameExists())))
        assertTrue(!NoticeRules.autoClears(WriteNotice.Unknown(io.github.enricof64.eri.files.FileOp.Mkdir("op", "x"))))
        assertTrue(NoticeRules.belongsTo(NoticeRules.folderKey("alice", "a"), NoticeRules.folderKey("alice", "a")))
        assertTrue(!NoticeRules.belongsTo(NoticeRules.folderKey("alice", "a"), NoticeRules.folderKey("alice", "b")))
    }
}
