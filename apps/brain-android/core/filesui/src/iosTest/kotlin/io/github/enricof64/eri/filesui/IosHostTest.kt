// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.store.openIosSqlDb
import io.github.enricof64.eri.files.FilesBackend
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSUUID
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** A one-page PDF with invented text, the cross-reference table computed from the offsets. */
private fun onePagePdf(): ByteArray {
    val text = "BT /F1 24 Tf 40 700 Td (Invented page) Tj ET\n"
    val objs = listOf(
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 600] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
        "<< /Length ${text.length} >>\nstream\n${text}endstream",
    )
    val out = StringBuilder("%PDF-1.4\n")
    val offsets = ArrayList<Int>()
    objs.forEachIndexed { i, b -> offsets += out.length; out.append("${i + 1} 0 obj\n$b\nendobj\n") }
    val xref = out.length
    out.append("xref\n0 6\n0000000000 65535 f \n")
    offsets.forEach { out.append(it.toString().padStart(10, '0')).append(" 00000 n \n") }
    out.append("trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n$xref\n%%EOF\n")
    return out.toString().encodeToByteArray()
}

class IosHostTest {
    private fun tmp(name: String): String {
        val dir = NSTemporaryDirectory().trimEnd('/') + "/filesui-test-" + NSUUID().UUIDString
        IosFiles.mkdirs(dir)
        return "$dir/$name"
    }

    @Test fun pdfKitOpensAndDrawsAPage() = runTest {
        val path = tmp("one.pdf")
        IosFiles.append(path, onePagePdf())
        val doc = (IosPdfEngine.open(path) as PdfOpenResult.Opened).doc
        assertEquals(1, doc.pageCount)
        val bmp = doc.render(0, 300)
        assertEquals(300, bmp.width)
        assertTrue(bmp.height in 440..460, "A 400x600 page drawn 300 wide is about 450 high, got ${bmp.height}")
        doc.close()
    }

    @Test fun aDamagedOrMissingPdfOpensAsNull() {
        val bad = tmp("bad.pdf")
        IosFiles.append(bad, "this is not a pdf".encodeToByteArray())
        assertTrue(IosPdfEngine.open(bad) is PdfOpenResult.Failed)
        assertTrue(IosPdfEngine.open(tmp("missing.pdf")) is PdfOpenResult.Failed)
    }

    @Test fun fetchWritesTheRealNameReusesTheCopyAndForgetDeletesIt() = runTest {
        val db = openIosSqlDb(tmp("files.db"), FilesSchema)
        val backend = FakeBackend()
        val host = IosLocalFileHost(LocalFileIndex(db, "alice", SqlPinStore(db, "alice")), { 1L })
        val spaces = (io.github.enricof64.eri.files.FilesRepository(backend, "alice", io.github.enricof64.eri.files.SqlFilesCache(db), now = { 1L }).spaces() as FilesLoad.Ready).data
        assertTrue(spaces.any { it.name == "alice" })
        val root = backend.listFolder("alice", null, null, 50)
        val notes = backend.listFolder("alice", root.items.first { it.name == "Notes" }.id, null, 50).items
        val item = notes.first { it.name == "shopping.md" }
        val path = host.fetch(backend, "alice", item) {}
        assertTrue(path.endsWith("/shopping.md"), "the real name is kept so Quick Look shows it: $path")
        assertEquals("# Shopping\n- bread\n", IosFiles.readAll(path)!!.decodeToString())
        assertEquals(path, host.fetch(backend, "alice", item) {}, "the second call reuses the copy")
        host.forget("alice", item.id)
        assertFalse(IosFiles.exists(path))
        db.close()
    }

    @Test fun nonAsciiNamesAreKeptComposed() = runTest {
        val db = openIosSqlDb(tmp("files.db"), FilesSchema)
        val backend = FakeBackend()
        val host = IosLocalFileHost(LocalFileIndex(db, "alice", SqlPinStore(db, "alice")), { 1L })
        val root = backend.listFolder("alice", null, null, 50)
        val notes = backend.listFolder("alice", root.items.first { it.name == "Notes" }.id, null, 50).items
        val item = notes.first { it.name.startsWith("Caf") }
        val path = host.fetch(backend, "alice", item) {}
        assertTrue(path.endsWith("/Café menu.txt"), path)
        db.close()
    }

    /** A backend that answers slowly, so two fetches of the same file really overlap. */
    private class SlowBackend(private val inner: FilesBackend) : FilesBackend by inner {
        override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray {
            delay(150)
            return inner.readContent(space, id, offset, length)
        }
        override suspend fun readContentOf(space: String, id: String, etag: String, offset: Long, length: Long?): ByteArray = readContent(space, id, offset, length)
    }

    @Test fun twoFetchesOfTheSameFileAtOnceBothSucceedWithOneIntactCopy() = runTest {
        val db = openIosSqlDb(tmp("files.db"), FilesSchema)
        val fake = FakeBackend()
        val backend = SlowBackend(fake)
        val host = IosLocalFileHost(LocalFileIndex(db, "alice", SqlPinStore(db, "alice")), { 1L })
        val root = fake.listFolder("alice", null, null, 50)
        val notes = fake.listFolder("alice", root.items.first { it.name == "Notes" }.id, null, 50).items
        val item = notes.first { it.name == "shopping.md" }
        // the thumbnail loader and the viewer ask for the same file together
        val paths = withContext(Dispatchers.Default) { (1..3).map { async { host.fetch(backend, "alice", item) {} } }.awaitAll() }
        assertEquals(1, paths.toSet().size, "every caller gets the same copy: $paths")
        assertEquals("# Shopping\n- bread\n", IosFiles.readAll(paths.first())!!.decodeToString())
        db.close()
    }
}
