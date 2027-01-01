// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import java.io.File
import java.nio.file.Files
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.test.assertFalse

class LocalOpsTest {
    private val tmp = Files.createTempDirectory("archive-ops").toFile()
    @AfterTest fun clean() { tmp.deleteRecursively() }

    private fun file(rel: String, text: String = "x"): File = File(tmp, rel).also { it.parentFile.mkdirs(); it.writeText(text) }
    private fun dir(rel: String): File = File(tmp, rel).also { it.mkdirs() }

    @Test fun namesNeverCarryAPath() {
        assertNull(LocalOps.checkName("report (2).pdf"))
        assertEquals(LocalOps.Why.BAD_NAME, LocalOps.checkName(""))
        assertEquals(LocalOps.Why.BAD_NAME, LocalOps.checkName("a/b"))
        assertEquals(LocalOps.Why.BAD_NAME, LocalOps.checkName(".."))
        assertEquals(LocalOps.Why.BAD_NAME, LocalOps.checkName("a\u0000b"))
        assertEquals(LocalOps.Why.BAD_NAME, LocalOps.checkName("x".repeat(256)))
    }

    @Test fun aTakenNameGetsANumberAndKeepsItsExtension() {
        val d = dir("d")
        file("d/a.txt"); file("d/a (2).txt")
        assertEquals("a (3).txt", LocalOps.uniqueName(d, "a.txt"))
        assertEquals("free.txt", LocalOps.uniqueName(d, "free.txt"))
    }

    @Test fun copyKeepsTheOriginalAndNeverOverwrites() {
        val src = file("a/one.txt", "hello")
        val dst = dir("b")
        file("b/one.txt", "mine")
        val r = LocalOps.copy(src, dst)
        assertIs<LocalOps.Result.Done>(r)
        assertEquals("hello", File(dst, "one (2).txt").readText())
        assertEquals("mine", File(dst, "one.txt").readText())
        assertTrue(src.exists())
    }

    @Test fun aFolderIsCopiedWithEverythingInIt() {
        file("src/x/1.txt", "1"); file("src/2.txt", "22")
        val r = LocalOps.copy(File(tmp, "src"), dir("dst"))
        val done = assertIs<LocalOps.Result.Done>(r)
        assertEquals("1", File(done.file, "x/1.txt").readText())
        assertEquals("22", File(done.file, "2.txt").readText())
    }

    @Test fun aFolderNeverGoesIntoItself() {
        val d = dir("top/sub")
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.INTO_ITSELF), LocalOps.copy(File(tmp, "top"), d))
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.INTO_ITSELF), LocalOps.move(File(tmp, "top"), d))
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.INTO_ITSELF), LocalOps.move(File(tmp, "top"), File(tmp, "top")))
    }

    @Test fun moveRemovesTheOriginalAndSameFolderIsANoOp() {
        val src = file("a/m.txt", "m")
        val r = LocalOps.move(src, dir("b"))
        assertIs<LocalOps.Result.Done>(r)
        assertFalse(src.exists())
        assertEquals("m", File(tmp, "b/m.txt").readText())
        val again = LocalOps.move(File(tmp, "b/m.txt"), File(tmp, "b"))
        assertIs<LocalOps.Result.Done>(again)
        assertEquals("m", File(tmp, "b/m.txt").readText())
    }

    @Test fun moveOntoATakenNameKeepsBoth() {
        val src = file("a/n.txt", "new"); file("b/n.txt", "old")
        LocalOps.move(src, File(tmp, "b"))
        assertEquals("old", File(tmp, "b/n.txt").readText())
        assertEquals("new", File(tmp, "b/n (2).txt").readText())
    }

    @Test fun renameRefusesATakenNameButAllowsACaseChange() {
        val f = file("r/a.txt"); file("r/b.txt")
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.EXISTS), LocalOps.rename(f, "b.txt"))
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.BAD_NAME), LocalOps.rename(f, "x/y"))
        assertIs<LocalOps.Result.Done>(LocalOps.rename(f, "c.txt"))
        assertTrue(File(tmp, "r/c.txt").exists())
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.NOT_FOUND), LocalOps.rename(File(tmp, "r/missing"), "z"))
    }

    @Test fun newFolderRefusesATakenName() {
        val d = dir("n")
        assertIs<LocalOps.Result.Done>(LocalOps.newFolder(d, "Plans"))
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.EXISTS), LocalOps.newFolder(d, "Plans"))
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.BAD_NAME), LocalOps.newFolder(d, ""))
    }

    @Test fun otherAppsFoldersAreProtected() {
        assertTrue(LocalOps.isProtected(tmp, File(tmp, "Android/data")))
        assertTrue(LocalOps.isProtected(tmp, File(tmp, "Android/data/com.example.app/files/a.txt")))
        assertTrue(LocalOps.isProtected(tmp, File(tmp, "android/OBB")))
        assertFalse(LocalOps.isProtected(tmp, File(tmp, "Android")))
        assertFalse(LocalOps.isProtected(tmp, File(tmp, "Download/Android/data")))
    }

    @Test fun aLinkIsSkippedNotFollowed() {
        val outside = Files.createTempDirectory("archive-outside").toFile()
        try {
            File(outside, "secret.txt").writeText("s")
            file("lk/real.txt", "r")
            runCatching { Files.createSymbolicLink(File(tmp, "lk/link").toPath(), outside.toPath()) }.onFailure { return }
            val done = assertIs<LocalOps.Result.Done>(LocalOps.copy(File(tmp, "lk"), dir("out")))
            assertTrue(File(done.file, "real.txt").exists())
            assertFalse(File(done.file, "link").exists())
        } finally { outside.deleteRecursively() }
    }

    private val noRename: (File, File) -> Boolean = { _, _ -> false }

    @Test fun crossVolumeMoveCopiesThenRemovesTheOriginal() {
        file("src/a.txt", "one")
        val r = LocalOps.move(File(tmp, "src"), dir("dst"), noRename) { it.deleteRecursively() }
        val done = assertIs<LocalOps.Result.Done>(r)
        assertEquals("one", File(done.file, "a.txt").readText())
        assertFalse(File(tmp, "src").exists())
    }

    @Test fun removalFailingHalfWayKeepsTheWholeCopy() {
        file("src/a.txt", "aaaa"); file("src/b.txt", "bbbb")
        // removes one file, then fails: the original is part gone
        val r = LocalOps.move(File(tmp, "src"), dir("dst"), noRename) { File(it, "a.txt").delete(); false }
        val p = assertIs<LocalOps.Result.Partial>(r)
        assertEquals("aaaa", File(p.file, "a.txt").readText())
        assertEquals("bbbb", File(p.file, "b.txt").readText())
        assertTrue(File(tmp, "src/b.txt").exists(), "what could not be removed stays")
    }

    @Test fun removalFailingBeforeTouchingAnythingDropsTheCopyAndKeepsTheOriginal() {
        file("src/a.txt", "aaaa")
        val r = LocalOps.move(File(tmp, "src"), dir("dst"), noRename) { false }
        assertEquals(LocalOps.Result.Failed(LocalOps.Why.DENIED), r)
        assertEquals("aaaa", File(tmp, "src/a.txt").readText())
        assertEquals(0, File(tmp, "dst").listFiles()!!.size, "one coherent copy: the original")
    }

    @Test fun aRemovalThatThrowsNeverLeavesZeroCopies() {
        file("src/a.txt", "aaaa"); file("src/b.txt", "bbbb")
        val r = LocalOps.move(File(tmp, "src"), dir("dst"), noRename) { File(it, "a.txt").delete(); error("busy") }
        assertIs<LocalOps.Result.Partial>(r)
        assertTrue(File(tmp, "dst/src/a.txt").exists() && File(tmp, "dst/src/b.txt").exists())
    }
}
