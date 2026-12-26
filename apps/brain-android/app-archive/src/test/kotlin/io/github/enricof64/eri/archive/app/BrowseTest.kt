// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class BrowseTest {
    private fun e(name: String, folder: Boolean = false, modified: Long = 0, hidden: Boolean = name.startsWith(".")) =
        ArchiveEntry(name, name, folder, 1, modified, hidden)

    @Test fun foldersComeFirstThenNamesInNaturalOrder() {
        val got = BrowseRules.arrange(listOf(e("b10.txt"), e("B2.txt"), e("zeta", folder = true), e("a.txt"), e("alpha", folder = true)), SortBy.NAME, true)
        assertEquals(listOf("alpha", "zeta", "a.txt", "B2.txt", "b10.txt"), got.map { it.name })
    }

    @Test fun byDateIsNewestFirstAndFoldersStillFirst() {
        val got = BrowseRules.arrange(listOf(e("old", modified = 1), e("new", modified = 9), e("dir", folder = true, modified = 0)), SortBy.DATE, true)
        assertEquals(listOf("dir", "new", "old"), got.map { it.name })
    }

    @Test fun hiddenFilesAreOffUntilAsked() {
        val all = listOf(e(".cache", folder = true), e("note.txt"))
        assertEquals(listOf("note.txt"), BrowseRules.arrange(all, SortBy.NAME, false).map { it.name })
        assertEquals(2, BrowseRules.arrange(all, SortBy.NAME, true).size)
    }

    @Test fun breadcrumbsAndTheWayUp() {
        assertEquals(listOf("Pictures" to "Pictures", "Trip" to "Pictures/Trip"), BrowseRules.crumbs("Pictures/Trip"))
        assertEquals("Pictures", BrowseRules.parent("Pictures/Trip"))
        assertEquals("", BrowseRules.parent("Pictures"))
        assertNull(BrowseRules.parent(""))
    }

    @Test fun onlyPlainPathsPass() {
        assertTrue(BrowseRules.isPlain("") && BrowseRules.isPlain("Download/a b"))
        listOf("..", "a/../b", "/abs", "a//b", "a\\b", "./a").forEach { assertTrue(!BrowseRules.isPlain(it), it) }
    }

    private fun tree(): File {
        val root = Files.createTempDirectory("archive-test").toFile()
        File(root, "Download").mkdirs()
        File(root, "Download/invoice-alice.pdf").writeText("x")
        File(root, "Download/.partial").writeText("")
        File(root, "Music").mkdirs()
        File(root, "readme.txt").writeText("hello")
        return root
    }

    @Test fun aLocalFolderListsItsChildrenWithRelativePaths() {
        val root = tree()
        val src = LocalSource(root)
        val top = assertIs<Listing.Ok>(src.list("")).entries
        assertEquals(setOf("Download", "Music", "readme.txt"), top.map { it.name }.toSet())
        val dl = assertIs<Listing.Ok>(src.list("Download")).entries
        assertEquals(setOf("Download/invoice-alice.pdf", "Download/.partial"), dl.map { it.path }.toSet())
        assertTrue(dl.first { it.name == ".partial" }.hidden)
        assertEquals(listOf("Download", "Music"), src.knownFolders())
    }

    @Test fun missingAndNotAFolderAreTold() {
        val src = LocalSource(tree())
        assertEquals(Listing.Failed(BrowseProblem.NOT_FOUND), src.list("Nope"))
        assertEquals(Listing.Failed(BrowseProblem.NOT_A_FOLDER), src.list("readme.txt"))
    }

    @Test fun neverLeavesTheRoot() {
        val root = tree()
        val src = LocalSource(File(root, "Download"))
        assertEquals(Listing.Failed(BrowseProblem.OUTSIDE), src.list(".."))
        assertEquals(Listing.Failed(BrowseProblem.OUTSIDE), src.list("../Music"))
        // a link inside that points outside
        val link = File(root, "Download/out")
        runCatching { Files.createSymbolicLink(link.toPath(), File(root, "Music").toPath()) }.onSuccess {
            assertEquals(Listing.Failed(BrowseProblem.OUTSIDE), src.list("out"))
        }
    }
}
