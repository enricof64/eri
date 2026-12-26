// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class DownloadsTest {
    @Test fun aLabelIsASafeFolderNameNeverAPath() {
        assertEquals("Android", DeviceLabel.clean(""))
        assertEquals("Android", DeviceLabel.clean("  ../  "))
        assertEquals("Mac mini", DeviceLabel.clean(" Mac mini "))
        assertEquals("abc", DeviceLabel.clean("a/b\\c."))
        assertEquals(24, DeviceLabel.clean("x".repeat(80)).length)
        assertEquals("Downloads/Android", DownloadsArea.folderFor("Android"))
        assertEquals("Downloads/Android", DownloadsArea.folderFor("../.."))
    }

    @Test fun theBadgeComesFromTheSubfolderName() {
        assertEquals("Mac", DownloadsMerge.badge("mac"))
        assertEquals("iPhone", DownloadsMerge.badge("IPHONE"))
        assertEquals("Tablet", DownloadsMerge.badge("Tablet"))
    }

    private val own = "Android"
    private val local = listOf(LocalFile("invoice-alice.pdf", 10, 5_000_000), LocalFile(".partial", 1, 6_000_000))
    private val remote = listOf(
        RemoteFile("Android", "u1", "invoice-alice.pdf", 10, 5_000),
        RemoteFile("Android", "u2", "deleted-here.zip", 20, 4_000),
        RemoteFile("Mac", "u3", "ticket-bob.pdf", 30, 7_000),
        RemoteFile("iphone", "u4", "photo.jpg", 40, 3_000),
    )

    @Test fun oneMergedListOtherDevicesAreServerOnlyAndNothingIsDuplicated() {
        val rows = DownloadsMerge.merge(own, local, remote, showHidden = false)
        assertEquals(listOf("ticket-bob.pdf", "invoice-alice.pdf", "deleted-here.zip", "photo.jpg"), rows.map { it.name })
        val byName = rows.associateBy { it.name }
        assertFalse(byName.getValue("invoice-alice.pdf").onServerOnly)
        assertEquals("Android", byName.getValue("invoice-alice.pdf").badge)
        assertTrue(byName.getValue("ticket-bob.pdf").onServerOnly)
        assertEquals("Mac", byName.getValue("ticket-bob.pdf").badge)
        assertEquals("iPhone", byName.getValue("photo.jpg").badge)
    }

    @Test fun aFileDeletedOnThisPhoneStaysVisibleBecauseTheServerKeepsIt() {
        val row = DownloadsMerge.merge(own, local, remote, false).first { it.name == "deleted-here.zip" }
        assertTrue(row.onServerOnly)
        assertEquals("Android", row.badge)
    }

    @Test fun hiddenFilesAreOffByDefault() {
        assertTrue(DownloadsMerge.merge(own, local, remote, false).none { it.name == ".partial" })
        assertTrue(DownloadsMerge.merge(own, local, remote, true).any { it.name == ".partial" })
    }

    @Test fun theConfigIsUploadOnlyIntoThePhonesOwnSubfolderWithStateOutside() {
        val f = SyncFolder("/storage/emulated/0/Download", "alice-files", "alice-phone", "p1", "Android", "/data/user/0/app/files/sync-state/x")
        val t = SyncRules.passConfig(f, "https://files.example.org", "erif_invented", adopt = false)
        listOf("\"direction\":\"upload-only\"", "\"folder\":\"Downloads/Android\"", "\"state_dir\":\"/data/user/0/app/files/sync-state/x\"").forEach { assertTrue(it in t, it) }
    }
}
