// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesError
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking

/** The Downloads screen's list: this Mac and the other devices as one list grouped by badge. Invented names only. */
class DownloadsScreenTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-downloads").toFile()

    private fun folder(dir: File, label: String = "Mac") =
        SyncFolder(dir.path, "alice", "", folderPath = "Da sistemare/Downloads/$label", direction = "upload-keep", preset = "downloads")

    private fun server(): FakeBackend = FakeBackend().also {
        it.addFile("alice", "Da sistemare/Downloads/Mac/invoice-1.pdf", "mac invoice".encodeToByteArray())
        it.addFile("alice", "Da sistemare/Downloads/Mac/deleted-here.zip", "gone locally".encodeToByteArray())
        it.addFile("alice", "Da sistemare/Downloads/Android/ticket.pdf", "phone ticket".encodeToByteArray())
        it.addFile("alice", "Da sistemare/Downloads/iPhone/photo.jpg", "phone photo".encodeToByteArray())
        it.addFile("alice", "Da sistemare/Downloads/Mail/contract-draft.pdf", "attachment".encodeToByteArray())
    }

    @Test
    fun thisMacComesFirstThenTheOtherDevicesAndTheirFilesAreServerOnly() = runBlocking<Unit> {
        val d = tmp()
        File(d, "invoice-1.pdf").writeText("mac invoice")
        File(d, ".DS_Store").writeText("x")
        File(d, ".eri-sync").mkdirs(); File(d, ".eri-sync/state.sqlite").writeText("engine")
        val m = DownloadsModel(server(), folder(d))
        assertEquals("Mac", m.ownLabel)
        val l = m.load(showHidden = false)
        assertTrue(l.serverReached)
        assertEquals(listOf("Mac", "Android", "iPhone", "Mail"), l.groups.map { it.first })
        val mac = l.groups.first().second.associateBy { it.name }
        assertFalse(mac.getValue("invoice-1.pdf").onServerOnly, "a file this Mac holds is one row, not two")
        assertTrue(mac.getValue("deleted-here.zip").onServerOnly, "deleted on this Mac, kept on the server: shown as on the server")
        assertTrue(l.groups.drop(1).all { (_, rows) -> rows.all { it.onServerOnly } })
        assertTrue(l.groups.flatMap { it.second }.none { it.path.startsWith(".eri-sync") || it.name == ".DS_Store" })
        assertEquals("Mail", l.groups.last().first)
    }

    @Test
    fun hiddenFilesAppearOnlyWhenAsked() = runBlocking<Unit> {
        val d = tmp()
        File(d, ".DS_Store").writeText("x")
        val m = DownloadsModel(server(), folder(d))
        assertTrue(m.load(false).groups.flatMap { it.second }.none { it.name == ".DS_Store" })
        assertTrue(m.load(true).groups.flatMap { it.second }.any { it.name == ".DS_Store" })
    }

    @Test
    fun anUnreachableServerStillShowsThisMacsOwnFiles() = runBlocking<Unit> {
        val d = tmp()
        File(d, "invoice-1.pdf").writeText("mac invoice")
        val b = server()
        b.failures.add(FilesError.Unreachable("offline"))
        val l = DownloadsModel(b, folder(d)).load(false)
        assertFalse(l.serverReached)
        assertEquals(listOf("Mac"), l.groups.map { it.first })
        assertEquals(listOf("invoice-1.pdf"), l.groups.single().second.map { it.name })
    }

    @Test
    fun theLabelIsTheLastFolderOfThePathAndFallsBackToMac() {
        assertEquals("Kitchen laptop", DownloadsModel(FakeBackend(), folder(tmp(), "Kitchen laptop")).ownLabel)
        assertEquals("Mac", DownloadsModel(FakeBackend(), SyncFolder(tmp().path, "alice", "")).ownLabel)
    }

    @Test
    fun theEnglishAndItalianTextsAreBothFilled() {
        for (t in listOf(MacTexts.ENGLISH, MacTexts.ITALIAN)) {
            val d = t.downloads
            listOf(d.title, d.intro, d.notSetUp, d.empty, d.unreachable, d.onServer, d.showHidden, d.hideHidden, d.openFolder, d.fetching, d.fetchFailed, d.thisDevice, t.downloadsRail)
                .forEach { assertTrue(it.isNotBlank()) }
        }
    }
}
