// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.provider.DocumentsContract.Document
import android.provider.DocumentsContract.Root
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceRole
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ProviderRowsTest {
    private val caps = Capabilities.NATIVE
    private fun space(role: SpaceRole, quota: Long? = 1000, used: Long = 400, root: String? = "root-1", shared: List<String> = emptyList()) =
        Space("personal-nova", "personal", "nova", role >= SpaceRole.WRITE, role == SpaceRole.OWNER, role.wire, quota, used, root = root, sharedRoots = shared)
    private val mime = { n: String, d: Boolean -> if (d) Document.MIME_TYPE_DIR else if (n.endsWith(".txt")) "text/plain" else "application/octet-stream" }
    private fun file(name: String, dir: Boolean = false) = FileItem("id-$name", name, dir, if (dir) 0 else 10, 1_800_000_000, etag = "1-abc")
    private fun has(flags: Int, f: Int) = flags and f != 0

    @Test fun aRootHasFreeSpaceCapacityAndTheSpacesName() {
        val r = ProviderRows.root("p1", space(SpaceRole.OWNER), caps, null)
        assertEquals("Nova", r.title)
        assertEquals(600L, r.availableBytes)
        assertEquals(1000L, r.capacityBytes)
        assertNull(r.summary)
        assertEquals(DocId.rootId("p1", "personal-nova"), r.rootId)
        assertEquals(DocId.rootOf("p1", "personal-nova"), r.documentId)
    }

    @Test fun noQuotaMeansNoNumbersAndOverQuotaIsZeroFree() {
        val none = ProviderRows.root("p", space(SpaceRole.WRITE, quota = null), caps, "Nova")
        assertNull(none.availableBytes); assertNull(none.capacityBytes)
        assertEquals("Nova", none.summary)
        assertEquals(0L, ProviderRows.root("p", space(SpaceRole.WRITE, quota = 100, used = 400), caps, null).availableBytes)
    }

    @Test fun onlyASpaceThatCanBeWrittenIsASaveTarget() {
        for (role in listOf(SpaceRole.WRITE, SpaceRole.OWNER)) assertTrue(has(ProviderRows.root("p", space(role), caps, null).flags, Root.FLAG_SUPPORTS_CREATE), "$role")
        val ro = ProviderRows.root("p", space(SpaceRole.READ), caps, null).flags
        assertTrue(!has(ro, Root.FLAG_SUPPORTS_CREATE))
        assertTrue(has(ro, Root.FLAG_SUPPORTS_SEARCH) && has(ro, Root.FLAG_SUPPORTS_IS_CHILD))
        assertTrue(!has(ro, Root.FLAG_LOCAL_ONLY))
        // a server without write says the same whatever the role
        assertTrue(!has(ProviderRows.root("p", space(SpaceRole.OWNER), Capabilities(caps.supported - Capability.WRITE), null).flags, Root.FLAG_SUPPORTS_CREATE))
    }

    @Test fun aSpaceSeenOnlyThroughSharedFoldersIsReadOnly() {
        assertEquals(SpaceRole.READ, ProviderRows.role(space(SpaceRole.OWNER, root = null, shared = listOf("f1"))))
        assertEquals(SpaceRole.READ, ProviderRows.role(null))
    }

    @Test fun aWritableFileOffersEveryWriteActionAndNeverCopy() {
        val f = ProviderRows.flagsOf(file("plan.txt"), caps, SpaceRole.WRITE)
        for (bit in listOf(Document.FLAG_SUPPORTS_WRITE, Document.FLAG_SUPPORTS_DELETE, Document.FLAG_SUPPORTS_RENAME, Document.FLAG_SUPPORTS_MOVE)) assertTrue(has(f, bit), "$bit")
        assertTrue(!has(f, Document.FLAG_SUPPORTS_COPY) && !has(f, Document.FLAG_VIRTUAL_DOCUMENT) && !has(f, Document.FLAG_PARTIAL))
    }

    @Test fun aReadOnlySpaceOffersNoWriteAction() {
        for (item in listOf(file("plan.txt"), file("Notes", dir = true))) {
            val f = ProviderRows.flagsOf(item, caps, SpaceRole.READ)
            for (bit in listOf(Document.FLAG_SUPPORTS_WRITE, Document.FLAG_SUPPORTS_DELETE, Document.FLAG_SUPPORTS_RENAME, Document.FLAG_SUPPORTS_MOVE, Document.FLAG_DIR_SUPPORTS_CREATE)) assertTrue(!has(f, bit), "${item.name} $bit")
        }
    }

    @Test fun aFolderCreatesInsteadOfWriting() {
        val f = ProviderRows.flagsOf(file("Notes", dir = true), caps, SpaceRole.WRITE)
        assertTrue(has(f, Document.FLAG_DIR_SUPPORTS_CREATE))
        assertTrue(!has(f, Document.FLAG_SUPPORTS_WRITE) && !has(f, Document.FLAG_SUPPORTS_THUMBNAIL))
    }

    @Test fun thumbnailsAreForImagesPdfAndVideoOnly() {
        fun thumb(n: String) = has(ProviderRows.flagsOf(file(n), caps, SpaceRole.READ), Document.FLAG_SUPPORTS_THUMBNAIL)
        assertTrue(thumb("photo.jpg") && thumb("scan.pdf") && thumb("clip.mp4"))
        assertTrue(!thumb("plan.txt") && !thumb("sheet.xlsx"))
        assertTrue(!has(ProviderRows.flagsOf(file("photo.jpg"), Capabilities(caps.supported - Capability.THUMBNAILS), SpaceRole.READ), Document.FLAG_SUPPORTS_THUMBNAIL))
    }

    @Test fun aRowHasTheDocumentIdSizeAndMilliseconds() {
        val row = ProviderRows.item("p", "s", file("plan.txt"), caps, SpaceRole.WRITE, mime)
        assertEquals(DocId.encode("p", "s", "id-plan.txt"), row.documentId)
        assertEquals("text/plain", row.mime)
        assertEquals(10L, row.size)
        assertEquals(1_800_000_000_000L, row.lastModified)
        val dir = ProviderRows.item("p", "s", file("Notes", true), caps, SpaceRole.WRITE, mime)
        assertEquals(Document.MIME_TYPE_DIR, dir.mime)
        assertNull(dir.size)
    }

    @Test fun theSpaceRootCannotBeRenamedDeletedOrMoved() {
        val f = ProviderRows.spaceRoot("p", space(SpaceRole.OWNER), caps).flags
        assertTrue(has(f, Document.FLAG_DIR_SUPPORTS_CREATE))
        assertTrue(!has(f, Document.FLAG_SUPPORTS_DELETE) && !has(f, Document.FLAG_SUPPORTS_RENAME) && !has(f, Document.FLAG_SUPPORTS_MOVE))
        assertTrue(!has(ProviderRows.spaceRoot("p", space(SpaceRole.READ), caps).flags, Document.FLAG_DIR_SUPPORTS_CREATE))
    }

    @Test fun hiddenNamesAreSkippedAndFoldersComeFirstThenNamesWithoutCase() {
        val list = listOf(file("b.txt"), file("Zeta", true), file("a.txt"), file("Alpha", true), file(".eri-root"), file("upload.bin.eri-part"))
        assertEquals(listOf("Alpha", "Zeta", "a.txt", "b.txt"), ProviderRows.ordered(list).map { it.name })
    }
}
