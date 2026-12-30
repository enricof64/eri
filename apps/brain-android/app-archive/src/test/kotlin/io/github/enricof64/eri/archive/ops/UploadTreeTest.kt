// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import java.io.File
import java.nio.file.Files
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals

class UploadTreeTest {
    private val tmp = Files.createTempDirectory("archive-tree").toFile()
    @AfterTest fun clean() { tmp.deleteRecursively() }

    @Test fun aSingleFileIsOnePut() {
        val f = File(tmp, "a.txt").also { it.writeText("x") }
        assertEquals(listOf(UploadTree.Step.Put("", f)), UploadTree.steps(f))
    }

    @Test fun foldersComeBeforeWhatTheyHold() {
        val top = File(tmp, "Plans").also { it.mkdirs() }
        val sub = File(top, "2027").also { it.mkdirs() }
        val a = File(top, "a.txt").also { it.writeText("a") }
        val b = File(sub, "b.txt").also { it.writeText("b") }
        assertEquals(
            listOf(UploadTree.Step.Mkdir("", "Plans"), UploadTree.Step.Mkdir("Plans", "2027"), UploadTree.Step.Put("Plans/2027", b), UploadTree.Step.Put("Plans", a)),
            UploadTree.steps(top),
        )
    }

    @Test fun theLimitStopsARunawayTree() {
        val top = File(tmp, "many").also { it.mkdirs() }
        repeat(20) { File(top, "f$it").writeText("x") }
        assertEquals(5, UploadTree.steps(top, limit = 5).size)
    }

    @Test fun aLinkIsNotFollowed() {
        val top = File(tmp, "t").also { it.mkdirs() }
        File(top, "real.txt").writeText("r")
        val target = Files.createTempDirectory("archive-tree-out").toFile().also { File(it, "s").writeText("s") }
        try {
            runCatching { Files.createSymbolicLink(File(top, "ln").toPath(), target.toPath()) }.onFailure { return }
            val names = UploadTree.steps(top).map { when (it) { is UploadTree.Step.Mkdir -> it.name; is UploadTree.Step.Put -> it.file.name } }
            assertEquals(listOf("t", "real.txt"), names)
        } finally { target.deleteRecursively() }
    }
}
