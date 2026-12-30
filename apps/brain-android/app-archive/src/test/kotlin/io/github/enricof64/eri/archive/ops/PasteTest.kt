// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.SpaceRole
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class PasteTest {
    private val phone = ClipSource.Phone("/storage/emulated/0", listOf("Download/a.pdf"))
    private fun entry(id: String, dir: Boolean = false) = Entry(FileItem(id = id, name = "n$id", isDir = dir), "n$id")
    private val erif = ClipSource.Erif("alice", "family", listOf(entry("f1")))
    private fun erifTarget(space: String = "family", role: SpaceRole = SpaceRole.WRITE, caps: Capabilities = Capabilities.NATIVE, shared: Boolean = false) =
        PasteTarget.Erif("alice", space, role, caps, shared)

    @Test fun phoneToPhone() {
        assertEquals(PastePlan(PasteKind.LOCAL_COPY), Paste.plan(Clip(ClipMode.COPY, phone), PasteTarget.Phone("/storage/emulated/0")))
        assertEquals(PastePlan(PasteKind.LOCAL_MOVE), Paste.plan(Clip(ClipMode.MOVE, phone), PasteTarget.Phone("/storage/1234-ABCD")))
    }

    @Test fun phoneToErifIsAnUploadAndAMoveLeavesTheOriginal() {
        assertEquals(PastePlan(PasteKind.UPLOAD), Paste.plan(Clip(ClipMode.COPY, phone), erifTarget()))
        assertEquals(PastePlan(PasteKind.UPLOAD, originalsStay = true), Paste.plan(Clip(ClipMode.MOVE, phone), erifTarget()))
    }

    @Test fun uploadNeedsTheGate() {
        assertEquals(PasteKind.NOT_ALLOWED_HERE, Paste.plan(Clip(ClipMode.COPY, phone), erifTarget(role = SpaceRole.READ)).kind)
        assertEquals(PasteKind.NOT_ALLOWED_HERE, Paste.plan(Clip(ClipMode.COPY, phone), erifTarget(caps = Capabilities.NONE)).kind)
        assertEquals(PasteKind.NOT_ALLOWED_HERE, Paste.plan(Clip(ClipMode.COPY, phone), erifTarget(shared = true)).kind)
    }

    @Test fun erifToPhoneIsADownloadForFilesOnly() {
        assertEquals(PasteKind.DOWNLOAD, Paste.plan(Clip(ClipMode.COPY, erif), PasteTarget.Phone("/x")).kind)
        val withFolder = ClipSource.Erif("alice", "family", listOf(entry("f1"), entry("d1", dir = true)))
        assertEquals(PasteKind.NOT_SUPPORTED, Paste.plan(Clip(ClipMode.COPY, withFolder), PasteTarget.Phone("/x")).kind)
    }

    @Test fun insideOneSpaceOnlyAMoveExists() {
        assertEquals(PasteKind.ERIF_MOVE, Paste.plan(Clip(ClipMode.MOVE, erif), erifTarget()).kind)
        assertEquals(PasteKind.NOT_SUPPORTED, Paste.plan(Clip(ClipMode.COPY, erif), erifTarget()).kind)
        assertEquals(PasteKind.NOT_SUPPORTED, Paste.plan(Clip(ClipMode.MOVE, erif), erifTarget(space = "other")).kind)
        assertEquals(PasteKind.NOT_ALLOWED_HERE, Paste.plan(Clip(ClipMode.MOVE, erif), erifTarget(role = SpaceRole.READ)).kind)
    }

    @Test fun aFileServerTakesOnlyUploadsFromThePhone() {
        assertEquals(PastePlan(PasteKind.UPLOAD), Paste.plan(Clip(ClipMode.COPY, phone), PasteTarget.Remote))
        assertEquals(PastePlan(PasteKind.UPLOAD, originalsStay = true), Paste.plan(Clip(ClipMode.MOVE, phone), PasteTarget.Remote))
        assertEquals(PasteKind.NOT_SUPPORTED, Paste.plan(Clip(ClipMode.COPY, erif), PasteTarget.Remote).kind)
    }

    @Test fun confirmationShowsTheCountAndFirstThreeNames() {
        assertEquals(5 to listOf("a", "b", "c"), Paste.confirmNames(listOf("a", "b", "c", "d", "e")))
        assertFalse(Paste.needsConfirmation(1, anyFolder = false))
        assertTrue(Paste.needsConfirmation(2, anyFolder = false))
        assertTrue(Paste.needsConfirmation(1, anyFolder = true))
    }
}
