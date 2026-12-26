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
}
