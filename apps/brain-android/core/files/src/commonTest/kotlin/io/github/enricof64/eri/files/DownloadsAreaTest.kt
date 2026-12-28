// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The shared Downloads layout, labels, merge and server reading, over the [FakeBackend] (invented names). */
class DownloadsAreaTest {
    @Test fun aLabelIsASafeFolderNameNeverAPath() {
        assertEquals("Device", DeviceLabel.clean(""))
        assertEquals("Android", DeviceLabel.clean("  ../  ", DeviceLabel.ANDROID))
        assertEquals("Mac mini", DeviceLabel.clean(" Mac mini "))
        assertEquals("abc", DeviceLabel.clean("a/b\\c."))
        assertEquals(24, DeviceLabel.clean("x".repeat(80)).length)
    }

    @Test fun theCanonicalFolderIsUnderDaSistemareAndEveryPlatformAgrees() {
        assertEquals("Da sistemare/Downloads/Android", DownloadsArea.folderFor("Android"))
        assertEquals("Da sistemare/Downloads/iPhone", DownloadsArea.folderFor(" iPhone "))
        assertEquals("Da sistemare/Downloads/Mail", DownloadsArea.folderFor(DeviceLabel.MAIL))
        assertEquals("Da sistemare/Downloads/Mac", DownloadsArea.folderFor("../..", DeviceLabel.MAC))
        assertEquals(listOf("Da sistemare", "Downloads", "Mac"), DownloadsArea.segmentsFor("Mac"))
    }

    @Test fun theBadgeComesFromTheSubfolderName() {
        assertEquals("Mac", DownloadsMerge.badge("mac"))
        assertEquals("iPhone", DownloadsMerge.badge("IPHONE"))
        assertEquals("Mail", DownloadsMerge.badge("mail"))
        assertEquals("Tablet", DownloadsMerge.badge("Tablet"))
    }

    private val own = "Android"
    private val local = listOf(LocalDownload("invoice-alice.pdf", 10, 5_000_000), LocalDownload(".partial", 1, 6_000_000))
    private val remote = listOf(
        RemoteFile("Android", "u1", "invoice-alice.pdf", 10, 5_000),
        RemoteFile("Android", "u2", "deleted-here.zip", 20, 4_000),
        RemoteFile("Mac", "u3", "ticket-bob.pdf", 30, 7_000),
        RemoteFile("iphone", "u4", "photo.jpg", 40, 3_000),
        RemoteFile("Mail", "u5", "contract-draft.pdf", 50, 2_000),
    )

    @Test fun oneMergedListOtherDevicesAreServerOnlyAndNothingIsDuplicated() {
        val rows = DownloadsMerge.merge(own, local, remote, showHidden = false)
        assertEquals(listOf("ticket-bob.pdf", "invoice-alice.pdf", "deleted-here.zip", "photo.jpg", "contract-draft.pdf"), rows.map { it.name })
        val byName = rows.associateBy { it.name }
        assertFalse(byName.getValue("invoice-alice.pdf").onServerOnly)
        assertEquals("Android", byName.getValue("invoice-alice.pdf").badge)
        assertTrue(byName.getValue("ticket-bob.pdf").onServerOnly)
        assertEquals("Mac", byName.getValue("ticket-bob.pdf").badge)
        assertEquals("iPhone", byName.getValue("photo.jpg").badge)
        assertEquals("Mail", byName.getValue("contract-draft.pdf").badge)
    }

    @Test fun aFileDeletedOnThisDeviceStaysVisibleBecauseTheServerKeepsIt() {
        val row = DownloadsMerge.merge(own, local, remote, false).first { it.name == "deleted-here.zip" }
        assertTrue(row.onServerOnly)
        assertEquals("Android", row.badge)
    }

    @Test fun hiddenFilesAreOffByDefault() {
        assertTrue(DownloadsMerge.merge(own, local, remote, false).none { it.name == ".partial" })
        assertTrue(DownloadsMerge.merge(own, local, remote, true).any { it.name == ".partial" })
    }

    @Test fun groupedPutsThisDeviceFirstThenTheOthersByName() {
        val g = DownloadsMerge.grouped("Mac", DownloadsMerge.merge("Mac", emptyList(), remote, false))
        assertEquals(listOf("Mac", "Android", "iPhone", "Mail"), g.map { it.first })
    }

    @Test fun theServerListingReadsTheCanonicalAndTheOlderPlaceAsOneList() = runTest {
        val b = FakeBackend()
        b.addFile("alice", "Da sistemare/Downloads/Mac/ticket-bob.pdf", "t".encodeToByteArray())
        b.addFile("alice", "Da sistemare/Downloads/Mac/sub/deep.txt", "d".encodeToByteArray())
        b.addFile("alice", "Da sistemare/Downloads/Mail/contract-draft.pdf", "c".encodeToByteArray())
        // an older Android build wrote at the space root; the same file is also in the canonical place (re-sent after the update)
        b.addFile("alice", "Downloads/Android/old.zip", "o".encodeToByteArray())
        b.addFile("alice", "Downloads/Android/again.pdf", "a1".encodeToByteArray())
        b.addFile("alice", "Da sistemare/Downloads/Android/again.pdf", "a2".encodeToByteArray())
        b.addFile("alice", "Da sistemare/other.txt", "not a download".encodeToByteArray())
        val r = DownloadsRemote.read(b, "alice")
        val keys = r.map { it.device + ":" + it.path }.sorted()
        assertEquals(listOf("Android:again.pdf", "Android:old.zip", "Mac:sub/deep.txt", "Mac:ticket-bob.pdf", "Mail:contract-draft.pdf"), keys)
        // the canonical copy wins over the older one
        assertEquals(2L, r.first { it.path == "again.pdf" }.size)
    }

    @Test fun anEmptySpaceHasNoDownloadsAndIsNotAnError() = runTest {
        assertEquals(emptyList(), DownloadsRemote.read(FakeBackend(), "alice"))
    }

    @Test fun theDeviceFolderIsMadeWithItsParentsAndASecondCallFindsIt() = runTest {
        val b = FakeBackend()
        val id = DownloadsRemote.ensureDeviceFolder(b, "alice", "iPhone")
        assertEquals(id, DownloadsRemote.ensureDeviceFolder(b, "alice", "iPhone"))
        val top = b.listFolder("alice", null).items.single { it.name == "Da sistemare" }
        val dl = b.listFolder("alice", top.id).items.single { it.name == "Downloads" }
        assertEquals(listOf("iPhone"), b.listFolder("alice", dl.id).items.map { it.name })
    }
}
